from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.settings_store import get_runtime_settings
from app.models.entities import DEFAULT_TEAM_SESSION_TITLE, TeamArtifact, TeamMessage, TeamSession
from app.team.orchestrator import (
    TEAM_ROSTER,
    serialize_artifact,
    serialize_message,
    serialize_session,
    stream_team_chat,
)


team_router = APIRouter(prefix="/api/team", tags=["team"])


class TeamSessionCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)] | None = None


class TeamChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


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
        "artifacts": [serialize_artifact(artifact) for artifact in artifacts],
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


@team_router.post("/sessions/{session_id}/chat")
def chat(session_id: int, req: TeamChatRequest, db: Session = Depends(get_db)) -> StreamingResponse:
    _get_session_or_404(db, session_id)
    bind = db.get_bind()
    db.rollback()

    async def frames():
        with Session(bind=bind) as stream_db:
            async for ev in stream_team_chat(stream_db, session_id, req.message):
                yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
