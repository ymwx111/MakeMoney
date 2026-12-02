from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from hmac import compare_digest
from time import monotonic
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.execution.live_risk import (
    get_halt_state, is_live_trading_time, live_quote_code, quote_is_fresh, quote_observed_at, utc_now,
)
from app.models.entities import AccountHolding, ArmedConditionalOrder, GuardianAccount, MonitorAlert
from app.portfolio.statements import normalize_instrument

if TYPE_CHECKING:
    from app.execution.bridge_client import QmtBridgeClient


_SHANGHAI = ZoneInfo("Asia/Shanghai")
_SLEEP_THRESHOLD = timedelta(seconds=90)
_ABNORMAL_GAP = Decimal("0.08")
_HUMAN_SOURCES = {"HUMAN", "USER", "HUMAN_CONFIRM"}
_MODES = {"QMT_SIM", "QMT_LIVE", "MANUAL_TRACK"}
_KINDS = {"HARD_STOP_LOSS", "TRAILING_TAKE_PROFIT"}


def _number(value: object) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def _canonical(value: Decimal) -> str:
    normalized = value.normalize()
    return format(normalized, "f") if -6 <= normalized.adjusted() <= 8 else str(normalized)


def _positive(value: object, label: str, *, max_value: Decimal) -> str | None:
    if value is None:
        return None
    parsed = _number(value)
    if parsed is None or not 0 < parsed < max_value:
        raise ValueError(f"{label} 必须为有效正数")
    return _canonical(parsed)


def condition_grant_hash(rule: ArmedConditionalOrder, *, account_mode: str) -> str:
    # An alert-only or simulation grant cannot follow an account into live mode.
    payload = [
        account_mode, rule.account_id, rule.symbol, rule.rule_kind, rule.side, rule.trigger_price, rule.trailing_pct,
        rule.quantity_cap, rule.min_price_floor, utc_now(rule.expires_at).isoformat(),
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("ascii")).hexdigest()


def condition_triggered(rule: ArmedConditionalOrder, price: Decimal) -> bool:
    floor = _number(rule.min_price_floor)
    if price <= 0 or (floor is not None and price < floor):
        return False
    if rule.rule_kind == "HARD_STOP_LOSS":
        threshold = _number(rule.trigger_price)
        return threshold is not None and price <= threshold
    if rule.rule_kind == "TRAILING_TAKE_PROFIT":
        peak, percent = _number(rule.high_watermark), _number(rule.trailing_pct)
        return peak is not None and percent is not None and price <= peak * (1 - percent / 100)
    return False


def _holding(db: Session, account_id: int, symbol: str) -> AccountHolding:
    exchange, code = normalize_instrument(symbol)
    row = db.scalar(select(AccountHolding).filter_by(account_id=account_id, exchange=exchange, symbol=code))
    if row is None or not row.quantity or row.quantity <= 0:
        raise ValueError("目标账户必须持有该证券")
    return row


def _condition(db: Session, condition_id: int) -> ArmedConditionalOrder:
    rule = db.get(ArmedConditionalOrder, condition_id, populate_existing=True)
    if rule is None:
        raise LookupError("条件单不存在")
    return rule


