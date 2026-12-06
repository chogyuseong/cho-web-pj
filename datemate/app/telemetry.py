"""Aggregate external HTTP latency and failures without queries or identifiers."""

import logging
import time
import os
from contextvars import ContextVar
from threading import BoundedSemaphore, Lock
from urllib.parse import urlsplit
import httpx
from contextlib import contextmanager
from . import store

# 이 컨테이너에서 동시에 나가는 외부 호출 수. 추천 1건의 장소 검색(동시 5건)과 축제·팝업 조회가 같은 자리를 나눠 쓴다.
_slots = BoundedSemaphore(max(1, int(os.getenv("DATEMATE_EXTERNAL_SLOTS", "6") or 6)))


def slot_wait_seconds():
    """자리가 없을 때 기다리는 최대 시간(초). 예전처럼 바로 실패시키면 동시 추천 2건이 겹칠 때 검색이 조용히 빠져
    후보가 줄었다. 무한정 기다리면 요청이 쌓이므로 상한을 둔다(0 이면 기다리지 않음, 최대 10초)."""
    try:
        return min(10.0, max(0.0, float(os.getenv("DATEMATE_EXTERNAL_SLOT_WAIT_SECONDS", "2"))))
    except ValueError:
        return 2.0


def provider_limits(provider):
    """Hourly budget per provider, plus a share per client IP range.

    The share keeps one client from emptying the global budget for everyone.
    Calls outside a request (scripts, maintenance) only count against the global budget.
    """
    from .request_usage import client_range

    total = max(1, int(os.getenv("DATEMATE_PROVIDER_CALLS_PER_HOUR", "600")))
    limits = [("provider:" + provider, total)]
    client = client_range()
    if client:
        share = max(
            1, int(os.getenv("DATEMATE_PROVIDER_CALLS_PER_IP_PER_HOUR", str(max(1, total // 2))))
        )
        limits.append(("provider:ip:" + provider + ":" + client, share))
    return limits


# 묶음 호출(지역 검색 8건 등)의 시간당 제공자 예산을 한 번의 DB 쓰기로 잡아 둔 것.
# 운영 DB(PostgreSQL)에서는 예산 확인이 호출마다 전역 쓰기 잠금을 거쳐, 동시에 보낸 호출도 사실상 하나씩 나갔다.
_prepaid = ContextVar("prepaid_provider_calls", default=None)


@contextmanager
def prepaid(url, count):
    """url 의 제공자 예산을 count 번 미리 잡는다. 차례로 잡는 것과 같은 수만 허락되고, 남은 몫은 끝날 때 돌려준다.

    허락되지 않은 몫의 호출은 전처럼 호출마다 예산을 확인한다(이미 찼으면 거절).
    """
    provider = urlsplit(url).hostname or "unknown"
    limits = provider_limits(provider)
    bucket = int(time.time() // 3600)
    try:
        granted = store.reserve_budget_up_to(limits, bucket, count)
    except Exception:
        # 미리 잡지 못하면 전처럼 호출마다 예산을 확인한다(그 확인이 같은 DB 오류를 만나면 그 호출만 실패).
        logging.getLogger(__name__).warning("provider_budget_prepay_failed provider=%s", provider)
        granted = 0
    box = dict(provider=provider, left=granted, lock=Lock())
    token = _prepaid.set(box)
    try:
        yield box
    finally:
        _prepaid.reset(token)
        with box["lock"]:
            unused, box["left"] = box["left"], 0
        if unused:
            # 돌려주기 실패(잠금·풀 대기 초과 등)가 성공한 묶음 결과나 본문에서 난 원래 예외를 덮어쓰지 않게 한다.
            # 돌려주지 못한 몫은 그 시간 구간 예산에 쓴 것으로 남는다(덜 쓰는 쪽이라 한도를 넘지 않음).
            try:
                store.release_budget(limits, bucket, unused)
            except Exception:
                logging.getLogger(__name__).warning(
                    "provider_budget_release_failed provider=%s unused=%d", provider, unused
                )


def _take_prepaid(provider):
    box = _prepaid.get()
    if not box or box["provider"] != provider:
        return False
    with box["lock"]:
        if box["left"] <= 0:
            return False
        box["left"] -= 1
        return True


def _traced(provider, kind, started, attempted, failed, connection=None):
    """추천 안이면 호출 종류별 기다린 시간을 남긴다(검색어·URL 경로는 남기지 않음).
    connection: httpx.Client 로 보낸 호출이면 (새 연결을 맺었는지, 연결에 쓴 ms)."""
    from .perf_trace import current as trace

    t = trace()
    if t:
        end = t.now()
        stage = t.stage
        t.add_call(
            provider,
            kind or "other",
            stage,
            end - (time.perf_counter() - started) * 1000,
            end,
            "rejected" if not attempted else "failed" if failed else "ok",
            connection,
        )


@contextmanager
def operation(provider, kind=None, hold_slot=True):
    """hold_slot=False: 응답이 수십 초 걸리는 배경 조회(app/place_identity.py 의 인허가 자료)가 동시 호출 자리를 오래 붙들지 않게 한다.
    그런 호출은 부르는 쪽이 스스로 한 번에 하나만 보낸다. 시간당 제공자 예산과 지표 기록은 똑같이 거친다."""
    start = time.perf_counter()
    failed = True
    attempted = False
    sent = None
    state = {}
    from .request_usage import current

    usage = current()
    charged = False
    wait = slot_wait_seconds()
    if hold_slot and not (_slots.acquire(timeout=wait) if wait else _slots.acquire(blocking=False)):
        _traced(provider, kind, start, False, True)
        raise httpx.PoolTimeout("External request capacity reached")
    try:
        if usage:
            usage.reserve(provider)
            charged = True
        if not _take_prepaid(provider) and not store.reserve_budget(
            provider_limits(provider), int(time.time() // 3600)
        ):
            raise httpx.PoolTimeout("Provider hourly request budget reached")
        attempted = True
        sent = time.perf_counter()
        state["failed"] = False
        yield state
        failed = state["failed"]
    finally:
        if charged and not attempted:
            usage.undo(provider)
        if hold_slot:
            _slots.release()
        # 기다린 시간은 실제 요청 구간만 센다(요청 한도 확인·지표 기록의 DB 시간은 db 로 따로 셈).
        probe = state.get("probe")
        _traced(provider, kind, sent or start, attempted, failed, probe.result() if probe else None)
        elapsed = round((time.perf_counter() - start) * 1000)
        if not attempted:
            logging.getLogger(__name__).info("provider_budget_rejected provider=%s", provider)
            # A rejected attempt is not a billed provider call.
            elapsed = 0
        row = (
            int(time.time() // 3600),
            provider,
            int(attempted),
            int(failed and attempted),
            elapsed,
        )
        # 추천·코스 변경 작업(request_usage.measure) 안에서는 작업이 끝날 때 한 번에 기록한다.
        # 호출마다 쓰면 운영 DB(PostgreSQL)에서 쓰기 잠금 왕복이 호출 수만큼 늘어난다.
        if not (usage and usage.defer_metric(row)):
            write_metrics([row])


def write_metrics(rows):
    """provider_metrics 에 (hour, provider, calls, errors, elapsed_ms) 행을 더한다. 같은 시간·제공자는 합쳐 한 번에."""
    if not rows:
        return
    merged = {}
    for hour, provider, calls, errors, elapsed in rows:
        total = merged.setdefault((hour, provider), [0, 0, 0])
        total[0] += calls
        total[1] += errors
        total[2] += elapsed
    try:
        with store.connect() as db:
            for (hour, provider), (calls, errors, elapsed) in merged.items():
                db.execute(
                    """INSERT INTO provider_metrics VALUES(?,?,?,?,?)
                    ON CONFLICT(hour,provider) DO UPDATE SET calls=provider_metrics.calls+excluded.calls,
                    errors=provider_metrics.errors+excluded.errors,elapsed_ms=provider_metrics.elapsed_ms+excluded.elapsed_ms""",
                    (hour, provider, calls, errors, elapsed),
                )
    except Exception:
        logging.getLogger(__name__).warning("provider_metric_write_failed")


# 추천 작업 하나 동안 네이버 API 허브(장소·블로그 검색이 같은 호스트)에 쓰는 연결 풀.
# 전에는 장소 검색이 호출마다 httpx.get(새 TCP·TLS 연결)을 썼다. 게이트웨이가 연결을 30초 넘게 유지하므로 같은 풀을 이어 쓴다.
# (가격 검색은 2026-11-20 2단계에서 없앴다, app/pricing.py.)
NAVER_API_HOST = "naverapihub.apigw.ntruss.com"
_REAL_GET = httpx.get
_naver_session = ContextVar("naver_session", default=None)


@contextmanager
def naver_session():
    """이 문맥(작업 스레드에는 context_map 이 넘김) 안의 네이버 API 허브 호출이 한 연결 풀을 쓰게 한다. 이미 열려 있으면 그것을 쓴다.

    보내는 요청(주소·검색어·헤더·시간 제한)은 같고 쿠키는 받지도 보내지도 않는다. 동시 실행 수는 전처럼 telemetry 의 슬롯과 각 묶음이 정한다.
    """
    current = _naver_session.get()
    if current is not None:
        yield current
        return
    import http.cookiejar

    client = httpx.Client(
        limits=httpx.Limits(max_connections=None, max_keepalive_connections=8, keepalive_expiry=30)
    )
    client.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
    token = _naver_session.set(client)
    try:
        yield client
    finally:
        _naver_session.reset(token)
        client.close()


PUBLIC_DATA_HOST = "apis.data.go.kr"


def provider_of(url):
    """제공자 이름(시간당 예산·지표의 단위). 호스트 이름이고, 공공데이터포털만 기관 코드까지 붙인다.

    공공데이터포털은 한 호스트에 기관별 API 가 모여 있고 한도가 API 마다 따로다(한국관광공사 B551011 하루 1,000건 등).
    호스트만 쓰면 관광공사·상가정보(B553077)·인허가(1741000) 호출이 한 줄로 합쳐져 어느 한도가 차는지 볼 수 없다."""
    parts = urlsplit(url)
    host = parts.hostname or "unknown"
    if host == PUBLIC_DATA_HOST:
        head = parts.path.strip("/").split("/", 1)[0]
        if head.isalnum() and len(head) <= 12:
            return host + "/" + head
    return host


def observed_http(call, url, hold_slot=True, **kwargs):
    from .perf_trace import call_kind, connection_probe

    # 진짜 httpx.get 으로 네이버 API 허브를 부를 때만 작업의 연결 풀로 보낸다.
    # 테스트가 httpx.get 을 가짜로 바꿔 둔 경우(call 이 가짜)는 그대로 둬 실제 네이버를 부르지 않는다.
    if call is _REAL_GET and urlsplit(url).hostname == NAVER_API_HOST:
        session = _naver_session.get()
        if session is not None:
            call = session.get
    with operation(provider_of(url), call_kind(url), hold_slot) as state:
        state["probe"] = connection_probe(getattr(call, "__self__", None), kwargs)
        if urlsplit(url).hostname == NAVER_API_HOST:
            # 요청(또는 추천 작업) 하나가 실제로 부른 네이버 검색 API 수(app/naver_cache.calls). 공용 캐시를 없앤 뒤 호출 수 확인용.
            from .naver_cache import count_call

            count_call()
        response = call(url, **kwargs)
        state["failed"] = response.status_code >= 400
        return response


@contextmanager
def observed_stream(client, method, url, **kwargs):
    from .perf_trace import call_kind, connection_probe

    with operation(urlsplit(url).hostname or "unknown", call_kind(url)) as state:
        state["probe"] = connection_probe(client, kwargs)
        with client.stream(method, url, **kwargs) as response:
            state["failed"] = response.status_code >= 400
            yield response


def invoke_model(model, messages):
    # Count logical SDK calls (SDK retries may make additional HTTP requests).
    with operation("sdk:llm", "llm"):
        result = model.invoke(messages)
    usage = getattr(result, "usage_metadata", None) or {}
    if usage:
        try:
            from .experience import event

            # No prompt, completion, address, token or user identity is stored.
            event(
                "",
                "",
                "model_usage",
                {
                    k: int(usage.get(k, 0))
                    for k in ("input_tokens", "output_tokens", "total_tokens")
                },
            )
        except Exception:
            logging.getLogger(__name__).warning("model_usage_metric_write_failed")
    return result
