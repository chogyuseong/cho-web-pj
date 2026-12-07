from collections import Counter
import re
from .catalog import places
from .festival_time import evening_window, festival_slot, last_slot, venue, visit_record
from .models import Conditions
from .routes import leg, distance
from .taxonomy import classification_themes, concept_score


def minutes(value):
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


def clock(value):
    return f"{value // 60:02}:{value % 60:02}"


# 코스 시각 표기: 자정 뒤는 접지 않고 '24:30'처럼 적는다. 저장한 글을 minutes() 로 다시 읽어도 같은 분이 나와야 하기 때문이다
# (지각 확인·되돌리기·현장 일정이 저장값을 다시 읽는다). 축제 방문 시각도 같은 표기다(festival_time._visit_clock — 함께 바꿀 것).

# 영업시간 자료가 없는 곳을 계산할 때 가정하는 창(분). '하루 종일 연다'는 뜻이고 종료 판단을 하지 않으려는 값이다.
# 왜(2026-11-24 점검 A5): 예전 값 [0, 1440] 은 자정에서 닫는 것처럼 계산돼, 지각으로 자정을 넘기면 '영업 종료 24:00'이 사실처럼 나오고
# 지각 복구가 대신 갈 곳을 찾으러 갔다. 이틀 치(2880)면 코스(지각 최대 180분 포함)가 닿을 일이 없다.
# 쓰는 곳: evaluate(아래), app/delay_check.py, app/delay_recovery.py — 셋이 같은 값을 써야 추천·지각 확인·복구 후보가 같은 답을 낸다.
# 그 장소는 따로 '영업시간 확인 필요'로 알린다(evaluate 의 unknown, delay_check 의 pending·'unchecked' 줄). 저장되는 장소 자료는 바꾸지 않는다.
ASSUMED_HOURS = (0, 2 * 1440)


def candidates(c):
    rows = []
    from .taxonomy import filtering_themes, preferred_themes, matches_classification, indoor_weather

    # 직접 고른 데이트 분류만 후보를 거른다. 화면이 대신 넣은 분류(홈 동네 카드)는 아래 정렬과 fit_score의 우선순위로만 쓴다.
    classified = filtering_themes(c)
    classification_first = preferred_themes(c)
    from .quality import pool, is_meal

    for p in pool(c):
        place_themes = set(p.get("themes") or [p["category"]])
        meal = c.include_meal and is_meal(p)
        if c.themes and not place_themes.intersection(c.themes) and not meal:
            continue
        if classified and not place_themes.intersection(classified) and not meal:
            continue
        if indoor_weather(c) and p["setting"] != "indoor":
            continue
        if c.setting != "any" and p["setting"] != c.setting:
            continue
        if any(
            word
            and word.lower()
            in (p["name"] + " " + p["category"] + " " + " ".join(p["tags"])).lower()
            for word in c.avoid
        ):
            continue
        if p["reservation"] and not c.reservation:
            continue
        rows.append(p)
    # 명시적인 테마가 있으면 MBTI 가중치는 적용하지 않는다.
    preferred = "휴식·힐링" if c.mbti.startswith("I") else "레저·활동"
    words = [w for w in re.findall(r"[가-힣A-Za-z0-9]+", c.request) if len(w) > 1]
    rows.sort(
        key=lambda p: (
            -sum(w in (p["name"] + " " + p["category"] + " " + " ".join(p["tags"])) for w in words),
            -(
                0.1
                if c.use_mbti
                and c.mbti
                and not c.themes
                and not classified
                and p["category"] == preferred
                else 0
            ),
            distance(c.origin.model_dump(), p),
        )
    )
    if classification_first:
        rows.sort(key=lambda p: not matches_classification(p, classification_first))
    rows.sort(key=lambda p: -concept_score(p, c))
    from .intent_discovery import stand_in_play

    # 오락·놀이 테마: 분류만 오락·놀이인 시장·쇼핑몰은 실제 놀이 장소(방탈출·보드게임·볼링) 뒤로 보낸다.
    rows.sort(key=lambda p: stand_in_play(p, c))
    from .request_intent import place_score

    rows.sort(key=lambda p: -place_score(p, c))
    return rows


def visit_window(p, arrival):
    """도착 시각(하루의 분)에 이 장소를 이용할 수 있는지 본다. 추천 계산(evaluate)과 지각 확인(app/delay_check.py)이 같이 쓴다.
    개점 전이면 개점까지 기다리고, 휴게 시간과 겹치면 휴게가 끝날 때까지 기다린 뒤 이용을 시작한다.
    그다음 마지막 입장(이용 시작 > last_entry)과 영업 종료(이용 시작 + 체류 > 종료)를 차례로 확인한다.
    p 의 hours·stay 는 채워져 있어야 한다. 반환: (이용 시작, 문제 dict 또는 None). 문제 = reason·kind·limit(분)."""
    opening, closing = p["hours"]
    now = max(arrival, opening)
    for start, finish in p.get("breaks") or []:
        if now < finish and now + p["stay"] > start:
            now = finish
    if p["last_entry"] is not None and now > p["last_entry"]:
        return now, dict(reason="마지막 입장 시간 초과", kind="last_entry", limit=p["last_entry"])
    if now + p["stay"] > closing:
        return now, dict(reason="영업시간 밖 방문", kind="closing", limit=closing)
    return now, None


