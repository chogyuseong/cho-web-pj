"""코스 API: 추천 만들기, 열기, 장소·수단·순서 바꾸기, 되돌리기, 주변 식당·주차·레저."""

import copy

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import store, web_security
from .api_common import changeable_plan_row, plan_row, route_refresh_allowed
from .models import Conditions, PlaceId, RequestItemId, TransportMode
from .planner import replacements

router = APIRouter()


class ParseInput(BaseModel):
    text: str = Field(max_length=4000)
    people: int = Field(default=2, ge=1, le=20)
    explicit_people: bool = False
    # 화면에서 뺀 해석 항목 id(app/request_intent.py 의 items[].id).
    ignore: list[RequestItemId] = Field(default_factory=list, max_length=40)


@router.post("/api/conditions/parse")
def parse(data: ParseInput):
    from .request_intent import interpret, resolved_patch

    # 입력 글은 해석에만 쓰고 저장하거나 로그로 남기지 않는다.
    parsed = interpret(data.text, tuple(sorted(set(data.ignore))))
    patch = dict(resolved_patch(parsed, data.people, data.explicit_people))
    warnings = [
        "입력 글에서 확인한 활동·인원·예산·이동수단을 적용했어요. 폼에서 확인하고 수정할 수 있어요.",
        "추천 지역과 시작 위치가 같은 시·도인지 확인해 주세요.",
    ]
    if parsed["excluded"]:
        warnings.append("제외 요청은 코스 추천 시 장소 유형과 대조해 적용해요.")
    warnings.extend(parsed["warnings"])
    # unparsed 는 예전처럼 입력 글 그대로다(호환). 반영하지 못한 조각은 not_understood 에 나눠 담는다.
    return dict(
        patch=patch,
        warnings=warnings,
        unparsed=data.text,
        understood=parsed["items"],
        ignored=parsed["ignored"],
        not_understood=parsed["unparsed"],
    )


@router.post("/api/plans")
def create(data: Conditions, request: Request):
    from .recommendation_service import generate
    from .service_time import past_visit_message

    # 새 추천만 지난 날짜·시각을 막는다. 저장된 코스의 열기·공유·교체·수단 변경은 이 검사를 거치지 않는다.
    past = past_visit_message(data)
    if past:
        raise HTTPException(422, past)
    try:
        return generate(data, request.state.owner)
    except store.PlanTooLarge as exc:
        raise HTTPException(413, str(exc))


@router.get("/api/plans/{id}")
def get_plan(id: str, request: Request):
    _, plan = plan_row(id, request.state.owner)
    # 만든 브라우저만 받으므로 늘 True. 예전 화면 코드가 이 값을 읽어 남겨 둔다.
    plan["can_edit"] = True
    return plan


