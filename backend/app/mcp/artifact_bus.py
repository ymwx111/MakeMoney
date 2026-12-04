from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from threading import Lock
from typing import Any
from uuid import uuid4

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.entities import TeamArtifact, TeamSession
from app.team.orchestrator import serialize_artifact
from app.team.research import json_data
from app.team.workspace import public_artifact


@dataclass(frozen=True)
class ActiveTurnContext:
    session_id: int
    turn_id: int | None
    account_id: int | None
    primary: bool = False


@dataclass
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]
    context: ActiveTurnContext


class ArtifactBus:
    def __init__(self) -> None:
        self._lock = Lock()
        self._subscriptions: dict[int, dict[str, _Subscriber]] = {}

    def register_stream(
        self, session_id: int, *, turn_id: int | None = None, account_id: int | None = None, primary: bool = False,
    ) -> tuple[str, asyncio.Queue[dict[str, Any]]]:
        subscription_id = uuid4().hex
        subscriber = _Subscriber(asyncio.get_running_loop(), asyncio.Queue(), ActiveTurnContext(
            session_id, turn_id, account_id, primary,
        ))
        with self._lock:
            self._subscriptions.setdefault(session_id, {})[subscription_id] = subscriber
        return subscription_id, subscriber.queue

    def set_turn_id(self, session_id: int, subscription_id: str, turn_id: int) -> None:
        with self._lock:
            subscriber = self._subscriptions.get(session_id, {}).get(subscription_id)
            if subscriber is not None:
                subscriber.context = replace(subscriber.context, turn_id=turn_id)

    def unregister_stream(self, session_id: int, subscription_id: str) -> None:
        with self._lock:
            subscribers = self._subscriptions.get(session_id)
            if subscribers is not None:
                subscribers.pop(subscription_id, None)
                if not subscribers:
                    del self._subscriptions[session_id]

    def get_turn_context(self, session_id: int) -> ActiveTurnContext | None:
        with self._lock:
            subscribers = self._subscriptions.get(session_id)
            if subscribers:
                # A queued chat has no turn yet. A direct rerun can overlap an active Matrix turn.
                contexts = (subscriber.context for subscriber in reversed(subscribers.values()))
                return max(contexts, key=lambda context: (context.turn_id is not None, context.primary))
            return None

    def unique_primary_session_id(self) -> int | None:
        with self._lock:
            active_primary = [
                session_id for session_id, subscribers in self._subscriptions.items()
                if any(subscriber.context.primary is True for subscriber in subscribers.values())
            ]
            return active_primary[0] if len(active_primary) == 1 else None

    def publish_research_artifact(
        self, session_id: int | None, payload: dict[str, Any], *, tool_name: str, db_bind=None,
    ) -> dict[str, Any] | None:
        if session_id is None:
            session_id = self.unique_primary_session_id()
        if session_id is None or session_id <= 0:
            return None

        context = self.get_turn_context(session_id)
        turn_id = payload.get("turn_id") or (context.turn_id if context else None) or 0
        sanitized = json_data({**payload, "turn_id": turn_id, "version": 1, "mcp_tool": tool_name})
        with Session(bind=db_bind) if db_bind is not None else SessionLocal() as db:
            # Take the parent write lock first, matching chat persistence and session deletion.
            session = db.execute(update(TeamSession).where(TeamSession.id == session_id).values(updated_at=func.now()))
            if not session.rowcount:
                return None
            row = TeamArtifact(
                session_id=session_id,
                artifact_type="research",
                title=str(payload.get("title") or tool_name)[:128],
                ref_id=str(turn_id),
                payload_json=json.dumps(sanitized, ensure_ascii=False, allow_nan=False),
            )
            db.add(row)
            db.expire_on_commit = False
            db.commit()
            serialized = public_artifact(serialize_artifact(row))

        event = {"event": "artifact", "data": serialized}
        with self._lock:
            for subscriber in self._subscriptions.get(session_id, {}).values():
                if context and context.primary and subscriber.context.turn_id != turn_id:
                    continue
                try:
                    subscriber.loop.call_soon_threadsafe(subscriber.queue.put_nowait, event)
                except RuntimeError:
                    if not subscriber.loop.is_closed():
                        raise
        return serialized


artifact_bus = ArtifactBus()