def route_leg(a, b, route_conditions, mode, verify_routes=False, route_fallback=False):
    """한 구간의 이동. 예외 수단이 있을 때만 그 구간의 수단을 바꿔 계산한다.
    실제 길찾기는 자동차 구간에만 부르고, route_fallback이면 조회 실패 구간을 추정으로 바꾼다."""
    conditions = (
        route_conditions
        if mode == route_conditions.transport
        else route_conditions.model_copy(update={"transport": mode})
    )
    forced = verify_routes and mode == "car"
    route = leg(a, b, conditions, force_api=forced)
    if route["minutes"] is None and forced and route_fallback:
        failure = route["source"]
        route = leg(a, b, conditions.model_copy(update={"allow_estimates": True}))
        route.update(
            route_fallback=True,
            source="자동차 길찾기 조회 실패로 추정한 시간이에요 · " + route["source"],
            fallback_reason=failure,
        )
    return route


# 코스 중간 축제(festival_after)를 그 자리에 둘 수 없을 때 evaluate 가 돌려주는 까닭(수단 바꾸기·지각 복구가 알아본다).
MIDDLE_MISS = "축제 운영 시간 불일치"


def evaluate(
    selected,
    c,
    partial=False,
    soft=False,
    verify_routes=False,
    route_fallback=False,
    failure=None,
    delays=None,
    festival_after=None,
    festival_hint=None,
    count_free=False,
):
    """delays: {장소 번호: 분} — 그 장소에 원래 도착 예정보다 그만큼 늦게 닿는다고 보고 시간표를 짠다(지각 복구, app/delay_recovery.py).
    그 앞 장소의 시간표는 그대로이고, 뒤는 같은 규칙(visit_window·저녁 축제·귀가·종료)으로 이어서 계산한다. 없으면 예전과 같다.

    축제 배치(app/festival_time.py): 먼저 예전 규칙(맨 앞 고정 → 코스 끝)으로 짠다. 둘 다 아니고 축제 없이 짠 코스가 성공했으면
    장소 i 와 i+1 사이(코스 중간)를 앞에서부터 보고 처음 맞는 자리를 쓴다. 못 찾으면 축제 없는 예전 결과 그대로다.
    festival_after=i 를 주면 다른 자리는 보지 않고 그 자리에만 두며, 못 두면 MIDDLE_MISS 로 실패한다(수단 바꾸기·지각 복구가 자리를 지킬 때).
    festival_hint=i 는 '되도록 그 자리'다(2026-11-23 후속, 이미 중간 축제가 있는 코스를 다시 계산할 때 — 장소 바꾸기·자동차 실제 길찾기 재확인).
    그 자리에 먼저 두어 보고, 맞으면 그대로 쓴다. 못 두면 실패하지 않고 아래의 예전 순서(맨 앞 → 끝 → 중간을 앞에서부터)로 다시 찾는다.
    까닭 1: 자리가 맞는 한 축제가 다른 칸으로 옮겨지지 않는다. 까닭 2: 예전 순서는 축제 없는 코스·코스 끝을 먼저 실제 길찾기로 계산해
    결국 쓰지 않는 구간(장소 i → i+1, 마지막 장소 → 행사장)을 조회한다 — 자리를 먼저 두면 그 조회가 생기지 않는다.
    hint 가 장소 사이가 아니거나(None 포함) 맨 앞 고정 조건이면 _evaluate 가 바로 MIDDLE_MISS 를 돌려줘 외부 호출 없이 예전 순서로 넘어간다.
    festival_after 와 함께 주면 festival_after 가 이긴다.

    count_free=True 면 장소 수(c.count)를 검사하지 않는다(2026-11-24). 이미 있는 코스의 장소 목록을 다시 계산할 때 쓴다 — 그 목록은 사용자가 고른 것이고,
    지각 복구의 '빼고 진행'처럼 요청 수보다 적은 코스도 있다(c.count 는 '요청한 수'로 남아 조건 확인이 차이를 알린다).
    변경 경로는 이 함수를 직접 부르지 않고 app/plan_rules.reevaluate 를 쓴다(저장된 지연·종료 허용·장소 수 규칙이 거기 모여 있다)."""
    args = dict(
        partial=partial,
        soft=soft,
        verify_routes=verify_routes,
        route_fallback=route_fallback,
        delays=delays,
        count_free=count_free,
    )
    if festival_after is not None:
        return _evaluate(selected, c, failure=failure, middle=festival_after, **args)
    if festival_hint is not None and not partial:
        kept, _ = _evaluate(selected, c, middle=festival_hint, **args)
        if kept:
            return kept, None
    plan, error = _evaluate(selected, c, failure=failure, **args)
    if error or partial or plan.get("festival_visit"):
        return plan, error
    for after in _middle_gaps(plan, selected, c, soft):
        found, _ = _evaluate(selected, c, middle=after, **args)
        if found:
            return found, None
    return plan, None


