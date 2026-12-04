from __future__ import annotations

import asyncio
import json
from contextlib import aclosing
from datetime import date
from typing import Annotated, Any, AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, FiniteFloat, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.types import Send

from app.core.database import get_db
from app.core.settings_store import get_runtime_settings
from app.mcp.artifact_bus import artifact_bus
from app.models.entities import DEFAULT_TEAM_SESSION_TITLE, TeamArtifact, TeamMessage, TeamSession
from app.quant.daily_rules import AShareCode
from app.team.agentteams_bridge import stream_agentteams_chat
from app.team.agentteams_control import is_agentteams_primary_enabled
from app.team.orchestrator import (
    TEAM_ROSTER,
    serialize_artifact,
    serialize_message,
    serialize_session,
    stream_team_chat,
)
from app.team.research_plan import CAPABILITIES
from app.team.workspace import public_artifact, stream_workspace_chat


team_router = APIRouter(prefix="/api/team", tags=["team"])


class TeamSessionCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)] | None = None


class FocusRange(BaseModel):
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def ordered(self):
        if self.end_date < self.start_date:
            raise ValueError("起始日期须早于或等于截止日期")
        return self


class TeamChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    workspace: bool = False
    focus_symbol: AShareCode | None = None
    focus_days: int | None = Field(default=None, ge=1, le=250)
    focus_range: FocusRange | None = None
    account_id: int | None = Field(default=None, gt=0)
    artifact_id: int | None = Field(default=None, gt=0)
    run_spec: dict[str, Any] | None = None
    chart_context: dict[str, Any] | None = None
    client_request_id: Annotated[str, StringConstraints(max_length=80, pattern=r"^[a-zA-Z0-9_-]*$")] = ""


def _get_session_or_404(db: Session, session_id: int) -> TeamSession:
    session = db.get(TeamSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="投研会话不存在")
    return session


