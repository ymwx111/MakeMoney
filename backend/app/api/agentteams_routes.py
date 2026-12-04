from __future__ import annotations

from typing import Awaitable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.team import agentteams_control as control


class _AgentTeamsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default validation response can echo an API key or the entire body.
                raise HTTPException(422, "请检查名称、模型 ID 和其他必填配置。") from None

        return handle


agentteams_router = APIRouter(prefix="/api/agentteams", tags=["agentteams"], route_class=_AgentTeamsRoute)


async def _result(operation: Awaitable[dict]) -> dict:
    try:
        return await operation
    except control.AgentTeamsInputError as exc:
        raise HTTPException(422, str(exc)) from None
    except control.AgentTeamsUnavailable as exc:
        raise HTTPException(503, str(exc)) from None


@agentteams_router.get("/status")
async def status(db: Session = Depends(get_db)) -> dict:
    return await control.get_cluster_status(db)


@agentteams_router.post("/providers")
async def save_provider(payload: control.ProviderInput) -> dict:
    return await _result(control.save_provider(payload.model_dump()))


@agentteams_router.post("/providers/{name}/verify")
async def verify_provider(name: control.ProviderName, payload: control.VerifyInput) -> dict:
    return await _result(control.verify_provider(name, payload.model))


@agentteams_router.patch("/agents/{kind}/{name}")
async def update_agent(kind: control.AgentKind, name: control.AgentName, payload: control.AgentPatch) -> dict:
    return await _result(control.update_agent(kind, name, payload.model_dump()))


@agentteams_router.post("/workers")
async def create_worker(payload: control.WorkerInput) -> dict:
    return await _result(control.create_worker(payload.model_dump()))