def _middle_gaps(plan, selected, c, soft):
    """코스 중간 축제를 둘 만한 자리(앞 장소 번호)를 앞에서부터. 축제 없이 짠 시간표에서 장소 i 를 떠나는 시각에
    행사장까지 거리 추정(외부 호출 없음)을 더해 축제 칸(last_slot — 개막까지 MAX_WAIT 분 이하, 운영 종료 안)이 생기는지만 미리 본다.
    통과한 자리만 evaluate 가 실제 구간으로 다시 계산한다(뒤 장소 영업·종료·예산 등)."""
    window = evening_window(c)
    if not window or len(selected) < 2 or festival_slot(c):
        return
    # 행사장 좌표는 축제에서 읽는다(festival_time.venue — 출발지 = 행사장인 코스는 출발지 값 그대로).
    place = venue(c)
    probe = c.model_copy(update={"allow_estimates": True}) if c.mode == "real" else c
    overrides = {(m.from_, m.to): m.mode for m in c.leg_modes}
    for after in range(len(selected) - 1):
        route = route_leg(
            selected[after],
            place,
            probe,
            overrides.get((selected[after]["id"], "festival"), c.transport),
        )
        if route["minutes"] is None or (route["minutes"] > c.max_leg and not soft):
            continue
        if last_slot(
            window,
            minutes(plan["timeline"][after]["departure"])
            + route["minutes"]
            + c.transition_buffer_minutes,
            c.stay_minutes,
        ):
            yield after


