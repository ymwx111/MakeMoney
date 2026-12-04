from __future__ import annotations

import math
import time
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.guardian_routes import HoldingUpsert, account_fills
from app.api.monitor_routes import _serialize as serialize_monitor_rule
from app.core.database import SessionLocal
from app.mcp.artifact_bus import artifact_bus
from app.models.entities import GuardianAccount, GuardianJournalScope, MonitorRule, TradeJournalMemory
from app.portfolio.accounts import DEFAULT_MANUAL_TRACK_NAME, list_guardian_accounts
from app.team import research
from app.team.research_plan import security_name


def _account_data(row: GuardianAccount) -> dict[str, Any]:
    return {
        key: getattr(row, key)
        for key in ("id", "name", "mode", "source", "revision", "as_of", "coverage", "cash")
    }


def get_portfolio_and_journal(
    *, account_id: int | None = None, symbol: str | None = None,
    session_id: int | None = None, db_bind=None,
) -> dict[str, Any]:
    if session_id is None:
        session_id = artifact_bus.unique_primary_session_id()
    context = artifact_bus.get_turn_context(session_id) if session_id is not None else None
    if account_id is None and context is not None:
        account_id = context.account_id

    with (Session(bind=db_bind) if db_bind is not None else SessionLocal()) as db:
        rows = list_guardian_accounts(db)
        accounts = [_account_data(row) for row in rows]
        if account_id is None:
            manual_accounts = [row for row in rows if row.mode == "MANUAL_TRACK"]
            selected = next((row for row in manual_accounts if row.name == DEFAULT_MANUAL_TRACK_NAME), None)
            if selected is None:
                selected = next(iter(manual_accounts or rows), None)
        else:
            selected = next((row for row in rows if row.id == account_id), None)
            if selected is None:
                raise ValueError(f"Unknown Guardian account: {account_id}")

        if selected is None:
            payload = research.result("portfolio", "持仓快照", "当前没有持仓账户。", missing=["持仓账户"])
            fills, memories, rules = [], [], []
        else:
            account_id = selected.id
            payload = research._portfolio(db, account_id, include_paper=True)
            fills = account_fills(db, account_id, symbol=symbol, limit=15)
            memory = TradeJournalMemory
            scope = GuardianJournalScope
            query = select(memory).outerjoin(scope, scope.memory_id == memory.id).where(
                or_(scope.account_id == account_id, scope.memory_id.is_(None)),
            )
            if symbol is not None:
                query = query.where(memory.symbol == symbol)
            memories = [
                {column.name: getattr(row, column.name) for column in memory.__table__.columns}
                for row in db.scalars(query.order_by(memory.created_at.desc(), memory.id.desc()).limit(15))
            ]
            symbols = [symbol] if symbol is not None else [row["symbol"] for row in payload["holdings"]]
            rules = [serialize_monitor_rule(row) for row in db.scalars(
                select(MonitorRule).where(MonitorRule.status == "ACTIVE", MonitorRule.symbol.in_(symbols))
                .order_by(MonitorRule.id.desc()),
            )]

    data = {
        "accounts": accounts,
        "account": payload.get("account"),
        "holdings": payload.get("holdings", []),
        "known_market_value": payload.get("known_market_value", 0),
        "recent_fills": fills,
        "journal_memories": memories,
        "active_monitor_rules": rules,
    }
    payload.update(data)
    missing = list(payload.get("missing", []))
    missing.extend(f"报价: {row['symbol']}" for row in data["holdings"] if row.get("price") is None)
    payload["missing"] = missing
    artifact = None
    if session_id is not None:
        artifact = artifact_bus.publish_research_artifact(
            session_id, payload, tool_name="get_portfolio_and_journal", db_bind=db_bind,
        )
    return {**data, "missing": missing, "artifact_id": artifact["id"] if artifact else None}


