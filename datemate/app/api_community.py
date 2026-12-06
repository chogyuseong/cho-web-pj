"""후기·신고와 장소/코스 질문(채팅) API."""

import os
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import store, web_security
from .api_common import plan_row
from .catalog import get_place
from .models import ChatInput, ReviewInput
from .rag import ask

router = APIRouter()


@router.get("/api/plans/{id}/reviews")
def reviews(id: str, request: Request):
    row, _ = plan_row(id, request.state.owner)
    return store.reviews(row["aggregate_key"], request.state.owner)


@router.put("/api/plans/{id}/review")
def review(id: str, data: ReviewInput, request: Request):
    row, _ = plan_row(id, request.state.owner)
    web_security.require_ip(
        "review", "DATEMATE_IP_REVIEWS_PER_MINUTE", 20, "후기 작성은 잠시 후 다시 시도해 주세요."
    )
    try:
        store.put_review(row["aggregate_key"], request.state.owner, data)
    except ValueError as exc:
        raise HTTPException(429, str(exc))
    return store.reviews(row["aggregate_key"], request.state.owner)


@router.delete("/api/reviews/{id}")
def delete_review(id: str, request: Request):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT author FROM reviews WHERE id=?", (id,)).fetchone()
        if not row:
            raise HTTPException(404, "후기를 찾을 수 없습니다.")
        if row["author"] != request.state.owner:
            raise HTTPException(403, "본인의 후기만 삭제할 수 있습니다.")
        db.execute("DELETE FROM reports WHERE review_id=?", (id,))
        db.execute("DELETE FROM reviews WHERE id=?", (id,))
    return {"deleted": True}


class ReportInput(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/api/reviews/{id}/report")
def report(id: str, data: ReportInput, request: Request):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM reviews WHERE id=?", (id,)).fetchone():
            raise HTTPException(404, "후기를 찾을 수 없습니다.")
        db.execute(
            "INSERT INTO reports VALUES(?,?,?,?) ON CONFLICT(review_id,author) DO UPDATE SET reason=excluded.reason,created=excluded.created",
            (id, request.state.owner, data.reason, time.time()),
        )
    return {
        "reported": True,
        "notice": "신고 접수됨. 자동 삭제되지 않으며 관리자 검토가 필요합니다.",
    }


def scope_ids(kind, id, mode, owner):
    """질문 범위의 장소 id 와, 코스 질문이면 그 코스(만든 브라우저 것만)를 돌려준다."""
    if kind == "place":
        if not get_place(id, mode):
            raise HTTPException(404, "장소를 찾을 수 없습니다.")
        return [id], None
    _, plan = plan_row(id, owner)
    if plan["conditions"]["mode"] != mode:
        raise HTTPException(422, "일정 데이터 모드가 일치하지 않습니다.")
    return [p["id"] for p in plan["places"]], plan


@router.get("/api/chat/{kind}/{id}")
def chat_history(
    kind: Literal["place", "plan"],
    id: str,
    request: Request,
    mode: Literal["demo", "real"] = "demo",
):
    scope_ids(kind, id, mode, request.state.owner)
    return {"messages": store.history(request.state.owner, f"{mode}:{kind}:{id}")}


@router.post("/api/chat/{kind}/{id}")
def chat(kind: Literal["place", "plan"], id: str, data: ChatInput, request: Request):
    if not store.reserve_budget(
        [("chat:" + request.state.owner, int(os.getenv("DATEMATE_USER_CHATS_PER_MINUTE", "6")))],
        int(time.time() // 60),
    ):
        raise HTTPException(
            429, "질문이 많아요. 잠시 후 다시 시도해 주세요.", headers={"Retry-After": "60"}
        )
    web_security.require_ip(
        "chat", "DATEMATE_IP_CHATS_PER_MINUTE", 12, "질문이 많아요. 잠시 후 다시 시도해 주세요."
    )
    ids, plan = scope_ids(kind, id, data.mode, request.state.owner)
    scope = f"{data.mode}:{kind}:{id}"
    from .plan_chat import answer_plan

    result = answer_plan(plan, data.question) if plan else None
    if result is None:
        result = ask(
            ids,
            data.question,
            data.mode,
            store.history(request.state.owner, scope),
            plan=plan,
            owner=request.state.owner,
        )
    store.chat_save(request.state.owner, scope, data.question, result["answer"])
    return result