def _evaluate(
    selected,
    c,
    partial=False,
    soft=False,
    verify_routes=False,
    route_fallback=False,
    failure=None,
    delays=None,
    middle=None,
    count_free=False,
):
    from .quality import same_place

    def fail(reason, **info):
        if failure is not None:
            failure.update(info, reason=reason)
        return None, reason

    if any(same_place(a, b) for i, a in enumerate(selected) for b in selected[i + 1 :]):
        return None, "같은 장소 중복"
    if not partial and len(selected) != c.count and not soft and not count_free:
        return None, "방문 장소 수 불일치"
    route_conditions = (
        c.model_copy(update={"allow_estimates": True}) if soft and c.mode == "real" else c
    )
    # 코스 중간 축제 자리(middle): 맨 앞 고정이 맞는 조건이거나 축제 창이 없거나 자리가 장소 사이가 아니면 둘 수 없다.
    window = None
    if middle is not None:
        window = evening_window(c)
        if partial or festival_slot(c) or not window or not 0 <= middle < len(selected) - 1:
            return fail(MIDDLE_MISS, place=c.festival.title if c.festival else "축제")
    middle_visit = None
    # 축제 참석 시간 고정(app/festival_time.py): 고른 축제를 운영 시간에 맞춰 맨 앞에 두면, 첫 장소는 축제가 끝난 때 행사장(출발지)에서 떠난다.
    festival = festival_slot(c)
    now = festival["departure"] if festival else minutes(c.start)
    end = minutes(c.end)
    legs = []
    timeline = []
    costs = []
    unknown = []
    walking = 0
    previous = c.origin.model_dump()
    # 구간별 수단 예외: (출발 id, 도착 id) → 수단. 없으면 모든 구간이 기본 수단(c.transport)이다.
    overrides = {(m.from_, m.to): m.mode for m in c.leg_modes}
    previous_id = "origin"
    for position, original in enumerate(selected):
        p = dict(original)
        if str(c.visit_date) in p.get("closed_dates", []):
            return fail("방문일 휴무", place=p["name"])
        if c.mode == "real" and (c.allow_estimates or soft):
            if p["hours"] is None:
                unknown.append(p["name"] + " 영업시간")
                p["hours"] = list(ASSUMED_HOURS)
            if p["closed_days"] is None:
                unknown.append(p["name"] + " 휴무")
                p["closed_days"] = []
            if p["stay"] is None:
                p["stay"] = c.stay_minutes
                p["stay_basis"] = "사용자가 선택한 체류 시간"
            if p["reservation"] is None:
                unknown.append(p["name"] + " 예약 여부")
        # 운영정보가 없으면 확인된 일정으로 추천하지 않고 누락 사유를 반환한다.
        if p["hours"] is None or p["stay"] is None or p["closed_days"] is None:
            return None, "운영시간·휴무·체류 시간 확인 필요"
        if c.visit_date.weekday() in p["closed_days"]:
            return fail("방문일 휴무", place=p["name"])
        mode = overrides.get((previous_id, p["id"]), c.transport)
        route = route_leg(previous, p, route_conditions, mode, verify_routes, route_fallback)
        # 코스 중간 축제 뒤 구간은 행사장에서 떠난다(수단 예외 키 ('festival', 장소 id), app/leg_modes.endpoints).
        if previous_id == "festival":
            route["origin"] = c.festival.title + " 행사장"
        if route["minutes"] is None:
            return None, "실제 이동 시간 계산 불가 (경로 공급자 또는 키 필요)"
        if route["minutes"] > c.max_leg and not soft:
            return None, "구간 이동 시간 초과"
        walking += route["walking"] or 0
        if c.max_walk is not None and route["walking"] is None:
            return None, "전체 도보 시간 확인 불가"
        route["buffer_minutes"] = c.transition_buffer_minutes
        now += route["minutes"] + c.transition_buffer_minutes
        if delays:
            now += delays.get(position, 0)
        now, problem = visit_window(p, now)
        if problem:
            return fail(
                problem["reason"],
                place=p["name"],
                limit=clock(problem["limit"]),
                arrival=clock(now),
            )
        timeline.append(
            dict(
                place_id=p["id"],
                arrival=clock(now),
                departure=clock(now + p["stay"]),
                stay=p["stay"],
            )
        )
        now += p["stay"]
        legs.append(route)
        quantity = c.people if p["price_unit"] == "person" else 1
        price = p["price"]
        amount = [v * quantity for v in price] if price is not None else None
        costs.append(
            dict(
                category=p["category"],
                name=p["name"],
                unit=price,
                quantity=quantity,
                formula=f"단가 × {quantity}",
                amount=amount,
                status=p.get("price_status", "unknown" if price is None else "confirmed"),
                source=p.get("operations_source", p["source"]),
                checked_at=p.get("operations_checked_at", p["checked_at"]),
            )
        )
        price_evidence = p.get("operations_evidence", {}).get("price", {})
        if price_evidence.get("current"):
            costs[-1].update(
                source=price_evidence["source"],
                checked_at=price_evidence["checked_at"],
                source_kind=price_evidence.get("source_kind", "official"),
            )
        if p.get("menu_pricing"):
            costs[-1].update(p["menu_pricing"])
        if price is None:
            unknown.append(p["name"] + " 가격")
        # 주차비는 자동차로 도착한 장소에만 붙인다.
        if route["mode"] == "car":
            unknown.append(p["name"] + " 주차비")
        previous = p
        previous_id = p["id"]
        if position == middle:
            # 코스 중간 축제: 이 장소에서 행사장으로 가서 운영 시간에 맞춰 축제를 보고, 다음 장소는 행사장에서 떠난다.
            # 들어가는 구간은 legs 에 넣지 않는다(코스 끝 축제와 같은 festival_visit.leg). 시간이 맞지 않으면 이 자리는 실패.
            # 행사장 좌표는 축제에서(festival_time.venue). 출발지 = 행사장인 코스는 예전처럼 출발지 값 그대로다.
            site = venue(c)
            back = route_leg(
                p,
                site,
                route_conditions,
                overrides.get((p["id"], "festival"), c.transport),
                verify_routes,
                route_fallback,
            )
            usable = (
                back["minutes"] is not None
                and (back["minutes"] <= c.max_leg or soft)
                and not (c.max_walk is not None and back["walking"] is None)
            )
            slot = (
                last_slot(
                    window, now + back["minutes"] + c.transition_buffer_minutes, c.stay_minutes
                )
                if usable
                else None
            )
            if not slot:
                return fail(MIDDLE_MISS, place=c.festival.title)
            back["buffer_minutes"] = c.transition_buffer_minutes
            back["destination"] = c.festival.title + " 행사장"
            walking += back["walking"] or 0
            if back["mode"] == "car":
                unknown.append(c.festival.title + " 행사장 주차비")
            now = slot["departure"]
            previous = site
            previous_id = "festival"
            middle_visit = (back, slot)

    def home_leg(point):
        # 귀가 수단 예외는 어디서 출발하든 (마지막 장소 id, 'home') 이다(app/leg_modes.endpoints).
        mode = overrides.get((previous_id, "home"), c.transport)
        route = route_leg(
            point, c.home.model_dump(), route_conditions, mode, verify_routes, route_fallback
        )
        if route["minutes"] is None:
            return None, "귀가 경로 계산 불가"
        if route["minutes"] > c.max_leg and not soft:
            return None, "귀가 구간 이동 시간 초과"
        if c.max_walk is not None and route["walking"] is None:
            return None, "귀가 도보 시간 확인 불가"
        route["buffer_minutes"] = c.transition_buffer_minutes
        return route, None

    # 저녁 축제(app/festival_time.py): 맨 앞에 두기엔 개막이 늦으면 마지막 장소에서 행사장(출발지)으로 돌아와 축제로 마무리하고,
    # 귀가는 행사장에서 떠난다. 돌아오는 구간은 legs 에 넣지 않는다. 시간이 맞지 않는 조합은 축제 없이 아래처럼 끝낸다.
    # 행사장이 출발지가 아닌 코스(「+ 내 코스에 추가」)는 '돌아오는' 대신 행사장으로 가고, 좌표는 축제에서 읽는다(festival_time.venue).
    evening = None if partial or festival or middle is not None else evening_window(c)
    last = None
    if evening:
        site = venue(c)
        back = route_leg(
            previous,
            site,
            route_conditions,
            overrides.get((previous_id, "festival"), c.transport),
            verify_routes,
            route_fallback,
        )
        usable = (
            back["minutes"] is not None
            and (back["minutes"] <= c.max_leg or soft)
            and not (c.max_walk is not None and back["walking"] is None)
        )
        slot = (
            last_slot(evening, now + back["minutes"] + c.transition_buffer_minutes, c.stay_minutes)
            if usable
            else None
        )
        if slot:
            back["buffer_minutes"] = c.transition_buffer_minutes
            home, _ = home_leg(site) if c.return_home else (None, None)
            done = slot["departure"] + (home["minutes"] + home["buffer_minutes"] if home else 0)
            if (home or not c.return_home) and (done <= end or soft):
                last = (back, slot, home)
    if last:
        back, slot, home = last
        # 비용 표 이름. 출발지 이름('… 행사장 주변')보다 무엇을 하러 가는 구간인지가 보이게 한다.
        back["destination"] = c.festival.title + " 행사장"
        now = slot["departure"]
        walking += back["walking"] or 0
        if back["mode"] == "car":
            unknown.append(c.festival.title + " 행사장 주차비")
        if home:
            now += home["minutes"] + home["buffer_minutes"]
            walking += home["walking"] or 0
            legs.append(home)
    elif not partial and c.return_home:
        route, error = home_leg(previous)
        if error:
            return None, error
        now += route["minutes"] + c.transition_buffer_minutes
        walking += route["walking"] or 0
        legs.append(route)
    for r in legs + ([last[0]] if last else []) + ([middle_visit[0]] if middle_visit else []):
        amount = [r["cost"], r["cost"]] if r["cost"] is not None else None
        costs.append(
            dict(
                category="교통",
                name=r["origin"] + " → " + r["destination"],
                unit=amount,
                quantity=1,
                formula="구간 총액 (인원 반영)",
                amount=amount,
                status="estimated" if amount is not None else "unknown",
                source=r["source"],
                checked_at=r["checked_at"],
            )
        )
        if amount is None:
            unknown.append("교통 또는 대여 비용")
        if r["mode"] == "car" and r["toll"] is None:
            unknown.append("통행료")
    if now > end and not soft:
        return None, "전체 일정 시간 초과"
    if c.max_walk is not None and walking > c.max_walk and not soft:
        return None, "전체 도보 시간 초과"
    total = [sum(row["amount"][i] for row in costs if row["amount"] is not None) for i in (0, 1)]
    if not c.budget_unlimited and total[1] > c.budget and not soft:
        return None, "예산 초과 (가격 범위 상한 기준)"
    known = [
        sum(
            row["amount"][i]
            for row in costs
            if row["amount"] is not None and row["status"] == "confirmed"
        )
        for i in (0, 1)
    ]
    estimated = [total[i] - known[i] for i in (0, 1)]
    status = (
        "데모 가정 기준 통과"
        if c.mode == "demo"
        else "실제 장소 · 추정 일정 (영업·총예산 미검증)"
        if c.allow_estimates
        else "확인 필요"
        if unknown
        else "확인 자료 기준 통과"
    )
    if unknown:
        status += " · 미확인 비용 있음"
    plan = dict(
        places=selected,
        timeline=timeline,
        legs=legs,
        costs=costs,
        total=total,
        confirmed=known,
        estimated=estimated,
        unknown=sorted(set(unknown)),
        remaining=None if c.budget_unlimited else [c.budget - total[1], c.budget - total[0]],
        minutes=now - minutes(c.start),
        walking=walking,
        finish=clock(now),
        status=status,
        conditions=c.model_dump(mode="json"),
        reasons=[
            f"{p['category']} · 체류 {t['stay']}분"
            + (" (사용자 설정)" if p["stay"] is None else "")
            + (" · 식사 방문 (시간·예산 포함)" if p.get("meal") else "")
            + (" · " + p["discovery_verification"] if p.get("discovery_verification") else "")
            + f" · 근거: {p['source']}"
            for p, t in zip(selected, timeline)
        ],
    )
    # 축제를 고정하지 않은 코스에는 키를 두지 않는다(저장·비교되는 코스 모양이 예전과 같다).
    if festival:
        plan["festival_visit"] = visit_record(c, festival)
    if last:
        plan["festival_visit"] = visit_record(c, last[1], last[0])
    if middle_visit:
        plan["festival_visit"] = visit_record(c, middle_visit[1], middle_visit[0], after=middle)
    return plan, None


