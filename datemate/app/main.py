"""FastAPI 앱 조립: 수명 주기, 라우터 연결, 요청 안전 미들웨어(세션·출처·크기·요청 제한), 상태·첫 화면.

기능별 API 는 라우터 모듈에 있다: 장소(api_places), 코스(api_plans), 후기·질문(api_community),
그 밖에 experience_api·plan_jobs·explore·sharing·planning_outcomes·festivals·user_feedback·popup_api 등.
"""

import os
import secrets
import time
import mimetypes
import logging
import uuid
import re
import asyncio
from contextlib import suppress
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from fastapi.exception_handlers import http_exception_handler
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from . import naver_cache, store
from .catalog import places
from .config import ROOT, REGION, production, public_origin, validate_runtime
from . import web_security
from .models import THEMES
from .indexing import collections
from .taxonomy import DATE_CATEGORIES
from .request_usage import bind_client, unbind_client
from .execution import RECOMMENDATION_LIMIT_MESSAGE, reserve_recommendation
from .static_pages import NOT_FOUND_PAGE, versioned_page, wants_page, with_public_origin

# Provider keys (e.g. the tourism API key) travel in URL queries; httpx logs request
# URLs at INFO, so keep its loggers quiet even if INFO logging is enabled later.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# Largest legitimate body is a recommendation request (~30 KB worst case).
MAX_BODY_BYTES = 64 * 1024

# Windows 레지스트리의 .js=text/plain 매핑에서도 nosniff와 호환되도록 고정한다.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/svg+xml", ".svg")


@asynccontextmanager
async def lifespan(app):
    validate_runtime()
    await run_in_threadpool(store.init)
    from .maintenance import loop
    from .plan_jobs import heartbeat_loop

    task = asyncio.create_task(loop())
    heartbeat_task = asyncio.create_task(heartbeat_loop())
    try:
        yield
    finally:
        task.cancel()
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with suppress(asyncio.CancelledError):
            await heartbeat_task


app = FastAPI(
    title="데이트메이트 · 전국 데이트 코스 추천",
    version="0.2.0",
    lifespan=lifespan,
    docs_url=None if production() else "/docs",
    redoc_url=None if production() else "/redoc",
    openapi_url=None if production() else "/openapi.json",
)
from .experience_api import router as experience_router

app.include_router(experience_router)
from .plan_jobs import router as jobs_router

app.include_router(jobs_router)
from .explore import router as explore_router

app.include_router(explore_router)
from .sharing import router as sharing_router

app.include_router(sharing_router)
from .planning_outcomes import router as outcomes_router

app.include_router(outcomes_router)
from .festivals import router as festivals_router

app.include_router(festivals_router)
from .user_feedback import router as user_feedback_router

app.include_router(user_feedback_router)
from .popup_api import router as popup_router

app.include_router(popup_router)
# 팝업 거점 사진(관광공사 공공누리 사진 한 장, app/popup_hub_media.py — 2026-11-24).
from .popup_hub_media import router as popup_hub_media_router

app.include_router(popup_hub_media_router)
from .search_robots import router as search_robots_router

app.include_router(search_robots_router)
# 장소·코스·후기/질문 API(예전에는 이 파일에 직접 있었다 — 2026-12-06 라우터로 나눔).
from .api_places import router as places_router
from .api_plans import router as plans_router
from .api_community import router as community_router

