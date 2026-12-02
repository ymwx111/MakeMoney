"""Hard risk checks for broker-bound orders using the reconciled account ledger."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_UP
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.data.market_data import get_limit_pct, normalize_symbol
from app.models.entities import (
    AccountHolding, BrokerEventLog, BrokerOrder, BrokerTrade, ExecutionHaltState, GuardianAccount, OrderIntent,
)
from app.portfolio.statements import normalize_instrument


SHANGHAI = ZoneInfo("Asia/Shanghai")
LIVE_MODES = {"QMT_SIM", "QMT_LIVE"}
ACTIVE_ORDER_STATUSES = {"RESERVED", "DISPATCHING", "ACKNOWLEDGED", "PART_FILLED", "CANCEL_PENDING", "UNKNOWN"}
UNRESOLVED_ORDER_STATUSES = {"RESERVED", "DISPATCHING", "UNKNOWN"}
CENT = Decimal("0.01")
ZERO = Decimal("0")


@dataclass(frozen=True)
class LiveRiskLimits:
    max_order_notional: Decimal = Decimal("100000")
    max_daily_notional: Decimal = Decimal("200000")
    max_daily_orders: int = 10
    max_single_position_pct: Decimal = Decimal("0.20")
    max_total_position_pct: Decimal = Decimal("0.80")
    max_daily_drawdown_pct: Decimal = Decimal("0.05")
    fee_slippage_pct: Decimal = Decimal("0.003")
    min_fee_buffer: Decimal = Decimal("5")


LIVE_RISK_LIMITS = LiveRiskLimits()


def live_quote_code(symbol: str) -> str:
    exchange, code = normalize_instrument(symbol)
    return f"{exchange.lower()}{code}"


def utc_now(now: datetime | None = None) -> datetime:
    now = now if now is not None else datetime.now(UTC)
    return now.astimezone(UTC).replace(tzinfo=None) if now.tzinfo is not None else now


def _shanghai_time(now: datetime) -> datetime:
    return utc_now(now).replace(tzinfo=UTC).astimezone(SHANGHAI)


def is_live_trading_time(now: datetime) -> bool:
    local = _shanghai_time(now)
    return local.weekday() < 5 and (
        time(9, 30) <= local.time() < time(11, 30) or time(13) <= local.time() < time(15)
    )


def _timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return utc_now(value)
    if isinstance(value, str):
        try:
            return utc_now(datetime.fromisoformat(value))
        except (ValueError, OverflowError):
            return None
    return None


def quote_observed_at(quote: dict[str, Any] | None) -> datetime | None:
    return _timestamp(quote.get("as_of", quote.get("timestamp"))) if quote else None


def _fresh(observed_at: datetime | None, now: datetime, age_seconds: int) -> bool:
    return observed_at is not None and (
        -timedelta(seconds=5) <= utc_now(now) - observed_at <= timedelta(seconds=age_seconds)
        and _shanghai_time(observed_at).date() == _shanghai_time(now).date()
    )


def quote_is_fresh(quote: dict[str, Any] | None, now: datetime) -> bool:
    return _fresh(quote_observed_at(quote), now, 30)


def get_halt_state(db: Session, account_id: int | None = None) -> ExecutionHaltState | None:
    return db.scalar(select(ExecutionHaltState).where(
        ExecutionHaltState.is_halted.is_(True),
        or_(ExecutionHaltState.account_id.is_(None), ExecutionHaltState.account_id == account_id),
    ).order_by(ExecutionHaltState.account_id.is_not(None)).limit(1))


def buy_cash_requirement(notional: Decimal, limits: LiveRiskLimits | None = None) -> Decimal:
    limits = limits or LIVE_RISK_LIMITS
    return (notional + limits.min_fee_buffer + notional * limits.fee_slippage_pct).quantize(CENT, rounding=ROUND_UP)


def _decimal(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _quote_prices(quote: dict[str, Any]) -> tuple[Decimal | None, Decimal | None]:
    mark = _decimal(quote.get("price"))
    previous = _decimal(quote.get("previous_close", quote.get("pre_close", quote.get("prev_close"))))
    if previous is None and mark is not None:
        change = _decimal(quote.get("change"))
        if change is not None:
            previous = mark - change
    return mark, previous


def _snapshot_reservations(db: Session, account: GuardianAccount) -> dict[tuple[str, str, str], int]:
    snapshot = db.scalar(select(BrokerEventLog.payload).where(
        BrokerEventLog.account_id == account.id, BrokerEventLog.name == "EXECUTION_SNAPSHOT",
        BrokerEventLog.ts == account.as_of,
    ).order_by(BrokerEventLog.id.desc()).limit(1))
    if snapshot is None:
        return {}
    return {(day, exchange, order_id): quantity for day, exchange, order_id, quantity in snapshot["orders"]}


def _buy_portfolio_checks(
    *, account_cash: Decimal | None, holdings: list[AccountHolding], trades: list[BrokerTrade],
    daily_orders: list[BrokerOrder], pending_buys: list[tuple[str, int, Decimal]],
    symbol: str, quantity: int, price: Decimal, quotes: dict[str, dict[str, Any]], now: datetime,
    limits: LiveRiskLimits, check,
) -> None:
    """Reconstruct opening value from prior closes and today's broker fills."""
    current = {holding.symbol: holding.quantity or 0 for holding in holdings}
    opening = current.copy()
    opening_cash = account_cash if account_cash is not None else ZERO
    filled_by_order = defaultdict(int)
    for trade in trades:
        signed_qty = trade.quantity if trade.side == "BUY" else -trade.quantity
        opening[trade.symbol] = opening.get(trade.symbol, 0) - signed_qty
        trade_price = Decimal(trade.price)
        opening_cash += trade_price * signed_qty
        value = trade_price * trade.quantity
        opening_cash += buy_cash_requirement(value, limits) - value
        filled_by_order[trade.exchange, trade.broker_order_id] += trade.quantity

    consistent = account_cash is not None and all(holding.quantity is not None for holding in holdings)
    consistent = consistent and all(value >= 0 for value in opening.values()) and all(
        order.filled_quantity <= filled_by_order[order.exchange, order.broker_order_id] for order in daily_orders
    )
    symbols = {symbol}
    symbols.update(code for code, qty in opening.items() if qty)
    symbols.update(code for code, qty in current.items() if qty)
    symbols.update(code for code, _, _ in pending_buys)
    marks, previous_closes = {}, {}
    for code in symbols:
        evidence = quotes.get(code) or quotes.get(live_quote_code(code))
        if not quote_is_fresh(evidence, now):
            consistent = False
            continue
        mark, previous = _quote_prices(evidence)
        if mark is None or mark <= 0 or (opening.get(code, 0) and (previous is None or previous <= 0)):
            consistent = False
            continue
        marks[code], previous_closes[code] = mark, previous

    check("portfolio_evidence", consistent, "Current marks and opening portfolio evidence are complete" if consistent
          else "Current marks or the opening portfolio and fill evidence are incomplete")
    if not consistent:
        return

    current_value = sum(marks[code] * qty for code, qty in current.items() if qty)
    opening_value = sum(previous_closes[code] * qty for code, qty in opening.items() if qty)
    equity = account_cash + current_value
    opening_equity = opening_cash + opening_value
    pending_value = defaultdict(lambda: ZERO)
    for code, qty, limit_price in pending_buys:
        pending_value[code] += max(marks[code], limit_price) * qty
    proposed_value = max(marks[symbol], price) * quantity
    projected_single = marks[symbol] * current.get(symbol, 0) + pending_value[symbol] + proposed_value
    projected_total = current_value + sum(pending_value.values()) + proposed_value
    check("single_position", equity > 0 and projected_single <= equity * limits.max_single_position_pct,
          f"Projected position {projected_single} CNY against equity {equity} CNY")
    check("total_position", equity > 0 and projected_total <= equity * limits.max_total_position_pct,
          f"Projected portfolio {projected_total} CNY against equity {equity} CNY")
    check("daily_drawdown", opening_equity > 0 and equity > opening_equity * (1 - limits.max_daily_drawdown_pct),
          f"Current equity {equity} CNY against opening equity {opening_equity} CNY")


