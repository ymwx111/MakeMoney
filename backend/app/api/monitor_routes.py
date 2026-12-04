from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, FiniteFloat, StrictInt, field_validator, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.data.market_data import fetch_tencent_quotes, market_data, normalize_symbol, to_tencent_code
from app.models.entities import MonitorAlert, MonitorRule
from app.scheduler.monitor import (
    MONITOR_INTERVAL_SECONDS,
    is_ashare_trading_time,
    monitor_scan_lock,
    scan_monitor_rules,
)

monitor_router = APIRouter(prefix="/api/monitor", tags=["monitor"])
NonNegativeInt = Annotated[StrictInt, Field(ge=0, le=2**31 - 1)]


class MonitorRuleFields(BaseModel):
    threshold: FiniteFloat = 0.0
    quantity: NonNegativeInt = 100
    execution_mode: Literal["NOTIFY_ONLY", "PAPER_AUTO"] = "NOTIFY_ONLY"
    one_shot: bool = True
    note: str = ""


class MonitorRuleCreate(MonitorRuleFields):
    symbol: str
    rule_type: Literal["PRICE_BELOW", "PRICE_ABOVE", "CHANGE_PCT_BELOW", "CHANGE_PCT_ABOVE", "TRAILING_TAKE_PROFIT"]
    threshold: FiniteFloat
    action_side: Literal["BUY", "SELL", "ALERT"]
    cooldown_minutes: NonNegativeInt = 60

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        code = normalize_symbol(re.sub(r"^(sh|sz|bj)\.", "", value.strip(), flags=re.I))
        if not re.fullmatch(r"[0-9]{6}", code):
            raise ValueError("请输入有效的六位 A 股代码")
        return code

    @model_validator(mode="after")
    def validate_quantity(self) -> MonitorRuleCreate:
        if self.rule_type == "TRAILING_TAKE_PROFIT":
            _validate_trailing_reminder(self.threshold, self.action_side, self.execution_mode)
        if self.action_side in {"BUY", "SELL"} and self.quantity < 100:
            raise ValueError("买卖条件单数量至少为 100 股")
        return self


class MonitorRulePatch(MonitorRuleFields):
    status: Literal["ACTIVE", "PAUSED"] = "ACTIVE"


def _validate_trailing_reminder(threshold: float, action_side: str, execution_mode: str) -> None:
    if action_side != "ALERT" or execution_mode != "NOTIFY_ONLY":
        raise ValueError("移动回撤提醒只允许发送通知")
    if not 0 < threshold < 100:
        raise ValueError("回撤百分比必须大于 0 且小于 100")


def _serialize(row: MonitorAlert | MonitorRule) -> dict[str, Any]:
    data = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    if isinstance(row, MonitorRule) and row.rule_type != "TRAILING_TAKE_PROFIT":
        data.pop("high_watermark", None)
    for key, value in data.items():
        if isinstance(value, datetime):
            data[key] = value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
    return data


def _get_rule(db: Session, rule_id: int) -> MonitorRule:
    row = db.get(MonitorRule, rule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="监控规则不存在")
    return row


@monitor_router.get("/status")
def monitor_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {
        "is_trading_time": is_ashare_trading_time(),
        "active_rules_count": db.scalar(select(func.count()).select_from(MonitorRule).where(
            MonitorRule.status == "ACTIVE",
        )),
        "unread_alerts_count": db.scalar(select(func.count()).select_from(MonitorAlert).where(
            MonitorAlert.is_read.is_(False),
        )),
        "interval_seconds": MONITOR_INTERVAL_SECONDS,
    }


@monitor_router.get("/rules")
def list_monitor_rules(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(MonitorRule).order_by(MonitorRule.id.desc())))
    codes = sorted({to_tencent_code(row.symbol) for row in rows})
    quotes = fetch_tencent_quotes(codes) if codes else {}
    result = []
    for row in rows:
        quote = quotes.get(to_tencent_code(row.symbol), {})
        price, change_pct = quote.get("price"), quote.get("change_pct")
        price = price if price is not None and math.isfinite(price) and price > 0 else None
        change_pct = change_pct if change_pct is not None and math.isfinite(change_pct) else None
        distance = None
        if row.rule_type.startswith("PRICE_") and price is not None:
            distance = (row.threshold / price - 1) * 100
        elif row.rule_type == "TRAILING_TAKE_PROFIT":
            if price is not None and row.high_watermark:
                drawdown = max(0.0, (1 - price / row.high_watermark) * 100)
                distance = row.threshold - drawdown
        elif change_pct is not None and row.rule_type.startswith("CHANGE_PCT_"):
            distance = row.threshold - change_pct
        result.append({
            **_serialize(row),
            "current_price": price,
            "current_change_pct": change_pct,
            "distance_pct": round(distance, 2) if distance is not None and math.isfinite(distance) else None,
        })
    return result


def create_monitor_rule(db: Session, req: MonitorRuleCreate) -> dict[str, Any]:
    info = market_data.get_stock_info(req.symbol)
    row = MonitorRule(**req.model_dump(), name=info.get("name") or req.symbol)
    db.add(row)
    db.commit()
    return _serialize(row)


@monitor_router.post("/rules", status_code=201)
def post_monitor_rule(req: MonitorRuleCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    return create_monitor_rule(db, req)


@monitor_router.patch("/rules/{rule_id}")
def patch_monitor_rule(
    rule_id: int, req: MonitorRulePatch, db: Session = Depends(get_db),
) -> dict[str, Any]:
    with monitor_scan_lock:
        row = _get_rule(db, rule_id)
        changes = req.model_dump(exclude_unset=True)
        if row.action_side in {"BUY", "SELL"} and changes.get("quantity", 100) < 100:
            raise HTTPException(status_code=422, detail="买卖条件单数量至少为 100 股")
        if row.rule_type == "TRAILING_TAKE_PROFIT":
            try:
                _validate_trailing_reminder(
                    changes.get("threshold", row.threshold), row.action_side,
                    changes.get("execution_mode", row.execution_mode),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if changes.get("status") == "ACTIVE" and row.status != "ACTIVE":
                row.high_watermark = None
                row.last_triggered_at = None
        for key, value in changes.items():
            setattr(row, key, value)
        db.commit()
        return _serialize(row)


@monitor_router.delete("/rules/{rule_id}")
def delete_monitor_rule(rule_id: int, db: Session = Depends(get_db)) -> dict[str, bool]:
    with monitor_scan_lock:
        db.delete(_get_rule(db, rule_id))
        db.commit()
    return {"ok": True}


@monitor_router.post("/scan-now")
def scan_now(reminders_only: bool = False, db: Session = Depends(get_db)) -> dict[str, Any]:
    return scan_monitor_rules(db, force=True, reminders_only=reminders_only)


@monitor_router.get("/alerts")
def list_monitor_alerts(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [_serialize(row) for row in db.scalars(select(MonitorAlert).order_by(MonitorAlert.id.desc()).limit(50))]


@monitor_router.post("/alerts/read-all")
def mark_monitor_alerts_read(db: Session = Depends(get_db)) -> dict[str, bool]:
    db.execute(update(MonitorAlert).where(MonitorAlert.is_read.is_(False)).values(is_read=True))
    db.commit()
    return {"ok": True}