def prefer_festival(plans):
    """고른 축제를 일정에 넣은 코스가 하나라도 있으면 그 코스들만(저녁 축제는 장소 조합마다 넣을 수 있는지가 다르다)."""
    kept = [p for p in plans if p.get("festival_visit")]
    return kept or plans


def recommend_strict(c, stage="planner"):
    pool = candidates(c)
    reasons = Counter()
    beam = [[]]
    if not pool:
        filters = []
        if c.themes:
            filters.append("테마: " + ", ".join(c.themes))
        from .taxonomy import classification_strict

        if classification_strict(c):
            filters.append("데이트 분류: " + c.date_subcategory)
        if c.setting != "any":
            filters.append("실내만" if c.setting == "indoor" else "실외만")
        return dict(
            plans=[],
            status="no_candidates",
            reasons=[
                "현재 확보한 실제 장소 중 "
                + (" / ".join(filters) or "선택 조건")
                + "에 맞는 후보가 없습니다."
            ],
            suggestions=[
                "테마·실내외·피할 활동 조건을 확인해 주세요. 조건은 자동으로 변경하지 않습니다."
            ],
            diagnostics={"catalog_count": len(places(c.mode)), "candidate_count": 0},
        )
    ready = [
        p
        for p in pool
        if c.allow_estimates
        or (p["hours"] is not None and p["stay"] is not None and p["closed_days"] is not None)
    ]
    if not ready:
        return dict(
            plans=[],
            status="data_incomplete",
            reasons=["실제 장소의 운영시간·휴무·체류 정보가 부족해 일정을 검증할 수 없습니다."],
            suggestions=[
                "API 키 설정과 별개로 장소 운영정보 확보가 필요합니다. 추정 일정 허용을 선택하면 실제 장소로 코스를 만들 수 있습니다."
            ],
            diagnostics={"candidate_count": len(pool), "ready_count": 0},
        )
    if c.mode == "demo":
        nearest = min(leg(c.origin.model_dump(), p, c)["minutes"] for p in ready)
        if nearest > c.max_leg:
            return dict(
                plans=[],
                status="origin_too_far",
                reasons=[
                    f"출발지에서 가장 가까운 가상 장소까지 추정 {nearest}분으로, 구간 이동 제한 {c.max_leg}분을 초과합니다."
                ],
                suggestions=[
                    "가상 장소는 서울 종로 시연 구역에 모여 있습니다. 데모 기본 조건으로 시연하거나 출발지·이동 제한을 직접 조정하세요."
                ],
                diagnostics={"nearest_minutes": nearest, "max_leg": c.max_leg},
            )
    from .quality import extra_meals

    for position in range(c.count):
        next_beam = []
        for selected in beam:
            options = (
                [p for p in pool if p["id"] == c.locked[position]] if position in c.locked else pool
            )
            for p in options:
                if p["id"] in {x["id"] for x in selected}:
                    continue
                if p["id"] in c.locked.values() and c.locked.get(position) != p["id"]:
                    continue
                if (
                    c.theme_mode == "focus"
                    and selected
                    and p["category"] != selected[0]["category"]
                ):
                    continue
                plan, error = evaluate(selected + [p], c, partial=position < c.count - 1)
                # 음식 위주 요청이 아니면 식사 시간대마다 식당 1곳까지. meal_penalty는 정렬 키라서, 데이트 분류가 카페·전시를 걸러
                # 후보가 식당만 남으면(분류와 무관하게 식사는 남는다) '식사 3곳' 코스를 막지 못했다. 이런 조합은 탐색에서 빼고
                # 다른 종류가 없으면 기존 조건 완화(데이트 분류 확대 등)로 넘긴다.
                if not error and extra_meals(plan, c):
                    error = "식사 장소 중복 (식사 시간대마다 식당 1곳)"
                if error:
                    reasons[error] += 1
                else:
                    next_beam.append(plan)
        # 제한된 빔 탐색: 비용·동선과 테마 다양성으로 후보를 줄여 폭발을 막는다.
        # 식사와 카페는 같은 '카페·미식' 카테고리지만 다른 활동으로 센다. 같이 세면 식사+카페 조합이
        # 종류가 적은 코스로 밀려, 카페가 있는 지역에서도 카페가 든 조합이 빔에서 사라진다.
        from .quality import is_meal as _is_meal

        next_beam.sort(
            key=lambda p: (
                -sum(
                    w in (x["name"] + " " + x["category"])
                    for x in p["places"]
                    for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", c.request)
                ),
                -len({(x["category"], _is_meal(x)) for x in p["places"]})
                if c.theme_mode == "mix"
                else 0,
                sum(r["minutes"] for r in p["legs"])
                - (
                    0.1
                    * sum(
                        x["category"] == ("휴식·힐링" if c.mbti.startswith("I") else "레저·활동")
                        for x in p["places"]
                    )
                    if c.use_mbti and c.mbti and not c.themes and not c.date_subcategory
                    else 0
                ),
                p["total"][1],
            )
        )
        from .quality import meal_penalty, meal_due, is_meal
        from .preferences import fit_score

        next_beam.sort(key=lambda p: -fit_score(p, c))
        if meal_due(c) and position < c.count - 1:
            next_beam.sort(key=lambda p: max(0, sum(is_meal(x) for x in p["places"]) - 1))
        # 한 곳만 새로운 곳으로(app/fresh_place.py): 마지막 단계에서 새로운 종류가 정확히 1곳인 조합을 앞세운다(켜지 않으면 0).
        # 식사 배치 정렬보다 먼저 해서 식사 배치가 더 강한 키로 남는다(tier 와 같은 순서).
        from .fresh_place import fresh_penalty

        final_step = position == c.count - 1
        if final_step:
            next_beam.sort(key=lambda p: fresh_penalty(p, c))
        if position == c.count - 1:
            next_beam.sort(key=lambda p: meal_penalty(p, c))
        from .request_intent import plan_penalty

        next_beam.sort(key=lambda p: plan_penalty(p, c))
        from .option_diversity import composition_beam

        # 구성 할당은 위 정렬의 앞쪽 키(요청 조건·식사 배치·선호·요청 낱말)가 같은 후보끼리만 자리를 옮긴다.
        # 한 종류에 집중(focus)하는 요청에서는 구성을 섞지 않는다.
        words = re.findall(r"[가-힣A-Za-z0-9]{2,}", c.request)

        def tier(p):
            meal = (
                meal_penalty(p, c)
                if final_step
                else max(0, sum(is_meal(x) for x in p["places"]) - 1)
                if meal_due(c)
                else 0
            )
            return (
                plan_penalty(p, c),
                meal,
                fresh_penalty(p, c) if final_step else 0,
                -fit_score(p, c),
                -sum(w in (x["name"] + " " + x["category"]) for x in p["places"] for w in words),
            )

        beam = [
            p["places"]
            for p in composition_beam(
                next_beam, 60, tier=tier, final=final_step, enabled=c.theme_mode != "focus"
            )
        ]
        if not beam:
            break
    final = []
    sets = []
    if beam and len(beam[0]) == c.count:
        for selected in beam:
            ids = {p["id"] for p in selected}
            if ids in sets:
                continue
            plan, error = evaluate(selected, c)
            if plan:
                final.append(plan)
                sets.append(ids)
    from .option_diversity import select_options, reserve_candidates
    from .config import option_selector

    experience = option_selector() == "experience"
    # 모든 선택 모드에서 식사·요청 활동 미충족 안을 먼저 빼고 고른다. recommend()·조건 완화가 고른 뒤 이 안들을 버리므로,
    # 나중에 빼면 식사 장소가 적은 동네(예: 강릉 안목해변)에서 3안을 골라 놓고 1안만 남는다.
    from .condition_audit import audit_plan

    final = prefer_festival(
        [p for p in (audit_plan(p, c) for p in final) if not unmet_composition(p)]
    )
    diagnostics = {}
    pool_before_selection = list(final)
    final = select_options(final, c, diagnostics, stage=stage)
    if c.date_subcategory:
        diagnostics["classification"] = classification_diagnostics(c, pool, final)
    result = dict(
        plans=final,
        status="ok" if final else "constraints_unmet",
        reasons=[k for k, _ in reasons.most_common(5)] if len(final) < 3 else [],
        suggestions=[
            "조건은 자동 완화하지 않았습니다. 시간·"
            + ("" if c.budget_unlimited else "예산·")
            + "테마·예약 가능 여부를 수정해 다시 검색하세요."
        ]
        if len(final) < 3
        else [],
        search_note="최대 60개 빔 후보 내 탐색 결과이며 가능한 모든 일정의 존재를 보장하지 않습니다.",
        diagnostics=diagnostics,
    )
    if experience:
        # 가격 확인 뒤 필수 조건으로 빠지는 코스를 채울 예비 후보. 응답·저장 전에 반드시 지운다.
        result["reserve"] = reserve_candidates(pool_before_selection, final, c, limit=12)
    return result


