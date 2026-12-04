from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import _trade_execution_lock
from app.data.market_data import fetch_tencent_quotes, to_tencent_code
from app.execution.broker import paper_broker
from app.execution.bridge_client import QmtBridgeClient
from app.execution.conditional_orders import evaluate_armed_conditions
from app.execution.live_risk import live_quote_code
from app.models.entities import ArmedConditionalOrder, MonitorAlert, MonitorRule, TradeProposal, WatchlistItem
from app.quant.risk import evaluate_trade_risk
from app.scheduler.jobs import send_webhook_notification

MONITOR_INTERVAL_SECONDS = 15
SHANGHAI = ZoneInfo("Asia/Shanghai")
monitor_scan_lock = Lock()
last_scan_at: datetime | None = None


def is_ashare_trading_time(now: datetime | None = None) -> bool:
    if now is None:
        now = datetime.now(SHANGHAI)
    elif now.tzinfo is not None:
        now = now.astimezone(SHANGHAI)
    hm = now.hour * 100 + now.minute
    return now.weekday() < 5 and (930 <= hm <= 1130 or 1300 <= hm <= 1500)


def _matches(rule: MonitorRule, price: float, change_pct: float | None) -> bool:
    if rule.rule_type == "PRICE_BELOW":
        return 0 < price <= rule.threshold
    if rule.rule_type == "PRICE_ABOVE":
        return price > 0 and price >= rule.threshold
    if rule.rule_type == "CHANGE_PCT_BELOW":
        return change_pct is not None and change_pct <= rule.threshold
    if rule.rule_type == "CHANGE_PCT_ABOVE":
        return change_pct is not None and change_pct >= rule.threshold
    if rule.rule_type == "TRAILING_TAKE_PROFIT":
        if price <= 0 or rule.action_side != "ALERT" or rule.execution_mode != "NOTIFY_ONLY":
            return False
        high = max(rule.high_watermark or 0, price)
        rule.high_watermark = high
        limit = high * (1 - rule.threshold / 100)
        return price < high and (price <= limit or math.isclose(price, limit, rel_tol=1e-12))
    return False


def _rule_alert(
    db: Session, broker_db: Session, rule: MonitorRule, name: str, price: float, change_pct: float | None,
) -> tuple[str, str, str]:
    if rule.action_side == "ALERT":
        return "RULE_PROPOSAL", "INFO", "条件已满足"
    if price <= 0:
        return "RULE_BLOCKED", "BLOCK", "缺少有效成交价格"

    paper_broker.refresh_t1_availability(broker_db)
    risk = evaluate_trade_risk(
        broker_db, rule.symbol, name, rule.action_side, price, rule.quantity, change_pct=change_pct,
    )
    blocked = "；".join(check["detail"] for check in risk["checks"] if check["status"] == "BLOCK")
    note = rule.note or rule.rule_type
    if rule.execution_mode == "PAPER_AUTO":
        if not risk["risk_passed"]:
            return "RULE_BLOCKED", "BLOCK", f"硬风控拦截：{blocked}"
        if not name or name == rule.symbol:
            return "RULE_BLOCKED", "BLOCK", "无法核验股票名称"
        try:
            paper_broker.execute_order(
                broker_db, rule.symbol, name, rule.action_side, rule.quantity, price,
                note=f"条件单自动执行: {note}",
            )
        except ValueError as exc:
            return "RULE_BLOCKED", "BLOCK", str(exc)
        return "RULE_EXECUTED", "SUCCESS", f"已模拟成交 {rule.action_side} {rule.quantity} 股"

    db.add(TradeProposal(
        symbol=rule.symbol, name=name, side=rule.action_side, source="MONITOR_RULE",
        suggested_price=price, suggested_quantity=rule.quantity, rationale=note, status="PENDING",
        risk_passed=risk["risk_passed"], risk_level=risk["risk_level"],
        risk_checks_json=json.dumps(risk["checks"], ensure_ascii=False),
    ))
    if not risk["risk_passed"]:
        return "RULE_PROPOSAL", "WARN", f"已生成待确认提案，硬风控拦截：{blocked}"
    return "RULE_PROPOSAL", "INFO", "已生成待确认提案"