def arm_conditional_order(
    db: Session, *, account_id: int, symbol: str, rule_kind: str, side: str, quantity_cap: int,
    expires_at: datetime, armed_by: str, trigger_price: object = None, trailing_pct: object = None,
    min_price_floor: object = None, source: str = "HUMAN", name: str = "", condition_id: int | None = None,
    now: datetime | None = None,
) -> ArmedConditionalOrder:
    from app.execution.order_service import ExecutionConflict

    if source not in _HUMAN_SOURCES or not armed_by.strip():
        raise PermissionError("条件单必须由用户授权")
    if side != "SELL" or rule_kind not in _KINDS:
        raise PermissionError("仅允许用户授权卖出止损或移动止盈")
    when, expiry = utc_now(now), utc_now(expires_at)
    if expiry <= when:
        raise ValueError("授权有效期必须晚于当前时间")
    if type(quantity_cap) is not int or quantity_cap <= 0:
        raise ValueError("数量上限必须为正整数")
    trigger = _positive(trigger_price, "触发价", max_value=Decimal("1000000"))
    floor = _positive(min_price_floor, "最低卖出价", max_value=Decimal("1000000"))
    percent = _positive(trailing_pct, "回撤百分比", max_value=Decimal(100))
    if rule_kind == "HARD_STOP_LOSS":
        if trigger is None or percent is not None:
            raise ValueError("硬止损必须指定触发价")
        if floor is not None and Decimal(floor) > Decimal(trigger):
            raise ValueError("最低卖出价须低于或等于止损触发价")
    elif percent is None:
        raise ValueError("移动止盈必须指定回撤百分比")

    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        account = db.get(GuardianAccount, account_id, populate_existing=True)
        if account is None:
            raise LookupError("账户不存在")
        if account.mode not in _MODES:
            raise PermissionError("账户模式不支持持仓保护条件单")
        if account.mode != "MANUAL_TRACK" and get_halt_state(db, account_id) is not None:
            raise ExecutionConflict("实盘执行已熔断")
        holding = _holding(db, account_id, symbol)
        if quantity_cap > holding.quantity:
            raise ValueError("授权数量上限不得超过实际持仓")
        rule = ArmedConditionalOrder() if condition_id is None else _condition(db, condition_id)
        if condition_id is not None:
            if rule.account_id != account_id or rule.symbol != holding.symbol:
                raise ExecutionConflict("重新授权必须使用原账户和证券")
            if rule.status not in {"REVOKED", "EXPIRED"} and not (
                rule.status in {"ARMED", "PAUSED"} and utc_now(rule.expires_at) <= when
            ):
                raise ExecutionConflict("当前状态无法重新授权条件单")
        rule.account_id, rule.symbol = account_id, holding.symbol
        rule.name = name.strip() or holding.name or holding.symbol
        rule.rule_kind, rule.side = rule_kind, side
        rule.trigger_price, rule.trailing_pct, rule.min_price_floor = trigger, percent, floor
        rule.quantity_cap, rule.expires_at = quantity_cap, expiry
        rule.armed_by, rule.armed_at = armed_by, when
        rule.status, rule.pause_reason = "ARMED", None
        rule.high_watermark = rule.last_evaluated_at = rule.last_price = None
        rule.updated_at = when
        rule.grant_hash = condition_grant_hash(rule, account_mode=account.mode)
        db.add(rule)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return rule


def revoke_conditional_order(db: Session, condition_id: int, *, now: datetime | None = None) -> ArmedConditionalOrder:
    from app.execution.order_service import ExecutionConflict

    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        rule = _condition(db, condition_id)
        if rule.status not in {"ARMED", "PAUSED", "REVOKED"}:
            raise ExecutionConflict("当前状态无法撤销条件单")
        if rule.status != "REVOKED":
            rule.status = "REVOKED"
            rule.updated_at = utc_now(now)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return rule


def resume_conditional_order(db: Session, condition_id: int, *, now: datetime | None = None) -> ArmedConditionalOrder:
    from app.execution.order_service import ExecutionConflict

    when = utc_now(now)
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        rule = _condition(db, condition_id)
        if rule.status != "PAUSED" or utc_now(rule.expires_at) <= when:
            raise ExecutionConflict("仅可恢复有效期内的已暂停条件单")
        account = db.get(GuardianAccount, rule.account_id, populate_existing=True)
        if account is None or account.mode not in _MODES:
            raise PermissionError("账户不可用")
        if account.mode != "MANUAL_TRACK" and get_halt_state(db, rule.account_id) is not None:
            raise ExecutionConflict("实盘执行已熔断")
        expected_grant = condition_grant_hash(rule, account_mode=account.mode)
        if not rule.grant_hash or not compare_digest(expected_grant, rule.grant_hash):
            raise PermissionError("条件单参数已变更，须重新授权")
        _holding(db, rule.account_id, rule.symbol)
        # A resumed trail establishes a fresh high-watermark from a new observation.
        rule.status, rule.pause_reason = "ARMED", None
        rule.high_watermark, rule.last_price = None, None
        rule.last_evaluated_at = rule.updated_at = when
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return rule


def _session_start(now: datetime) -> datetime:
    local = now.replace(tzinfo=UTC).astimezone(_SHANGHAI)
    start = time(9, 30) if local.time() < time(13) else time(13)
    return utc_now(datetime.combine(local.date(), start, tzinfo=_SHANGHAI))


