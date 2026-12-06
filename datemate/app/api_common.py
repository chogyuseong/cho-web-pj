"""여러 API 라우터가 함께 쓰는 코스 소유자 확인과 재조회 제한."""

import json

from fastapi import HTTPException

from . import store, web_security
from .models import Conditions


def plan_row(id, owner):
    """만든 브라우저(owner)의 코스만 연다. 공유받은 사람은 공유 토큰 경로(app/sharing.py)만 쓴다.

    safety 미들웨어도 /api/plans/{id}… 와 /api/chat/plan/{id} 를 같은 기준으로 먼저 막는다. 여기서 한 번 더
    확인해, 미들웨어의 주소 규칙이 바뀌어도 코스 내용이 다른 브라우저에 나가지 않게 한다.
    남의 코스와 없는 코스는 구별하지 않고 둘 다 404 로 답한다(존재 여부를 드러내지 않는다).
    """
    row = store.get_plan(id)
    if not row or not owner or row["owner"] != owner:
        raise HTTPException(404, "일정을 찾을 수 없습니다.")
    from .condition_audit import audit_plan

    plan = audit_plan(json.loads(row["payload"]))
    from .experience import verification_summary

    plan["verification"] = verification_summary(plan)
    from .recommendation_summary import enrich

    enrich(plan)
    return row, plan


def changeable_plan_row(id, owner):
    """plan_row + 경로·주변 검색을 다시 하는 요청의 검사.

    21일 보관 기한이 지나 네이버 검색 장소의 좌표를 지운 코스(app/naver_terms.strip_plan)는 다시 계산할 수 없어 409 로 거절한다.
    """
    from .naver_terms import ensure_changeable

    row, plan = plan_row(id, owner)
    ensure_changeable(plan)
    return row, plan


def refresh_allowed(kind, owner, message):
    """Forced provider re-reads: one per 5 s per browser and a shared IP-range cap."""
    key = kind + "-refresh:" + owner
    if store.cached(key):
        raise HTTPException(429, message)
    web_security.require_ip("refresh", "DATEMATE_IP_REFRESHES_PER_MINUTE", 12, message)
    store.cache(key, True, 5)


def route_refresh_allowed(plan, kind, owner, message):
    """실제 장소 코스에 자동차 구간이 있으면 길찾기를 다시 부르므로 재요청 제한을 건다."""
    from .leg_modes import uses_car

    conditions = (
        plan if isinstance(plan, Conditions) else Conditions.model_validate(plan["conditions"])
    )
    if conditions.mode == "real" and uses_car(conditions):
        refresh_allowed(kind, owner, message)
