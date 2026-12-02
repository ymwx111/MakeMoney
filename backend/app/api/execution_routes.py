from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from secrets import compare_digest
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.runtime_guard import get_local_session_token
from app.execution import conditional_orders, live_risk, order_service
from app.execution.bridge_client import BridgeUnavailable
from app.models.entities import ArmedConditionalOrder, BrokerOrder, ExecutionHaltState, GuardianAccount, OrderIntent


execution_router = APIRouter(prefix="/api", tags=["execution"])
AccountId = Annotated[int, Field(gt=0, le=2**63 - 1)]
PathId = Annotated[int, Path(gt=0, le=2**63 - 1)]
Quantity = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]
Revision = Annotated[int, Field(ge=0, le=2**63 - 1)]
Price = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=4)]
Symbol = Annotated[str, Field(min_length=1, max_length=16)]
Actor = Annotated[str, Field(min_length=1, max_length=64)]


class ExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IntentRequest(ExecutionRequest):
    account_id: AccountId
    symbol: Symbol
    name: str = Field(default="", max_length=64)
    side: Literal["BUY", "SELL"]
    price: Price
    quantity: Quantity
    order_type: Literal["LIMIT"] = "LIMIT"
    source: str = Field(default="HUMAN_CONFIRM", min_length=1, max_length=32)
    account_revision: Revision | None = None


class ConfirmRequest(ExecutionRequest):
    confirmation_token: str = Field(min_length=1, max_length=128)
    account_id: AccountId | None = None
    account_revision: Revision | None = None
    symbol: Symbol | None = None
    side: Literal["BUY", "SELL"] | None = None
    price: Price | None = None
    quantity: Quantity | None = None


class HaltRequest(ExecutionRequest):
    account_id: AccountId | None = None
    reason: str = Field(min_length=1, max_length=512)
    triggered_by: Actor = "USER"


class ResumeHaltRequest(ExecutionRequest):
    account_id: AccountId | None = None
    resumed_by: Actor = "USER"
    acknowledge_unresolved: StrictBool = False


class CancelOrdersRequest(ExecutionRequest):
    account_id: AccountId
    confirm_cancel: StrictBool


class ConditionRequest(ExecutionRequest):
    account_id: AccountId
    symbol: Symbol
    name: str = Field(default="", max_length=64)
    rule_kind: Literal["HARD_STOP_LOSS", "TRAILING_TAKE_PROFIT"]
    side: Literal["SELL"] = "SELL"
    trigger_price: Price | None = None
    trailing_pct: Annotated[Decimal, Field(gt=0, lt=100, decimal_places=4)] | None = None
    quantity_cap: Quantity
    min_price_floor: Price | None = None
    expires_at: AwareDatetime
    armed_by: Actor = "USER"
    source: Literal["HUMAN", "USER", "HUMAN_CONFIRM"] = "HUMAN"


def _require_local_session(request: Request) -> None:
    tokens = request.headers.getlist("X-MakeMoney-Token")
    if len(tokens) != 1 or not tokens[0].isascii() or not compare_digest(tokens[0], get_local_session_token()):
        raise HTTPException(status_code=403, detail="Invalid or missing local session token")


_local_write = [Depends(_require_local_session)]


@contextmanager
def _execution_errors():
    try:
        yield
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except order_service.ExecutionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _serialize(row: OrderIntent | ExecutionHaltState | ArmedConditionalOrder) -> dict:
    data = {
        column.name: getattr(row, column.name)
        for column in row.__table__.columns
        if column.name != "confirmation_token_hash"
    }
    for key, value in data.items():
        if isinstance(value, datetime):
            utc = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
            data[key] = utc.isoformat().replace("+00:00", "Z")
    return data