@router.get("/api/plans/{id}/restaurant-matches")
def matched_restaurants(id: str, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    from .restaurants import restaurant_matches

    return restaurant_matches(plan)


@router.get("/api/plans/{id}/restaurants")
def nearby_restaurants(id: str, request: Request, after_index: int = Query(default=0, ge=0, le=4)):
    _, plan = changeable_plan_row(id, request.state.owner)
    from .restaurants import search_nearby

    key = "local-rate:" + request.state.owner
    if store.cached(key):
        raise HTTPException(429, "주변 식당 검색은 잠시 후 다시 시도해 주세요.")
    web_security.require_ip(
        "local-search",
        "DATEMATE_IP_LOCAL_SEARCHES_PER_MINUTE",
        30,
        "주변 식당 검색은 잠시 후 다시 시도해 주세요.",
    )
    store.cache(key, True, 1)
    try:
        return search_nearby(plan, after_index)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


# 같은 브라우저가 주차장 검색을 연달아 누를 때 두 번째를 막는 시간(초).
PARKING_REPEAT_SECONDS = 1


@router.get("/api/plans/{id}/parking")
def nearby_parking(id: str, request: Request):
    """자동차로 도착하는 장소 근처 주차장. 결과 화면에서만 부르며 계획은 바꾸지 않는다."""
    _, plan = changeable_plan_row(id, request.state.owner)
    from .parking import parking_near

    key = "parking-rate:" + request.state.owner
    if store.cached(key):
        raise HTTPException(429, "주차장 검색은 잠시 후 다시 시도해 주세요.")
    web_security.require_ip(
        "local-search",
        "DATEMATE_IP_LOCAL_SEARCHES_PER_MINUTE",
        30,
        "주차장 검색은 잠시 후 다시 시도해 주세요.",
    )
    store.cache(key, True, PARKING_REPEAT_SECONDS)
    return parking_near(plan)


class ReplaceInput(BaseModel):
    index: int = Field(ge=0, le=4)
    locked: list[int] = Field(default_factory=list, max_length=5)
    replacement_id: str | None = Field(default=None, max_length=150)


@router.get("/api/plans/{id}/meal-rescue")
def recommend_meal_rescue(id: str, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    from .restaurants import meal_rescue

    return meal_rescue(plan)


@router.post("/api/plans/{id}/alternatives")
def alternatives(id: str, data: ReplaceInput, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    try:
        from .pricing import price_plans

        options = price_plans(replacements(plan, data.index, data.locked))
        from .preferences import filter_required

        options = filter_required(options)
        for option in options:
            option["delta"]["cost"] = [option["total"][i] - plan["total"][i] for i in (0, 1)]
            option["delta"]["total_before"] = list(plan["total"])
        return {"alternatives": options}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/api/plans/{id}/replace")
def replace(id: str, data: ReplaceInput, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    route_refresh_allowed(
        plan,
        "replace",
        request.state.owner,
        "자동차 길찾기를 다시 확인하는 중이에요. 잠시 후 다시 바꿔 주세요.",
    )
    try:
        options = replacements(plan, data.index, data.locked)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    chosen = next(
        (p for p in options if p["places"][data.index]["id"] == data.replacement_id), None
    )
    if not chosen:
        raise HTTPException(422, "선택 조건을 만족하는 대체 장소가 없습니다.")
    from .pricing import price_plans

    updated = price_plans([chosen])[0]
    from .preferences import hard_blocks

    if hard_blocks(updated):
        raise HTTPException(409, "필수 조건을 충족하지 않아 교체할 수 없어요.")
    from .plan_changes import save_change
    from .delay_check import kept_record

    try:
        # 지각을 반영한 코스에서 장소를 바꾸면 후보(planner.replacements)가 이미 그 지연을 넣어 계산돼 있다 — 기록을 이어 붙인다.
        return save_change(updated, plan, request.state.owner, recovery=kept_record(plan, "place"))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


class LegModeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int = Field(ge=0, le=5)
    mode: TransportMode


class TransportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default: TransportMode | None = None
    legs: list[LegModeInput] = Field(default_factory=list, max_length=6)
    # 코스 끝(저녁)·중간(낮)에 둔 축제로 가는 구간(festival_visit.leg — 구간 번호 밖, app/festival_time.py)의 수단.
    # 중간 축제 뒤 '행사장 → 다음 장소'는 보통 구간이라 legs 의 index 로 바꾼다(app/leg_modes.endpoints).
    festival: TransportMode | None = None


@router.post("/api/plans/{id}/transport")
def change_transport(id: str, data: TransportInput, request: Request):
    """구간별 또는 전체 이동 수단을 바꿔 새 버전으로 저장한다. 되돌리기는 /undo."""
    from .leg_modes import Blocked, NoChange, apply_change, prepare_change

    if data.default is None and not data.legs and data.festival is None:
        raise HTTPException(422, "바꿀 구간이나 이동 수단을 골라 주세요.")
    if len({leg.index for leg in data.legs}) != len(data.legs):
        raise HTTPException(422, "같은 구간을 두 번 골랐어요.")
    _, plan = changeable_plan_row(id, request.state.owner)
    try:
        prepared = prepare_change(
            plan, data.default, [(leg.index, leg.mode) for leg in data.legs], data.festival
        )
    except NoChange as exc:
        raise HTTPException(422, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    route_refresh_allowed(
        prepared["conditions"],
        "transport",
        request.state.owner,
        "자동차 길찾기를 다시 확인하는 중이에요. 잠시 후 다시 바꿔 주세요.",
    )
    try:
        updated, summary = apply_change(plan, prepared)
    except Blocked as exc:
        raise HTTPException(409, str(exc))
    from .condition_audit import audit_plan
    from .preferences import hard_blocks

    blocked = hard_blocks(audit_plan(copy.deepcopy(updated)))
    if blocked:
        labels = ", ".join(dict.fromkeys(b["label"] for b in blocked))
        raise HTTPException(409, f"필수로 고른 조건({labels})을 지키지 못해 바꾸지 않았어요.")
    from .plan_changes import save_change

    # 지각 복구 기록이 있는 코스는 기록을 이어 붙인다 — apply_change 가 그 지연을 넣어 시간표를 다시 짰으므로
    # 기록을 지우면 지각 확인(delay_check.carried_delay)이 '지연 없는 시각'으로 잘못 본다. 기록이 없으면 예전과 같다(None).
    # kept='transport': 이 코스는 '지각 반영'이 아니라 '수단 변경'으로 만들어졌다는 표시(delay_check.kept_record). 화면의 되돌리기 단추가
    # 다시 열었을 때도 '수단 변경 되돌리기'로 보이게 한다(되돌리면 지각을 반영한 바로 앞 코스로 간다 — 지연은 남는다).
    from .delay_check import kept_record

    record = kept_record(plan, "transport")
    try:
        saved = save_change(updated, plan, request.state.owner, recovery=record, kind="transport")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    saved["transport_change"] = summary
    return saved


class ReorderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 제안받은 순서 그대로의 장소 id 목록(app/order_suggestion.suggest 의 order). 서버가 다시 계산한 제안과 같을 때만 저장한다.
    order: list[PlaceId] = Field(min_length=2, max_length=5)
    # True: 제안이 아니라 사용자가 정한 순서(2026-11-26 카드 ↑/↓, app/order_suggestion.apply_manual). 같은 계산·같은 저장, 이동이 줄지 않아도 바꾼다.
    manual: bool = False


@router.get("/api/plans/{id}/order-suggestion")
def order_suggestion(id: str, request: Request):
    """읽기 전용: 같은 장소를 다른 순서로 돌면 이동이 줄어드는지(app/order_suggestion.py). 외부 호출·저장 없음. 만든 브라우저만."""
    _, plan = plan_row(id, request.state.owner)
    from .order_suggestion import suggest

    return suggest(plan)


@router.post("/api/plans/{id}/reorder")
def reorder(id: str, data: ReorderInput, request: Request):
    """제안한 순서로 바꿔 새 버전으로 저장한다(되돌리기는 /undo). 자동차 구간은 저장할 때 실제 길찾기로 다시 확인한다."""
    _, plan = changeable_plan_row(id, request.state.owner)
    route_refresh_allowed(
        plan,
        "reorder",
        request.state.owner,
        "자동차 길찾기를 다시 확인하는 중이에요. 잠시 후 다시 바꿔 주세요.",
    )
    from .order_suggestion import Refused, apply, apply_manual

    try:
        return (apply_manual if data.manual else apply)(plan, data.order, request.state.owner)
    except Refused as exc:
        raise HTTPException(409, str(exc))


@router.post("/api/plans/{id}/undo")
def undo(id: str, request: Request):
    row, plan = plan_row(id, request.state.owner)
    if not row["parent"]:
        raise HTTPException(422, "되돌릴 변경이 없습니다.")
    return plan_row(row["parent"], request.state.owner)[1]


@router.post("/api/plans/{id}/leisure-options")
def leisure_options(id: str, data: ReplaceInput, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    from .leisure import options, message as leisure_message

    try:
        diagnostics = {}
        rows = options(plan, data.index, data.locked, discover=True, diagnostics=diagnostics)
        return {
            "options": [
                {
                    "place": r["plan"]["places"][data.index],
                    "distance_m": r["distance_m"],
                    "delta": r["plan"]["delta"],
                    # 이 레저로 바꾸면 축제 방문이 달라지는지(app/festival_time.change_note). 없으면 None.
                    "festival_change": r["plan"].get("festival_change"),
                    "total": r["plan"]["total"],
                    "sport": r["sport"],
                }
                for r in rows
            ],
            "message": leisure_message(Conditions.model_validate(plan["conditions"])),
            "diagnostics": diagnostics,
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/api/plans/{id}/leisure-select")
def leisure_select(id: str, data: ReplaceInput, request: Request):
    _, plan = changeable_plan_row(id, request.state.owner)
    from .leisure import options

    try:
        rows = options(plan, data.index, data.locked)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    chosen = next(
        (r["plan"] for r in rows if r["plan"]["places"][data.index]["id"] == data.replacement_id),
        None,
    )
    if not chosen:
        raise HTTPException(
            409, "현재 조건에 맞지 않거나 후보가 바뀌었어요. 주변 레저를 다시 확인해 주세요."
        )
    from .pricing import price_plans
    from .preferences import hard_blocks

    updated = price_plans([chosen])[0]
    if hard_blocks(updated):
        raise HTTPException(409, "필수 조건에 맞지 않아 교체하지 않았어요.")
    from .recommendation_summary import enrich

    enrich(updated)
    from .plan_changes import save_change
    from .delay_check import kept_record

    try:
        # 레저 후보(leisure.options)도 지각을 반영한 코스의 지연을 넣어 계산돼 있다 — 기록을 이어 붙인다(장소 바꾸기와 같음).
        return save_change(updated, plan, request.state.owner, recovery=kept_record(plan, "place"))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