def _record_alerts(
    db: Session, rules: list[MonitorRule], watchlist: list[WatchlistItem],
    quotes: dict[str, dict[str, Any]], now: datetime,
) -> tuple[list[MonitorAlert], int]:
    alerts = []
    # Broker and risk helpers commit internally. Keep those writes in the scan's transaction.
    with Session(bind=db.connection(), join_transaction_mode="rollback_only") as broker_db:
        for rule in rules:
            if rule.last_triggered_at and now - rule.last_triggered_at < timedelta(minutes=rule.cooldown_minutes):
                continue
            quote = quotes.get(to_tencent_code(rule.symbol))
            if not quote:
                continue
            price = quote.get("price") or 0.0
            price = price if math.isfinite(price) and price > 0 else 0.0
            change_pct = quote.get("change_pct")
            if change_pct is not None and not math.isfinite(change_pct):
                change_pct = None
            if not _matches(rule, price, change_pct):
                continue

            name = (quote.get("name") or rule.name).strip()
            alert_type, severity, outcome = _rule_alert(db, broker_db, rule, name, price, change_pct)
            rule.trigger_count += 1
            rule.last_triggered_at = now
            if rule.one_shot:
                rule.status = "TRIGGERED"
            change = f"，涨跌幅 {change_pct:+.2f}%" if change_pct is not None else ""
            alerts.append(MonitorAlert(
                rule_id=rule.id, symbol=rule.symbol, name=name, alert_type=alert_type, severity=severity,
                trigger_price=price, change_pct=change_pct or 0.0, created_at=now,
                message=f"{name}({rule.symbol}) 条件单 #{rule.id} 触发，现价 ¥{price:.2f}{change}，{outcome}。",
            ))

    triggered = len(alerts)
    recent_anomalies = set(db.scalars(select(MonitorAlert.symbol).where(
        MonitorAlert.alert_type == "ANOMALY",
        MonitorAlert.created_at > now - timedelta(minutes=120),
    )))
    for item in watchlist:
        quote = quotes.get(to_tencent_code(item.symbol), {})
        change_pct = quote.get("change_pct")
        if change_pct is None or not math.isfinite(change_pct) or abs(change_pct) < 4:
            continue
        if item.symbol in recent_anomalies:
            continue
        recent_anomalies.add(item.symbol)
        name = quote.get("name") or item.name
        price = quote.get("price") or 0.0
        alerts.append(MonitorAlert(
            symbol=item.symbol, name=name, alert_type="ANOMALY", severity="WARN", created_at=now,
            trigger_price=price if math.isfinite(price) else 0.0, change_pct=change_pct,
            message=f"{name}({item.symbol}) 盘中异动，涨跌幅 {change_pct:+.2f}%。",
        ))
    db.add_all(alerts)
    return alerts, triggered


def scan_monitor_rules(
    db: Session, force: bool = False, *, bridge_client: QmtBridgeClient | None = None,
    split_symbols: set[str] | None = None, reminders_only: bool = False,
) -> dict[str, Any]:
    global last_scan_at

    with monitor_scan_lock:
        if not force and not is_ashare_trading_time():
            return {"skipped": True, "reason": "非A股交易时段"}
        statement = select(MonitorRule).where(MonitorRule.status == "ACTIVE").order_by(MonitorRule.id)
        if reminders_only:
            statement = statement.where(MonitorRule.action_side == "ALERT", MonitorRule.execution_mode == "NOTIFY_ONLY")
        rules = list(db.scalars(statement))
        watchlist = list(db.scalars(select(WatchlistItem)))
        conditions = []
        if not reminders_only:
            conditions = db.execute(select(ArmedConditionalOrder.symbol, ArmedConditionalOrder.status).where(
                ArmedConditionalOrder.status.in_({"ARMED", "PAUSED"}),
            )).all()
        codes = sorted({to_tencent_code(item.symbol) for item in [*rules, *watchlist]})
        if conditions and is_ashare_trading_time():
            codes = sorted(set(codes) | {live_quote_code(symbol) for symbol, status in conditions if status == "ARMED"})
        quotes = fetch_tencent_quotes(codes) if codes else {}
        now = datetime.now(UTC).replace(tzinfo=None)

        # Serialize ledger updates with the manual trading endpoints.
        with _trade_execution_lock:
            try:
                alerts, triggered = _record_alerts(db, rules, watchlist, quotes, now)
                notifications = [
                    ("自选股异动" if alert.alert_type == "ANOMALY" else "盘中条件单", alert.message)
                    for alert in alerts
                ]
                db.commit()
            except Exception:
                db.rollback()
                raise
        result = {
            "skipped": False,
            "checked_rules": len(rules),
            "triggered_rules": triggered,
            "anomalies": len(alerts) - triggered,
            "quotes_fetched": len(quotes),
        }
        if conditions:
            condition_scan = evaluate_armed_conditions(
                db, quotes, now, last_tick_at=last_scan_at, bridge_client=bridge_client, split_symbols=split_symbols,
            )
            notifications.extend(("持仓保护条件单", alert.message) for alert in condition_scan.pop("alerts"))
            result["conditions"] = condition_scan
        if not reminders_only and is_ashare_trading_time(now.replace(tzinfo=UTC)):
            last_scan_at = now

    for title, message in notifications:
        send_webhook_notification(db, title, message)
    return result