def _has_coverage_gap(now: datetime, previous_tick: datetime, session_start: datetime) -> bool:
    missed = now - max(previous_tick, session_start)
    if previous_tick < session_start and is_live_trading_time(previous_tick):
        local = previous_tick.replace(tzinfo=UTC).astimezone(_SHANGHAI)
        end = time(11, 30) if local.time() < time(13) else time(15)
        previous_close = utc_now(datetime.combine(local.date(), end, tzinfo=_SHANGHAI))
        missed += previous_close - previous_tick
    return missed > _SLEEP_THRESHOLD


def _alert(
    db: Session, rule: ArmedConditionalOrder, now: datetime, detail: str, *,
    price: Decimal | None = None, severity: str = "WARN",
) -> MonitorAlert:
    row = MonitorAlert(
        symbol=rule.symbol, name=rule.name, alert_type="ARMED_CONDITION", severity=severity,
        trigger_price=float(price) if price is not None else 0.0, created_at=now,
        message=f"{rule.name}({rule.symbol}) 账户 #{rule.account_id} 持仓保护 #{rule.id}：{detail}",
    )
    db.add(row)
    return row


def _coverage_warning(
    db: Session, rule: ArmedConditionalOrder, now: datetime, reason: str, *, pause: bool, detail: str,
) -> MonitorAlert | None:
    # Keep the first reason through repeated stale ticks and alert once per loss of coverage.
    previous_reason = rule.pause_reason
    rule.pause_reason = reason
    rule.updated_at = now
    if pause:
        rule.status = "PAUSED"
    if pause or previous_reason != reason:
        return _alert(db, rule, now, detail)
    return None


def _split_or_gap(rule: ArmedConditionalOrder, quote: dict[str, Any], now: datetime, price: Decimal) -> str | None:
    last_price = _number(rule.last_price)
    if last_price is None:
        return None
    if rule.last_evaluated_at is not None:
        last_at = rule.last_evaluated_at.replace(tzinfo=UTC).astimezone(_SHANGHAI)
        current_at = now.replace(tzinfo=UTC).astimezone(_SHANGHAI)
        if last_at.date() != current_at.date() and last_at.time() >= time(14, 59):
            prior_close, change = _number(quote.get("pre_close")), _number(quote.get("change"))
            if prior_close is None and change is not None:
                prior_close = price - change
            if prior_close is not None and abs(prior_close - last_price) > max(Decimal("0.03"), last_price * Decimal("0.01")):
                return "CORPORATE_ACTION"
    if abs(price - last_price) > last_price * _ABNORMAL_GAP:
        return "ABNORMAL_GAP"
    return None