app.include_router(places_router)
app.include_router(plans_router)
app.include_router(community_router)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    # 없는 주소를 브라우저 화면으로 열면(Accept: text/html, /api/ 밖) JSON 원문 대신 한국어 안내와 처음 화면 링크(2026-11-25 운영 QA-07).
    # API·fetch·JSON 요청과 다른 오류 코드는 FastAPI 기본 응답 그대로다.
    if exc.status_code == 404 and wants_page(request.url.path, request.headers.get("accept")):
        return HTMLResponse(versioned_page(NOT_FOUND_PAGE), status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readiness():
    try:
        with store.connect() as db:
            db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone()
        return {"status": "ready", "scope": "database_only", "external_services_verified": False}
    except Exception:
        return JSONResponse({"status": "not_ready"}, status_code=503)


@app.middleware("http")
async def safety(request: Request, call_next):
    started = time.perf_counter()
    request_id = uuid.uuid4().hex

    def finish(response):
        response.headers["Server-Timing"] = (
            f"total;dur={(time.perf_counter() - started) * 1000:.2f}"
        )
        return web_security.headers(response, request, request_id)

    token = None
    session_state = "current"
    client_token = None
    naver_tokens = None
    try:
        if not web_security.allowed_host(request):
            return finish(
                JSONResponse({"detail": "허용되지 않은 사이트 주소입니다."}, status_code=400)
            )
        if request.url.path in ("/healthz", "/readyz") or request.url.path.startswith("/static/"):
            return finish(await call_next(request))
        client = web_security.client_key(request)
        # Limits and provider budgets below the HTTP layer read the caller's IP range.
        client_token = bind_client(client)
        api = request.url.path.startswith("/api/")
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            expected = public_origin() or str(request.base_url).rstrip("/")
            fetch_site = request.headers.get("sec-fetch-site")
            if (
                (origin and origin.rstrip("/") != expected)
                or fetch_site == "cross-site"
                or (production() and not origin and fetch_site != "same-origin")
            ):
                return finish(
                    JSONResponse(
                        {"detail": "다른 사이트에서 보낸 변경 요청은 허용하지 않습니다."},
                        status_code=403,
                    )
                )
            body = bytearray()
            try:
                async with asyncio.timeout(15):
                    async for chunk in request.stream():
                        body.extend(chunk)
                        if len(body) > MAX_BODY_BYTES:
                            return finish(
                                JSONResponse(
                                    {"detail": "요청은 64 KiB 이하로 보내주세요."}, status_code=413
                                )
                            )
            except TimeoutError:
                return finish(
                    JSONResponse({"detail": "요청 전송 시간이 초과됐어요."}, status_code=408)
                )
            request._body = bytes(body)

        def admitted():
            return web_security.api_budget(request, client) and web_security.expensive_budget(
                request, client
            )

        if not await run_in_threadpool(admitted):
            return finish(
                JSONResponse(
                    {"detail": "요청이 많아요. 잠시 후 다시 시도해 주세요."},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            )

        def identify():
            """(cookie token, owner digest, state); state says which cookie to send.

            "current": nothing to send; "refresh": renew the sliding expiry;
            "legacy": move a pre-__Host- cookie to the new name; "new": first visit.
            """
            token = request.cookies.get(web_security.session_cookie(request), "")
            legacy = False
            if not token and web_security.secure_cookies(request):
                token = request.cookies.get(web_security.SESSION_COOKIE, "")
                legacy = bool(token)
            token = token[:128]
            now = time.time()
            if token:
                owner = store.owner_of(token)
                with store.connect() as db:
                    row = db.execute(
                        "SELECT last_used,created FROM sessions WHERE token=?", (owner,)
                    ).fetchone()
                    if row:
                        # One write per day at most; it also renews the cookie.
                        stale = (row[0] if row[0] is not None else row[1] or 0) < (
                            now - SESSION_TOUCH_SECONDS
                        )
                        if stale:
                            db.execute(
                                "UPDATE sessions SET last_used=? WHERE token=?", (now, owner)
                            )
                        return (
                            token,
                            owner,
                            "legacy" if legacy else ("refresh" if stale else "current"),
                        )
            # New sessions only for API calls, and a bounded number per IP range, so
            # page views and bots cannot grow the sessions table without limit.
            if not web_security.ip_allow(
                "session", "DATEMATE_IP_SESSIONS_PER_MINUTE", 30, key=client
            ):
                return None, None, None
            token = secrets.token_urlsafe(32)
            owner = store.owner_of(token)
            with store.connect() as db:
                db.execute(
                    "INSERT INTO sessions(token,created,last_used) VALUES(?,?,?)",
                    (owner, now, now),
                )
            return token, owner, "new"

        if not api:
            # HTML, shared page and 404s do not need an owner; no session is created.
            request.state.owner = None
            response = await call_next(request)
            return finish(response)
        token, owner, session_state = await run_in_threadpool(identify)
        if token is None:
            return finish(
                JSONResponse(
                    {"detail": "새 연결 요청이 많아요. 잠시 후 다시 시도해 주세요."},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            )
        request.state.owner = owner
        # 네이버 검색 결과 보관(특약 1.4): 이 요청의 사용자별 개인화 보관과 요청 안 메모(app/naver_cache.py).
        naver_tokens = naver_cache.bind(owner)
        match = re.match(r"^/api/(?:plans/|chat/plan/)([^/]+)", request.url.path)
        if match:
            row = await run_in_threadpool(store.get_plan, match.group(1))
            if not row or not secrets.compare_digest(
                str(row["owner"] or "").encode(), owner.encode()
            ):
                response = JSONResponse(
                    {"detail": "일정을 찾을 수 없습니다. 공유 링크로 접속해 주세요."},
                    status_code=404,
                )
            elif web_security.recommending(request) and not await run_in_threadpool(
                reserve_recommendation, owner
            ):
                # 추천을 통째로 다시 돌리는 경로(합의 코스 미리보기)는 새 추천과 같은 분당 한도를 쓴다.
                response = JSONResponse(
                    {"detail": RECOMMENDATION_LIMIT_MESSAGE},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
    except Exception:
        logging.getLogger(__name__).exception(
            "request_failed id=%s method=%s path=%s", request_id, request.method, request.url.path
        )
        response = JSONResponse(
            {"detail": "요청 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."},
            status_code=500,
        )
    finally:
        if naver_tokens is not None:
            naver_cache.unbind(naver_tokens)
        if client_token is not None:
            unbind_client(client_token)
    if token and request.url.path != "/api/me/data":
        if session_state != "current":
            # Lax keeps the session when arriving from another site's link; state
            # changes are still refused above by the Origin/Sec-Fetch-Site check.
            response.set_cookie(
                web_security.session_cookie(request),
                token,
                httponly=True,
                samesite="lax",
                secure=web_security.secure_cookies(request),
                max_age=web_security.SESSION_MAX_AGE,
                path="/",
            )
        if web_security.secure_cookies(request) and web_security.SESSION_COOKIE in request.cookies:
            # The pre-__Host- cookie was carried over (or is stale); retire it.
            expire_cookie(response, web_security.SESSION_COOKIE, secure=True)
    return finish(response)


# Sessions record activity (and renew the 30-day cookie) at most once a day.
SESSION_TOUCH_SECONDS = 86400


def expire_cookie(response, name, secure):
    response.delete_cookie(name, path="/", secure=secure, httponly=True, samesite="lax")


@app.delete("/api/me/data")
def delete_my_data(request: Request, response: Response):
    owner = request.state.owner
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store.purge_owner(db, owner)
    secure = web_security.secure_cookies(request)
    expire_cookie(response, web_security.session_cookie(request), secure)
    if secure:
        expire_cookie(response, web_security.SESSION_COOKIE, secure)
    from .plan_jobs import forget_owner

    forget_owner(owner)
    return {
        "deleted": True,
        "notice": "현재 브라우저에 연결된 저장 데이터를 삭제했습니다. 별도 백업과 외부 서비스 기록은 포함되지 않습니다.",
    }


STATUS_TTL_SECONDS = 60
_status_cache = {"expires": 0.0, "value": None}


@app.get("/api/status")
def status():
    # Counting index rows and reading place files on every page load is avoidable work.
    now = time.monotonic()
    if _status_cache["value"] is None or _status_cache["expires"] <= now:
        _status_cache.update(value=_status(), expires=now + STATUS_TTL_SECONDS)
    from .service_time import planning_now

    # 오늘(한국 날짜, 새 추천의 지난 날짜 검사와 같은 시계). 화면이 방문 날짜 칸의 min 으로 쓴다(2026-11-25 운영 QA-12).
    # 자정 직후에도 맞도록 60초 보관 밖에서 매번 넣는다.
    return dict(_status_cache["value"], today=planning_now().date().isoformat())


def _status():
    from .popup_api import enabled as popups_enabled

    counts = {}
    for mode in ("demo", "real"):
        a, b = collections(mode)
        counts[mode] = dict(places=len(places(mode)), indexed=a.count(), chunks=b.count())
    # 공개 응답이라 화면(static/app.js·location-picker.js·maps.js·place-dialog.js·popups.js)이 읽는 값과 색인 수만 싣는다.
    # 내부 설정 문구(예전 llm 'GMS 키 없음'·embedding 'demo')는 2026-11-25 운영 QA-16 에서 뺐다. 색인 수(counts)는
    # 컨테이너 점검(scripts/check_cloud_containers.py)이 읽는다.
    return dict(
        region=REGION,
        temporary_region=False,
        counts=counts,
        themes=THEMES,
        date_categories=DATE_CATEGORIES,
        map_js_key=os.getenv("NAVER_MAPS_JS_KEY_ID", ""),
        geocoding_available=bool(os.getenv("NAVER_MAPS_KEY_ID") and os.getenv("NAVER_MAPS_KEY")),
        map_tile_url=os.getenv("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png"),
        map_tile_attribution=os.getenv("MAP_TILE_ATTRIBUTION", "© OpenStreetMap contributors"),
        # DATEMATE_POPUPS_ENABLED=0 이면 화면이 팝업 전환을 그리지 않는다(API 는 404).
        popups_enabled=popups_enabled(),
        # 공공 장소 자료(TourAPI·상가정보·인허가 — 키 하나 TOUR_API_KEY)를 쓸 수 있는지. False 면 첫 화면이 '실시간 장소 검색 점검 중 ·
        # 서울 체험 코스로 둘러보기' 배너를 띄운다(static/app.js init, 2026-11-24 UX P0). 공개 주소가 있는 운영 서버에서 키가 빠졌을 때만
        # False 다 — 개발·테스트는 키 없이도 로컬 실제 장소로 추천이 되므로 '점검 중'이 사실이 아니다. 키 값은 싣지 않는다.
        public_places_available=bool(os.getenv("TOUR_API_KEY", "").strip())
        or not os.getenv("DATEMATE_PUBLIC_ORIGIN"),
    )


@app.get("/")
def home():
    # 파일 변경 시 URL도 바꿔 이전 maps.js와 새 app.js의 혼합 로딩을 방지한다.
    from .user_feedback import home_page

    # DATEMATE_FEEDBACK_ENABLED 를 끄면 헤더의 피드백 탭을 뺀다. canonical·og 주소는 공개 주소 설정에서(static_pages.with_public_origin).
    return HTMLResponse(
        home_page(with_public_origin(versioned_page("index.html"), public_origin())),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    # 페이지는 /static/favicon.svg 를 연결하지만, 브라우저가 따로 찾는 /favicon.ico 도 같은 그림으로 답한다.
    return FileResponse(
        ROOT / "static" / "favicon.ico",
        media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=86400"},
    )


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