@team_router.get("/roster")
def get_roster(db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = get_runtime_settings(db)
    return {
        "roster": TEAM_ROSTER,
        "llm_fast_model": cfg["llm_fast_model"],
        "llm_reasoning_model": cfg["llm_reasoning_model"],
        "llm_configured": bool((cfg["llm_api_key"] or "").strip()),
    }


@team_router.get("/research/capabilities")
def research_capabilities() -> list[dict[str, Any]]:
    return CAPABILITIES


@team_router.get("/sessions")
def list_sessions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    sessions = db.scalars(select(TeamSession).order_by(TeamSession.updated_at.desc(), TeamSession.id.desc()))
    return [serialize_session(session) for session in sessions]


@team_router.post("/sessions", status_code=201)
def create_session(
    req: TeamSessionCreate | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    session = TeamSession(title=req.title if req and req.title else DEFAULT_TEAM_SESSION_TITLE)
    db.add(session)
    db.commit()
    return serialize_session(session)


@team_router.get("/sessions/{session_id}")
def get_session(session_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    session = _get_session_or_404(db, session_id)
    messages = db.scalars(select(TeamMessage).where(TeamMessage.session_id == session_id).order_by(TeamMessage.id))
    artifacts = db.scalars(select(TeamArtifact).where(TeamArtifact.session_id == session_id).order_by(TeamArtifact.id))
    return {
        "session": serialize_session(session),
        "messages": [serialize_message(message) for message in messages],
        "artifacts": [public_artifact(serialize_artifact(artifact)) for artifact in artifacts],
    }


@team_router.delete("/sessions/{session_id}")
def delete_session(session_id: int, db: Session = Depends(get_db)) -> dict[str, bool]:
    # Lock the parent first, in the same order as chat persistence.
    result = db.execute(delete(TeamSession).where(TeamSession.id == session_id))
    if not result.rowcount:
        raise HTTPException(status_code=404, detail="投研会话不存在")
    db.execute(delete(TeamMessage).where(TeamMessage.session_id == session_id))
    db.execute(delete(TeamArtifact).where(TeamArtifact.session_id == session_id))
    db.commit()
    return {"deleted": True}


class _ChatStreamingResponse(StreamingResponse):
    body_iterator: AsyncGenerator[str, None]

    async def stream_response(self, send: Send) -> None:
        # A disconnect may interrupt the send while frames() is suspended at yield.
        async with aclosing(self.body_iterator):
            await super().stream_response(send)


@team_router.post("/sessions/{session_id}/chat")
def chat(session_id: int, req: TeamChatRequest, db: Session = Depends(get_db)) -> StreamingResponse:
    _get_session_or_404(db, session_id)
    bind = db.get_bind()
    db.rollback()

    async def frames():
        with Session(bind=bind) as stream_db:
            primary = req.workspace and req.run_spec is None and is_agentteams_primary_enabled(stream_db)
            if req.workspace:
                options = dict(
                    account_id=req.account_id, artifact_id=req.artifact_id, focus_symbol=req.focus_symbol,
                    focus_days=req.focus_days, focus_range=req.focus_range.model_dump(mode="json") if req.focus_range else None,
                    chart_context=req.chart_context, client_request_id=req.client_request_id,
                )
                if primary:
                    stream_db.rollback()
                    source = stream_agentteams_chat(stream_db, session_id, req.message, **options)
                else:
                    source = stream_workspace_chat(stream_db, session_id, req.message, run_spec=req.run_spec, **options)
            else:
                source = stream_team_chat(stream_db, session_id, req.message)
            subscription_id, queue = artifact_bus.register_stream(session_id, account_id=req.account_id, primary=primary)
            source_finished = {}

            async def enqueue_chat():
                done = None
                try:
                    async with aclosing(source):
                        async for ev in source:
                            if ev["event"] == "done":
                                done = ev
                                break
                            if ev["event"] == "message" and ev["data"].get("sender_role") == "user":
                                artifact_bus.set_turn_id(session_id, subscription_id, ev["data"]["id"])
                            elif ev["event"] == "status" and ev["data"].get("turn_id") is not None:
                                artifact_bus.set_turn_id(session_id, subscription_id, ev["data"]["turn_id"])
                            if primary and ev["event"] == "message" and ev["data"].get("sender_role") == "manager":
                                # Queue the reply behind MCP broadcasts already scheduled on this loop.
                                asyncio.get_running_loop().call_soon(queue.put_nowait, ev)
                            else:
                                queue.put_nowait(ev)
                finally:
                    artifact_bus.unregister_stream(session_id, subscription_id)
                    # Already scheduled worker broadcasts must enter the queue before the terminal frame.
                    loop = asyncio.get_running_loop()
                    if done is not None:
                        loop.call_soon(queue.put_nowait, done)
                    loop.call_soon(queue.put_nowait, source_finished)

            producer = asyncio.create_task(enqueue_chat())
            try:
                while (ev := await queue.get()) is not source_finished:
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], ensure_ascii=False, allow_nan=False)}\n\n"
                await producer
            finally:
                artifact_bus.unregister_stream(session_id, subscription_id)
                producer.cancel()
                await asyncio.gather(producer, return_exceptions=True)

    return _ChatStreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


class ConfirmResearchRequest(BaseModel):
    account_id: int | None = Field(default=None, gt=0)
    threshold: FiniteFloat | None = None
    quantity: int | None = Field(default=None, strict=True, gt=0, le=2**31 - 1)
    cost_price: FiniteFloat | None = Field(default=None, ge=0)


@team_router.post("/sessions/{session_id}/research/{artifact_id}/confirm")
def confirm_research(
    session_id: int, artifact_id: int, req: ConfirmResearchRequest | None = None, db: Session = Depends(get_db),
) -> dict[str, Any]:
    from app.team.research_actions import confirm_research_artifact

    changes = req.model_dump(exclude_unset=True, exclude={"account_id"}) if req else {}
    return confirm_research_artifact(db, session_id, artifact_id, req.account_id if req else None, changes)