def classification_diagnostics(c, pool, plans):
    """데이트 분류를 어떻게 썼는지. preference(화면이 넣은 분류)면 분류에 맞는 장소가 부족했는지를 남긴다."""
    from .taxonomy import classification_strict, matches_classification
    from .quality import is_meal

    themes = classification_themes(c)
    others = lambda plan: sum(
        not matches_classification(p, themes) and not (c.include_meal and is_meal(p))
        for p in plan["places"]
    )
    filler = [others(plan) for plan in plans]
    return dict(
        subcategory=c.date_subcategory,
        applied="filter" if classification_strict(c) else "preference",
        themes=themes,
        matching_candidates=sum(matches_classification(p, themes) for p in pool),
        candidates=len(pool),
        other_places_per_plan=filler,
        shortfall=any(filler),
    )


def unmet_composition(plan):
    return any(
        r["condition"] in ("meal", "request_activity") and r["state"] == "unmet"
        for r in plan["condition_checks"]
    )


def recommend(c):
    """조건만으로 코스를 고른다. 네이버 블로그 검색 결과는 후보·순위·이유 문장 어디에도 쓰지 않는다(특약 1.2, app/course_search.py)."""
    from .request_intent import normalize

    c = normalize(c)
    from .condition_audit import audit_plan
    from .perf_trace import span

    with span("planner.strict"):
        result = recommend_strict(c)
    # Activity and meal composition are scored during beam search; retry them too if unmet.
    checked = [audit_plan(p, c) for p in result["plans"]]
    result["plans"] = [
        p
        for p in checked
        if not any(
            r["condition"] in ("meal", "request_activity") and r["state"] == "unmet"
            for r in p["condition_checks"]
        )
    ]
    if result["plans"]:
        result["plans"] = [audit_plan(p, c) for p in result["plans"]]
        return result
    from .search_relaxation import search_progressively

    out = {}
    with span("planner.relaxation"):
        alternatives = search_progressively(c, out)
    if not alternatives:
        return result
    return with_selection(
        dict(
            plans=[audit_plan(p, c) for p in alternatives],
            status="best_effort",
            reasons=["모든 조건을 만족하는 일정 대신 조건에 가까운 대안 코스를 찾았습니다."],
            suggestions=["각 코스에 표시된 차이를 보고 조건을 수정하거나 장소를 교체해 주세요."],
            strict_failure=result.get("status"),
            search_note="조건 차이와 이동·비용을 점수로 비교한 후보입니다. 미확인 운영정보·비용은 별도 확인이 필요합니다.",
        ),
        out,
        result,
        c,
    )