@execution_router.post("/execution/intents", status_code=201, dependencies=_local_write)
def create_intent(payload: IntentRequest, response: Response, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        intent, token, risk = order_service.create_order_intent(db, **payload.model_dump())
    response.headers["Cache-Control"] = "no-store"
    return {**_serialize(intent), "confirmation_token": token, "risk": risk}


@execution_router.get("/execution/intents")
def list_intents(account_id: AccountId | None = None, db: Session = Depends(get_db)) -> list[dict]:
    statement = select(OrderIntent).order_by(
        case((OrderIntent.status == "UNKNOWN", 0), else_=1), OrderIntent.id.desc(),
    )
    if account_id is not None:
        statement = statement.where(OrderIntent.account_id == account_id)
    return [_serialize(intent) for intent in db.scalars(statement)]


@execution_router.post("/execution/intents/{intent_id}/confirm", dependencies=_local_write)
def confirm_intent(intent_id: PathId, payload: ConfirmRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        intent = order_service.confirm_order_intent(db, intent_id, **payload.model_dump(exclude_none=True))
    return _serialize(intent)


@execution_router.post("/execution/halt", dependencies=_local_write)
def activate_halt(payload: HaltRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        halt = order_service.activate_halt(db, **payload.model_dump())
    return _serialize(halt)


@execution_router.post("/execution/halt/resume", dependencies=_local_write)
def resume_halt(payload: ResumeHaltRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        halt = order_service.resume_halt(db, **payload.model_dump())
    return _serialize(halt)


@execution_router.post("/execution/cancel-open-orders", dependencies=_local_write)
def cancel_open_orders(payload: CancelOrdersRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        return order_service.cancel_open_orders(db, **payload.model_dump())


@execution_router.get("/execution/status")
def execution_status(account_id: AccountId | None = None, db: Session = Depends(get_db)) -> dict:
    halts = select(ExecutionHaltState).order_by(ExecutionHaltState.account_id)
    intent_count = select(func.count()).select_from(OrderIntent).where(OrderIntent.status == "UNKNOWN")
    intent_match = select(OrderIntent.id).where(
        OrderIntent.account_id == BrokerOrder.account_id,
        OrderIntent.client_order_token == BrokerOrder.short_remark_token,
        OrderIntent.status == "UNKNOWN",
    )
    broker_count = select(func.count()).select_from(BrokerOrder).where(
        BrokerOrder.status == "UNKNOWN", ~intent_match.exists(),
    )
    if account_id is not None:
        if db.get(GuardianAccount, account_id) is None:
            raise HTTPException(status_code=404, detail="Guardian account not found")
        halts = halts.where(
            ExecutionHaltState.account_id.is_(None) | (ExecutionHaltState.account_id == account_id),
        )
        intent_count = intent_count.where(OrderIntent.account_id == account_id)
        broker_count = broker_count.where(BrokerOrder.account_id == account_id)
    scopes = list(db.scalars(halts))
    return {
        "is_halted": any(halt.is_halted for halt in scopes),
        "halts": [_serialize(halt) for halt in scopes],
        "unresolved_unknown_count": db.scalar(intent_count) + db.scalar(broker_count),
        "live_risk_limits": asdict(live_risk.LIVE_RISK_LIMITS),
    }


@execution_router.get("/conditions")
def list_conditions(account_id: AccountId | None = None, db: Session = Depends(get_db)) -> list[dict]:
    statement = select(ArmedConditionalOrder).order_by(ArmedConditionalOrder.id.desc())
    if account_id is not None:
        statement = statement.where(ArmedConditionalOrder.account_id == account_id)
    return [_serialize(condition) for condition in db.scalars(statement)]


@execution_router.post("/conditions", status_code=201, dependencies=_local_write)
def create_condition(payload: ConditionRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        condition = conditional_orders.arm_conditional_order(db, **payload.model_dump())
    return _serialize(condition)


@execution_router.post("/conditions/{condition_id}/arm", dependencies=_local_write)
def arm_condition(condition_id: PathId, payload: ConditionRequest, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        condition = conditional_orders.arm_conditional_order(db, condition_id=condition_id, **payload.model_dump())
    return _serialize(condition)


@execution_router.post("/conditions/{condition_id}/revoke", dependencies=_local_write)
def revoke_condition(condition_id: PathId, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        condition = conditional_orders.revoke_conditional_order(db, condition_id)
    return _serialize(condition)


@execution_router.post("/conditions/{condition_id}/resume", dependencies=_local_write)
def resume_condition(condition_id: PathId, db: Session = Depends(get_db)) -> dict:
    with _execution_errors():
        condition = conditional_orders.resume_conditional_order(db, condition_id)
    return _serialize(condition)