def draft_action(
    *, kind: str, symbol: str, rule_type: str | None = None, threshold: float | None = None,
    note: str | None = None, quantity: int | None = None, avg_cost: float | None = None,
    account_id: int | None = None, session_id: int | None = None, db_bind=None,
) -> dict[str, Any]:
    label = security_name(symbol)
    if session_id is None:
        session_id = artifact_bus.unique_primary_session_id()
    context = artifact_bus.get_turn_context(session_id) if session_id is not None else None
    turn_id = context.turn_id if context else None

    if kind == "reminder":
        if rule_type not in {"PRICE_ABOVE", "PRICE_BELOW", "CHANGE_PCT_ABOVE", "CHANGE_PCT_BELOW"}:
            raise ValueError("Choose a price or percentage reminder rule_type")
        if type(threshold) not in (int, float) or not math.isfinite(threshold):
            raise ValueError("threshold must be a finite number")
        if rule_type == "CHANGE_PCT_BELOW":
            threshold = -abs(threshold)
        is_price = rule_type.startswith("PRICE_")
        if is_price and threshold <= 0:
            raise ValueError("Price threshold must be greater than 0")
        if rule_type == "CHANGE_PCT_ABOVE" and not 0 <= threshold <= 100:
            raise ValueError("CHANGE_PCT_ABOVE requires a threshold between 0 and 100")
        if rule_type == "CHANGE_PCT_BELOW" and not -100 <= threshold <= 0:
            raise ValueError("CHANGE_PCT_BELOW requires a threshold between -100 and 0")
        draft = {
            "symbol": symbol, "rule_type": rule_type, "threshold": threshold,
            "action_side": "ALERT", "quantity": 0, "execution_mode": "NOTIFY_ONLY", "one_shot": True,
        }
        if note is not None:
            if not isinstance(note, str):
                raise ValueError("note must be text")
            draft["note"] = note
        direction = "低于" if rule_type.endswith("BELOW") else "高于"
        unit = " 元" if is_price else "%"
        metric = "价格" if is_price else "相对昨收涨跌幅"
        payload = research.result(
            "reminder", f"{label} · 提醒草稿", f"{metric}{direction} {threshold:g}{unit} 时发出一次提醒。",
            reminder=draft, spec={"symbol": symbol}, scope="全局标的提醒 · 本机服务运行时检查",
            draft_family=f"reminder:mcp:{turn_id or int(time.time())}", turn_id=turn_id,
        )
    elif kind == "holding":
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity must be a positive integer")
        if avg_cost is not None and (type(avg_cost) not in (int, float) or not math.isfinite(avg_cost) or avg_cost < 0):
            raise ValueError("avg_cost must be a finite non-negative number")
        HoldingUpsert.model_validate({"symbol": symbol, "name": label, "quantity": quantity, "avg_cost": avg_cost})
        if account_id is None and context is not None:
            account_id = context.account_id
        with (Session(bind=db_bind) if db_bind is not None else SessionLocal()) as db:
            row = db.get(GuardianAccount, account_id) if account_id is not None else None
            if row is None or row.mode != "MANUAL_TRACK":
                raise ValueError("Select an existing MANUAL_TRACK account for a holding draft")
            account = _account_data(row)
        draft = {
            "symbol": symbol, "name": label, "quantity": quantity, "avg_cost": avg_cost,
            "expected_revision": account["revision"],
        }
        payload = research.result(
            "holding", f"{account['name']} · 持仓草稿", f"录入 {label} {quantity} 股。请核对后确认。",
            holding=draft, account=account, spec={"symbol": symbol}, turn_id=turn_id,
            draft_family=f"holding:{account_id}:{symbol}",
        )
    else:
        raise ValueError("kind must be reminder or holding")

    artifact = None
    if session_id is not None:
        artifact = artifact_bus.publish_research_artifact(session_id, payload, tool_name="draft_action", db_bind=db_bind)
    artifact_id = artifact["id"] if artifact else None
    if session_id is not None and session_id > 0 and artifact_id is None:
        raise ValueError(f"Unknown MakeMoney team session: {session_id}")
    return {
        "status": "DRAFT_CREATED", "requires_human_confirmation": True, "kind": kind,
        "artifact_id": artifact_id, "draft": draft,
        "message": "草稿已推送到 MakeMoney 界面，等待用户人工核对确认，未执行任何直接写入或交易。" if artifact_id is not None
        else "草稿已生成。提供 MakeMoney 会话 ID 后可在界面中核对确认。",
    }