def with_selection(alternative, out, strict, c):
    """대체 경로 결과에 최종 코스를 고른 선택의 진단을 싣는다. 엄격 탐색의 선택 진단은 비교용으로 따로 둔다.
    experience 모드의 예비 후보(reserve)도 넘긴다(응답·저장 전에 _finish가 지운다)."""
    diagnostics = dict(out.get("diagnostics") or {})
    if (strict.get("diagnostics") or {}).get("option_selection"):
        diagnostics["option_selection_strict"] = strict["diagnostics"]["option_selection"]
    alternative["diagnostics"] = diagnostics
    if out.get("reserve"):
        from .condition_audit import audit_plan

        alternative["reserve"] = [audit_plan(p, c) for p in out["reserve"]]
    return alternative


def replacements(plan, index, locked):
    c = Conditions.model_validate(plan["conditions"])
    if index < 0 or index >= len(plan["places"]):
        raise ValueError("잘못된 장소 순서입니다.")
    if index in set(locked) | set(c.locked):
        raise ValueError("고정한 장소는 먼저 고정을 해제하세요.")
    alternatives = []
    from .quality import pool as quality_pool
    from .leg_modes import middle_after
    from .festival_time import set_change_note

    # 지각을 반영해 저장한 코스(plan['delay_recovery'])는 그 지연을 다시 넣어 후보를 계산한다 — 넣지 않으면 후보의 시간표가 '늦지 않은 것'으로 돌아간다.
    # 같은 자리의 장소만 바뀌므로 장소 번호로 적힌 지연이 그대로 맞는다. 이미 종료 시각을 넘긴 코스는 지금 끝나는 시각까지 허용(delayed_conditions).
    # 지연 기록이 없는 코스는 delays=None·ec=c 라 예전과 똑같다. 저장할 때 기록을 이어 붙이는 것은 app/main.py replace.
    # 2026-11-24: 그 지연·종료 허용·장소 수 규칙은 plan_rules.reevaluate 한 곳에 있다('빼고 진행'으로 장소 수가 요청 수보다 적은 코스도 후보가 나온다).
    from .delay_check import kept_note
    from .plan_rules import reevaluate

    pool = quality_pool(c) if plan.get("best_effort") else candidates(c)
    for p in pool:
        if any(
            w.lower() in (p["name"] + " " + p["category"] + " " + " ".join(p["tags"])).lower()
            for w in c.avoid
            if w
        ):
            continue
        if p["id"] in {x["id"] for x in plan["places"]}:
            continue
        chosen = list(plan["places"])
        chosen[index] = p
        if (
            not plan.get("best_effort")
            and c.theme_mode == "focus"
            and len({x["category"] for x in chosen}) > 1
        ):
            continue
        # 중간 축제는 되도록 원래 자리에 둔다(evaluate festival_hint). 그래도 자리가 바뀌거나 빠지는 후보는 고르기 전에 알린다(festival_change).
        updated, error = reevaluate(
            plan,
            chosen,
            c,
            late_end=True,
            soft=bool(plan.get("best_effort")),
            festival_hint=middle_after(plan),
        )
        if not error:
            set_change_note(updated, plan)
            if plan.get("course_search"):
                updated["course_search"] = plan["course_search"]
            if plan.get("best_effort"):
                from .best_effort import annotate

                updated = annotate(updated, c)
            updated["delta"] = dict(
                minutes=updated["minutes"] - plan["minutes"],
                cost=[updated["total"][i] - plan["total"][i] for i in (0, 1)],
                total_before=list(plan["total"]),
            )
            updated["change_reason"] = (
                "앞뒤 이동·시간·비용과 요청 조건 차이를 다시 계산했습니다." + kept_note(plan)
            )
            alternatives.append(updated)
    if plan.get("best_effort"):
        alternatives.sort(key=lambda p: p["penalty"])
    from .condition_audit import audit_plan
    from .preferences import operating_source_current
    from .data_quality import place_coverage

    alternatives.sort(
        key=lambda option: (
            option.get("penalty", 0),
            not operating_source_current(option["places"][index]),
            distance(plan["places"][index], option["places"][index]),
        )
    )
    for option in alternatives:
        place = option["places"][index]
        option["replacement_evidence"] = dict(
            distance_m=round(distance(plan["places"][index], place) * 1000),
            coverage=place_coverage(place),
            scope="기존 장소에서 직선거리 · 실제 이동 거리와 다름",
        )
    return [audit_plan(p, c) for p in alternatives[:8]]