def evaluate_live_risk(
    db: Session, intent: OrderIntent, *, quote: dict[str, Any] | None, now: datetime | None = None,
    limits: LiveRiskLimits | None = None, quotes: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate an intent without changing account, holding, or order state."""
    now = utc_now(now)
    limits = limits or LIVE_RISK_LIMITS
    checks: list[dict[str, str]] = []

    def check(rule: str, passed: bool, detail: str) -> None:
        checks.append({"rule": rule, "status": "PASS" if passed else "BLOCK", "detail": detail})

    def result() -> dict[str, Any]:
        passed = all(row["status"] == "PASS" for row in checks)
        return {"risk_passed": passed, "risk_level": "PASS" if passed else "BLOCK", "checks": checks}

    account = db.get(GuardianAccount, intent.account_id)
    check("broker_account", account is not None and account.mode in LIVE_MODES, "QMT account required")
    halt = get_halt_state(db, intent.account_id)
    check("execution_halt", halt is None, halt.reason if halt is not None else "Execution is enabled")
    if account is None or account.mode not in LIVE_MODES:
        return result()
    check("broker_snapshot", account.source == "BROKER_SYNC" and account.coverage == "FULL"
          and _fresh(_timestamp(account.as_of), now, 90), "A complete, current broker snapshot is required")
    check("trading_hours", is_live_trading_time(now), "Continuous A-share trading session required")

    symbol, side, quantity = intent.symbol, intent.side, intent.quantity
    price = _decimal(intent.price)
    valid_terms = (side in {"BUY", "SELL"} and type(quantity) is int and quantity > 0
                   and price is not None and 0 < price <= limits.max_order_notional and price == price.quantize(CENT))
    check("order_terms", valid_terms, "Order requires positive shares and a positive cent-denominated LIMIT price")
    if not valid_terms:
        return result()

    quote = quote or {}
    market_name = str(quote.get("name") or "").strip()
    mark, previous = _quote_prices(quote)
    volume = _decimal(quote.get("volume"))
    tradable = (quote_is_fresh(quote, now) and not quote.get("halted") and not quote.get("suspended")
                and ("volume" not in quote or (volume is not None and volume > 0))
                and (not quote.get("symbol") or normalize_symbol(str(quote["symbol"])) == symbol)
                and mark is not None and mark > 0 and bool(market_name))
    check("market_quote", tradable, "Fresh, tradable instrument quote required")
    if previous is not None and previous > 0:
        label = market_name.upper().removeprefix("XD").removeprefix("XR").removeprefix("DR")
        is_st = label.startswith(("ST", "*ST", "SST", "S*ST"))
        width = Decimal(str(get_limit_pct(symbol, "ST" if is_st else "")))
        lower = (previous * (1 - width)).quantize(CENT, rounding=ROUND_HALF_UP)
        upper = (previous * (1 + width)).quantize(CENT, rounding=ROUND_HALF_UP)
        check("price_limit", lower <= price <= upper, f"Allowed limit price {lower}–{upper} CNY")
    else:
        check("price_limit", False, "Previous close is unavailable")

    local = _shanghai_time(now)
    day = local.date().isoformat()
    day_start = utc_now(datetime.combine(local.date(), time.min, tzinfo=SHANGHAI))
    orders = list(db.scalars(select(BrokerOrder).where(
        BrokerOrder.account_id == account.id,
        or_(BrokerOrder.broker_trading_day == day, BrokerOrder.status.in_(ACTIVE_ORDER_STATUSES)),
    )))
    orders = [order for order in orders if order.short_remark_token is None or order.short_remark_token != intent.client_order_token]
    tracked_tokens = {order.short_remark_token for order in orders if order.short_remark_token}
    intents = list(db.scalars(select(OrderIntent).where(
        OrderIntent.account_id == account.id, OrderIntent.id != intent.id,
        or_(OrderIntent.created_at >= day_start, OrderIntent.status.in_(ACTIVE_ORDER_STATUSES)),
        OrderIntent.status.not_in({"DRAFT", "AUTHORIZED", "BLOCKED", "REJECTED"}),
    )))
    intents = [order for order in intents if order.client_order_token not in tracked_tokens]
    active_orders = [order for order in orders if order.status in ACTIVE_ORDER_STATUSES]
    active_intents = [order for order in intents if order.status in ACTIVE_ORDER_STATUSES]
    snapshot_reservations = _snapshot_reservations(db, account)

    def frozen_at_snapshot(order: BrokerOrder) -> int:
        broker_key = (order.broker_trading_day, order.exchange, order.broker_order_id)
        return min(order.remaining_quantity, snapshot_reservations.get(broker_key, 0))

    unresolved = any(order.symbol == symbol and order.status in UNRESOLVED_ORDER_STATUSES
                     for order in [*active_orders, *active_intents])
    check("unresolved_order", not unresolved, "Same-symbol reconciliation is pending" if unresolved else "No unresolved conflicting order")

    holdings = list(db.scalars(select(AccountHolding).filter_by(account_id=account.id)))
    notional = price * quantity
    check("per_order_notional", notional <= limits.max_order_notional,
          f"Order notional {notional} CNY, limit {limits.max_order_notional} CNY")
    daily_orders = [order for order in orders if order.broker_trading_day == day and order.status not in {"BLOCKED", "REJECTED"}]
    daily_intents = [order for order in intents if order.created_at >= day_start]
    trades = list(db.scalars(select(BrokerTrade).filter_by(account_id=account.id, broker_trading_day=day)))
    known_order_keys = {(order.exchange, order.broker_order_id) for order in daily_orders}
    unmatched_fills = [trade for trade in trades if (trade.exchange, trade.broker_order_id) not in known_order_keys]
    daily_count = len(daily_orders) + len(daily_intents) + len({(trade.exchange, trade.broker_order_id) for trade in unmatched_fills})
    daily_notional = sum(Decimal(order.price) * order.quantity for order in [*daily_orders, *daily_intents])
    daily_notional += sum(Decimal(trade.price) * trade.quantity for trade in unmatched_fills)
    check("daily_order_count", daily_count + 1 <= limits.max_daily_orders,
          f"Projected daily order count {daily_count + 1}, limit {limits.max_daily_orders}")
    check("daily_notional", daily_notional + notional <= limits.max_daily_notional,
          f"Projected daily notional {daily_notional + notional} CNY, limit {limits.max_daily_notional} CNY")

    if side == "SELL":
        holding = next((row for row in holdings if row.symbol == symbol), None)
        pending_sales = [order for order in active_orders if order.side == "SELL" and order.symbol == symbol]
        frozen = sum(frozen_at_snapshot(order) for order in pending_sales)
        pending_qty = sum(order.remaining_quantity for order in pending_sales)
        pending_qty += sum(order.reserved_qty for order in active_intents if order.side == "SELL" and order.symbol == symbol)
        sellable = 0
        if holding is not None and holding.quantity is not None:
            sellable = max(0, min((holding.sellable or 0) - (pending_qty - frozen), holding.quantity - pending_qty))
        full_close = holding is not None and quantity == holding.quantity and pending_qty == 0
        check("sellable_quantity", quantity <= sellable, f"{sellable} sellable shares after reservations")
        check("lot_size", quantity % 100 == 0 or full_close, "SELL requires a 100-share lot or full odd-lot close")
        return result()

    pending_buys = []
    reserved_cash = ZERO
    frozen_cash = ZERO
    for order in active_orders:
        if order.side != "BUY" or not order.remaining_quantity:
            continue
        order_price = Decimal(order.price)
        pending_buys.append((order.symbol, order.remaining_quantity, order_price))
        snapshotted_cash = order_price * frozen_at_snapshot(order)
        frozen_cash += snapshotted_cash
        reserved_cash += buy_cash_requirement(order_price * order.remaining_quantity, limits) - snapshotted_cash
    for order in active_intents:
        if order.side == "BUY":
            order_price = Decimal(order.price)
            pending_buys.append((order.symbol, order.quantity, order_price))
            reserved_cash += max(Decimal(order.reserved_cash), buy_cash_requirement(order_price * order.quantity, limits))
    cash = _decimal(account.cash)
    required = buy_cash_requirement(notional, limits)
    check("lot_size", quantity % 100 == 0, "BUY requires 100-share lots")
    check("available_cash", cash is not None and cash - reserved_cash >= required,
          f"Required cash including buffer {required} CNY, existing reservations {reserved_cash} CNY")
    _buy_portfolio_checks(account_cash=cash + frozen_cash if cash is not None else None,
                          holdings=holdings, trades=trades, daily_orders=daily_orders,
                          pending_buys=pending_buys, symbol=symbol, quantity=quantity, price=price,
                          quotes={**(quotes or {}), symbol: quote}, now=now, limits=limits, check=check)
    return result()