def evaluate_armed_conditions(
    db: Session, quotes: dict[str, dict[str, Any]], now: datetime, *,
    last_tick_at: datetime | None, bridge_client: QmtBridgeClient | None = None,
    split_symbols: set[str] | None = None,
) -> dict[str, Any]:
    from app.execution.order_service import ExecutionConflict, dispatch_armed_condition

    started = monotonic()
    when = utc_now(now)
    trading = is_live_trading_time(when)
    session_start = _session_start(when)
    tick_at = utc_now(last_tick_at) if last_tick_at is not None else None
    split = {normalize_instrument(symbol)[1] for symbol in split_symbols or ()}
    alerts, candidates = [], []
    checked = triggered = paused = 0
    coverage_gap = False
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        conditions = db.execute(select(ArmedConditionalOrder, GuardianAccount.mode).join(
            GuardianAccount, ArmedConditionalOrder.account_id == GuardianAccount.id,
        ).where(ArmedConditionalOrder.status.in_({"ARMED", "PAUSED"})).order_by(ArmedConditionalOrder.id)).all()
        for rule, mode in conditions:
            if utc_now(rule.expires_at) <= when:
                rule.status, rule.updated_at = "EXPIRED", when
                continue
            if not trading or rule.status != "ARMED":
                continue
            checked += 1
            quote = quotes.get(live_quote_code(rule.symbol), quotes.get(rule.symbol, {}))
            price = _number(quote.get("price"))
            volume = _number(quote.get("volume")) if "volume" in quote else Decimal(1)
            observed_at = quote_observed_at(quote)
            previous_tick = max(t for t in (tick_at, rule.last_evaluated_at, rule.armed_at) if t is not None)
            trail = rule.rule_kind == "TRAILING_TAKE_PROFIT"
            reason = None
            expected_grant = condition_grant_hash(rule, account_mode=mode)
            if not rule.grant_hash or not compare_digest(expected_grant, rule.grant_hash):
                reason = "GRANT_MISMATCH"
            elif (
                rule.symbol in split or quote.get("split") is True or quote.get("ex_right") is True
                or str(quote.get("name") or "").strip().upper().startswith(("XD", "XR", "DR"))
            ):
                reason = "CORPORATE_ACTION"
            elif _has_coverage_gap(when, previous_tick, session_start):
                reason = "SLEEP_GAP"
                rule.last_evaluated_at = when
                coverage_gap = True
            elif (price is None or price <= 0 or volume is None or volume <= 0
                  or quote.get("halted") or quote.get("suspended") or not quote_is_fresh(quote, when)
                  or quote.get("symbol", rule.symbol) != rule.symbol):
                reason = "STALE_QUOTE"
                rule.last_evaluated_at = when
            else:
                discontinuity = _split_or_gap(rule, quote, when, price)
                if discontinuity == "CORPORATE_ACTION" or (trail and discontinuity == "ABNORMAL_GAP"):
                    reason = discontinuity

            if reason is not None:
                pause = trail or reason in {"CORPORATE_ACTION", "GRANT_MISMATCH"}
                detail = {
                    "SLEEP_GAP": "监控中断超过 90 秒，跳过唤醒行情",
                    "STALE_QUOTE": "缺少带时间戳的有效实时行情，跳过本次评估",
                    "CORPORATE_ACTION": "检测到疑似除权或拆分，暂停条件单",
                    "ABNORMAL_GAP": "行情发生异常跳空，暂停移动止盈",
                    "GRANT_MISMATCH": "条件参数与用户授权不一致，暂停条件单",
                }[reason]
                alert = _coverage_warning(db, rule, when, reason, pause=pause, detail=detail)
                if alert is not None:
                    alerts.append(alert)
                paused += int(pause)
                continue
            if rule.last_evaluated_at is not None and observed_at <= rule.last_evaluated_at:
                continue
            if observed_at <= rule.armed_at:
                continue

            rule.last_evaluated_at, rule.last_price, rule.updated_at = observed_at, _canonical(price), when
            rule.pause_reason = None
            if trail:
                activation = _number(rule.trigger_price)
                peak = _number(rule.high_watermark)
                if (peak is None and (activation is None or price >= activation)) or (peak is not None and price > peak):
                    rule.high_watermark = _canonical(price)
            if condition_triggered(rule, price):
                if mode == "MANUAL_TRACK":
                    try:
                        _holding(db, rule.account_id, rule.symbol)
                    except ValueError:
                        rule.status, rule.pause_reason = "PAUSED", "HOLDING_CHANGED"
                        alerts.append(_alert(db, rule, when, "目标账户已无该持仓，暂停条件单", price=price))
                        paused += 1
                    else:
                        rule.status = "TRIGGERED"
                        alerts.append(_alert(db, rule, when, "已触发卖出提醒，请在券商核对", price=price, severity="INFO"))
                        triggered += 1
                else:
                    candidates.append((rule.id, quote, price))
        db.commit()
    except BaseException:
        db.rollback()
        raise

    for condition_id, quote, price in candidates:
        try:
            dispatch_at = when + timedelta(seconds=monotonic() - started)
            intent = dispatch_armed_condition(db, condition_id, quote=quote, now=dispatch_at, bridge_client=bridge_client)
        except (ExecutionConflict, PermissionError) as exc:
            # A concurrent evaluation may have won, or the grant no longer permits dispatch.
            db.rollback()
            rule = _condition(db, condition_id)
            if rule.status == "ARMED" and rule.last_evaluated_at == quote_observed_at(quote):
                alerts.append(_alert(db, rule, when, f"卖出授权校验拦截：{exc}", price=price))
                db.commit()
            else:
                db.rollback()
        else:
            rule = _condition(db, condition_id)
            if rule.status == "TRIGGERED":
                triggered += 1
            severity = "INFO" if intent.status in {"ACKNOWLEDGED", "PART_FILLED", "FILLED"} else "WARN"
            alerts.append(_alert(db, rule, when, f"卖出意图 #{intent.id} · {intent.status}", price=price, severity=severity))
            db.commit()
    return {"checked_rules": checked, "triggered_rules": triggered, "paused_rules": paused, "coverage_gap": coverage_gap, "alerts": alerts}
