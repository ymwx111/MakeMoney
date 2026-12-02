"""Durable authorization, reservation and broker handoff for live limit orders."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
import json
import logging
from secrets import token_hex, token_urlsafe
from threading import Lock
from time import monotonic
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.data.market_data import fetch_tencent_quotes
from app.execution import broker
from app.execution.bridge_client import BridgeCommandError, BridgeUnavailable, QmtBridgeClient
from app.execution.live_risk import (
    ACTIVE_ORDER_STATUSES, buy_cash_requirement, evaluate_live_risk, get_halt_state, live_quote_code,
    quote_is_fresh, quote_observed_at, utc_now,
)
from app.execution.reconcile import BrokerReconciler
from app.models.entities import (
    AccountHolding, ArmedConditionalOrder, BrokerEventLog, BrokerOrder, BrokerTrade,
    ExecutionHaltState, GuardianAccount, OrderIntent,
)
from qmt_bridge.protocol import BrokerQueryError, ProtocolError


logger = logging.getLogger(__name__)
LIVE_MODES = {"QMT_SIM", "QMT_LIVE"}
CONFIRMATION_TTL = timedelta(minutes=5)
SHANGHAI = ZoneInfo("Asia/Shanghai")
_reconcile_locks = WeakKeyDictionary()
_reconcile_registry_lock = Lock()


class ExecutionConflict(ValueError):
    """Account state, authorization, or execution evidence changed."""


@contextmanager
def _write(db: Session):
    # Reserve the SQLite writer before reading a grant, a quota or an intent state.
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _trading_day(at: datetime) -> str:
    return at.replace(tzinfo=UTC).astimezone(SHANGHAI).date().isoformat()


def _account(db: Session, account_id: int) -> GuardianAccount:
    account = db.get(GuardianAccount, account_id, populate_existing=True)
    if account is None:
        raise LookupError("Guardian account not found")
    return account


def _intent(db: Session, intent_id: int) -> OrderIntent:
    intent = db.get(OrderIntent, intent_id, populate_existing=True)
    if intent is None:
        raise LookupError("Order intent not found")
    return intent


def _matches_bridge(account: GuardianAccount, client) -> bool:
    mode = {"QMT_SIM": "simulator", "QMT_LIVE": "xt"}.get(account.mode)
    return (
        mode is not None and client is not None and bool(account.broker_account_ref)
        and client.mode == mode and client.account_ref == account.broker_account_ref
    )


def get_bridge(account: GuardianAccount):
    with broker._active_bridges_lock:
        matches = [client for client in broker._active_bridges if _matches_bridge(account, client)]
    return matches[0] if len(matches) == 1 else None


def _bound_bridge(account: GuardianAccount, client):
    client = client if client is not None else get_bridge(account)
    if not _matches_bridge(account, client):
        raise ExecutionConflict("No matching active bridge for this account")
    return client


def _fence_bridge_sessions(account: GuardianAccount | None) -> None:
    with broker._active_bridges_lock:
        clients = [client for client in broker._active_bridges if account is None or _matches_bridge(account, client)]
    for client in clients:
        # Retire the inherited pipe generation. The existing supervisor reconnects
        # and reconciliation resolves any command already handed to the broker.
        with client._condition:
            child = client._child
            if child is not None:
                client._fail(child, "Execution halt retired the bridge session")


class _ExecutionReconciler(BrokerReconciler):
    def _merge_snapshot(self, db: Session, account: GuardianAccount, snapshot: dict, day: str) -> None:
        super()._merge_snapshot(db, account, snapshot, day)
        # Available broker cash and shares already exclude freezes in this snapshot.
        # A callback without an account snapshot must not advance this watermark.
        evidence = db.scalar(select(BrokerEventLog).filter_by(account_id=account.id, name="EXECUTION_SNAPSHOT"))
        if evidence is None:
            evidence = BrokerEventLog(
                account_id=account.id, name="EXECUTION_SNAPSHOT", session_epoch="execution-snapshot",
            )
            db.add(evidence)
        evidence.broker_trading_day, evidence.ts = day, account.as_of
        evidence.payload = {"orders": [
            [row["broker_trading_day"], row["exchange"], row["broker_order_id"], row["remaining_quantity"]]
            for row in snapshot["orders"]
            if row["status"] in ACTIVE_ORDER_STATUSES and row["remaining_quantity"] > 0
        ]}


def sync_live_account(db: Session, account_id: int, bridge, *, expected_day: str | None = None) -> bool:
    """Refresh phone-side orders and account balances before touching execution quotas."""
    if not isinstance(bridge, QmtBridgeClient):
        return True
    with _reconcile_registry_lock:
        lock = _reconcile_locks.setdefault(bridge, Lock())
    with lock:
        factory = sessionmaker(bind=db.get_bind(), autoflush=False)
        if not _ExecutionReconciler(bridge, factory, account_id).sync():
            return False
        if expected_day is None:
            return True
        with factory() as snapshot_db:
            day = snapshot_db.scalar(select(BrokerEventLog.broker_trading_day).where(
                BrokerEventLog.account_id == account_id, BrokerEventLog.name == "DAY_OBSERVED",
            ).order_by(BrokerEventLog.broker_trading_day.desc()).limit(1))
        return day == expected_day


def _symbol(value: str) -> str:
    symbol = value.strip()
    if len(symbol) != 6 or not symbol.isascii() or not symbol.isdecimal():
        raise ValueError("Use a six-digit A-share symbol")
    if not symbol.startswith(("0", "3", "4", "6", "8", "92")):
        raise ValueError("Unsupported A-share symbol")
    return symbol


def _price(value) -> str:
    try:
        price = Decimal(str(value))
        if price.is_finite() and price > 0 and price == price.quantize(Decimal("0.01")):
            return format(price.quantize(Decimal("0.01")), "f")
    except InvalidOperation:
        pass
    raise ValueError("Limit price must be positive and in CNY cents")


def _terms(intent: OrderIntent) -> tuple:
    return (
        intent.id, intent.account_id, intent.symbol, intent.side,
        intent.price, intent.quantity, intent.account_revision,
    )


def _fingerprint(intent: OrderIntent, token: str) -> str:
    return sha256(json.dumps((*_terms(intent), token), separators=(",", ":")).encode("ascii")).hexdigest()


def _risk_quotes(db: Session, intent: OrderIntent, at: datetime, quote, quotes):
    if quote is not None:
        return quote, quotes
    if quotes is not None:
        return quotes.get(intent.symbol) or quotes.get(live_quote_code(intent.symbol)), quotes
    symbols = {intent.symbol}
    if intent.side == "BUY":
        symbols.update(db.scalars(select(AccountHolding.symbol).where(
            AccountHolding.account_id == intent.account_id, AccountHolding.quantity > 0,
        )))
        symbols.update(db.scalars(select(BrokerTrade.symbol).where(
            BrokerTrade.account_id == intent.account_id, BrokerTrade.broker_trading_day == _trading_day(at),
        )))
        symbols.update(db.scalars(select(BrokerOrder.symbol).where(
            BrokerOrder.account_id == intent.account_id, BrokerOrder.side == "BUY",
            BrokerOrder.remaining_quantity > 0, BrokerOrder.status.in_(ACTIVE_ORDER_STATUSES),
        )))
        symbols.update(db.scalars(select(OrderIntent.symbol).where(
            OrderIntent.account_id == intent.account_id, OrderIntent.side == "BUY",
            OrderIntent.status.in_({"RESERVED", "DISPATCHING", "UNKNOWN"}),
        )))
    quotes = fetch_tencent_quotes(sorted({live_quote_code(symbol) for symbol in symbols}))
    return quotes.get(live_quote_code(intent.symbol)), quotes


def create_order_intent(
    db: Session, *, account_id: int, symbol: str, name: str, side: str, price, quantity: int,
    order_type: str = "LIMIT", source: str = "HUMAN_CONFIRM", account_revision: int | None = None,
    quote=None, quotes=None, limits=None, now: datetime | None = None,
) -> tuple[OrderIntent, str | None, dict]:
    if source == "ARMED_CONDITION":
        raise PermissionError("Condition intents require a matching user-armed rule")
    if order_type != "LIMIT" or side not in {"BUY", "SELL"} or type(quantity) is not int or not 0 < quantity < 2**31:
        raise ValueError("A live intent requires a BUY or SELL limit order with positive whole shares")
    account = _account(db, account_id)
    if account.mode not in LIVE_MODES:
        raise PermissionError("Live intents require a QMT account")
    if account_revision is not None and account_revision != account.revision:
        raise ExecutionConflict("Account revision changed")
    at = utc_now(now)
    intent = OrderIntent(
        account_id=account_id, symbol=_symbol(symbol), name=name, side=side, price=_price(price),
        quantity=quantity, source=source, order_type=order_type, account_revision=account.revision,
        status="DRAFT", client_order_token=token_hex(10), created_at=at, updated_at=at,
        expires_at=at + CONFIRMATION_TTL,
    )
    quote, quotes = _risk_quotes(db, intent, at, quote, quotes)
    token = token_urlsafe(32) if source == "HUMAN_CONFIRM" else None
    with _write(db):
        if _account(db, account_id).revision != intent.account_revision:
            raise ExecutionConflict("Account revision changed")
        db.add(intent)
        db.flush()
        if get_halt_state(db, account_id) is not None:
            token = None
        if token is not None:
            intent.confirmation_token_hash = _fingerprint(intent, token)
        risk = evaluate_live_risk(db, intent, quote=quote, quotes=quotes, limits=limits, now=utc_now(now))
        intent.risk_checks_json = risk["checks"]
    return intent, token, risk


def _validate_confirmation(db: Session, intent: OrderIntent, token: str, at: datetime, params: dict) -> GuardianAccount:
    if intent.source != "HUMAN_CONFIRM":
        raise PermissionError("This source cannot authorize or dispatch orders")
    if (
        intent.status != "DRAFT" or not intent.confirmation_token_hash or not isinstance(token, str)
        or not token.isascii() or not hmac.compare_digest(intent.confirmation_token_hash, _fingerprint(intent, token))
    ):
        raise PermissionError("Invalid or consumed confirmation token")
    if intent.order_type != "LIMIT" or intent.expires_at is None or at >= intent.expires_at:
        raise ExecutionConflict("Confirmation expired or order type changed")
    for key, value in params.items():
        if key not in {"account_id", "symbol", "side", "price", "quantity", "account_revision"}:
            raise ValueError(f"Unsupported confirmation field: {key}")
        if value is None:
            continue
        try:
            actual = _price(value) if key == "price" else value
        except ValueError as exc:
            raise ExecutionConflict("Confirmed price differs from the intent") from exc
        if actual != getattr(intent, key):
            raise ExecutionConflict(f"Confirmed {key} differs from the intent")
    account = _account(db, intent.account_id)
    if account.revision != intent.account_revision:
        raise ExecutionConflict("Account revision changed")
    if get_halt_state(db, intent.account_id) is not None:
        raise ExecutionConflict("Execution halted")
    return account


def _reserve(db: Session, intent: OrderIntent, at: datetime, *, quote, quotes=None, limits=None) -> bool:
    intent.status = "AUTHORIZED"
    risk = evaluate_live_risk(db, intent, quote=quote, quotes=quotes, limits=limits, now=at)
    intent.risk_checks_json = risk["checks"]
    intent.updated_at = at
    if not risk["risk_passed"]:
        intent.status = "BLOCKED"
        intent.error_message = "; ".join(check["detail"] for check in risk["checks"] if check["status"] == "BLOCK")
        return False
    intent.status = "RESERVED"
    if intent.side == "BUY":
        intent.reserved_cash = str(buy_cash_requirement(Decimal(intent.price) * intent.quantity, limits))
    else:
        intent.reserved_qty = intent.quantity
    return True


def confirm_order_intent(
    db: Session, intent_id: int, confirmation_token: str, *, quote=None, quotes=None,
    bridge_client=None, limits=None, now: datetime | None = None, **expected_params,
) -> OrderIntent:
    intent = _intent(db, intent_id)
    account = _validate_confirmation(db, intent, confirmation_token, utc_now(now), expected_params)
    bridge = _bound_bridge(account, bridge_client)
    account_id = account.id
    db.rollback()
    if not sync_live_account(db, account_id, bridge, expected_day=_trading_day(utc_now(now))):
        raise ExecutionConflict("Broker snapshot unavailable")
    at = utc_now(now)
    quote, quotes = _risk_quotes(db, _intent(db, intent_id), at, quote, quotes)
    with _write(db):
        intent = _intent(db, intent_id)
        account = _validate_confirmation(db, intent, confirmation_token, utc_now(now), expected_params)
        _bound_bridge(account, bridge)
        authorized_terms = _terms(intent)
        intent.confirmation_token_hash = None
        reserved = _reserve(db, intent, utc_now(now), quote=quote, quotes=quotes, limits=limits)
    if reserved:
        return _dispatch_reserved(
            db, intent_id, bridge, now=now, quote=quote, quotes=quotes, limits=limits,
            authorized_terms=authorized_terms,
        )
    return intent


def _verify_condition(rule: ArmedConditionalOrder, quote, at: datetime, status: str, account_mode: str) -> None:
    from app.execution.conditional_orders import condition_grant_hash, condition_triggered

    if (
        rule.status != status or rule.side != "SELL" or rule.expires_at <= at or not rule.grant_hash
        or not hmac.compare_digest(rule.grant_hash, condition_grant_hash(rule, account_mode=account_mode))
    ):
        raise PermissionError("The condition has no valid SELL grant")
    if (
        not quote_is_fresh(quote, at) or rule.last_evaluated_at != quote_observed_at(quote)
        or rule.last_price is None or Decimal(str(quote["price"])) != Decimal(rule.last_price)
        or not condition_triggered(rule, Decimal(rule.last_price))
    ):
        raise ExecutionConflict("The condition has no matching fresh trigger")


def dispatch_armed_condition(
    db: Session, condition_id: int, *, quote, now: datetime | None = None, bridge_client=None,
) -> OrderIntent:
    started = monotonic()
    rule = db.get(ArmedConditionalOrder, condition_id, populate_existing=True)
    if rule is None:
        raise LookupError("Armed condition not found")
    at = utc_now(now)
    account_id = rule.account_id
    account = _account(db, account_id)
    _verify_condition(rule, quote, at, "ARMED", account.mode)
    if get_halt_state(db, account_id) is not None:
        raise ExecutionConflict("Execution halted")
    bridge = _bound_bridge(account, bridge_client)
    db.rollback()
    if not sync_live_account(db, account_id, bridge, expected_day=_trading_day(at)):
        raise ExecutionConflict("Broker snapshot unavailable")
    with _write(db):
        at = utc_now() if now is None else utc_now(now) + timedelta(seconds=monotonic() - started)
        rule = db.get(ArmedConditionalOrder, condition_id, populate_existing=True)
        if rule is None or rule.account_id != account_id:
            raise LookupError("Armed condition not found")
        account = _account(db, account_id)
        _verify_condition(rule, quote, at, "ARMED", account.mode)
        _bound_bridge(account, bridge)
        intent = OrderIntent(
            account_id=account.id, symbol=rule.symbol, name=rule.name, side="SELL", price=_price(rule.last_price),
            quantity=rule.quantity_cap, order_type="LIMIT", source="ARMED_CONDITION",
            condition_id=rule.id, grant_hash=rule.grant_hash, account_revision=account.revision,
            client_order_token=token_hex(10), created_at=at, updated_at=at, expires_at=rule.expires_at,
        )
        reserved = _reserve(db, intent, at, quote=quote)
        db.add(intent)
        if reserved:
            rule.status = "TRIGGERED"
            rule.updated_at = at
        db.flush()
        intent_id = intent.id
    if reserved:
        return _dispatch_reserved(db, intent_id, bridge, now=at if now is not None else None, quote=quote, quotes=None)
    return intent


def _broker_order(db: Session, intent: OrderIntent) -> BrokerOrder | None:
    return db.scalar(select(BrokerOrder).filter_by(
        account_id=intent.account_id, short_remark_token=intent.client_order_token,
    ))


def _release(intent: OrderIntent, status: str, reason: str, at: datetime) -> None:
    intent.status = status
    intent.error_message = reason
    intent.updated_at = at
    intent.reserved_cash = "0"
    intent.reserved_qty = 0
    intent.confirmation_token_hash = None


def _dispatch_reserved(
    db: Session, intent_id: int, bridge, *, now, quote, quotes, limits=None, authorized_terms=None,
) -> OrderIntent:
    epoch = bridge.session_epoch if isinstance(bridge, QmtBridgeClient) else None
    with _write(db):
        at = utc_now(now)
        intent = _intent(db, intent_id)
        if intent.status != "RESERVED":
            raise ExecutionConflict("Intent is no longer reserved")
        account = _account(db, intent.account_id)
        try:
            _bound_bridge(account, bridge)
            if intent.source == "ARMED_CONDITION":
                rule = db.get(ArmedConditionalOrder, intent.condition_id)
                if rule is None or (
                    rule.account_id != intent.account_id or rule.symbol != intent.symbol
                    or intent.side != "SELL" or intent.quantity > rule.quantity_cap
                    or rule.grant_hash != intent.grant_hash or _price(rule.last_price) != intent.price
                ):
                    raise PermissionError("Condition grant terms changed")
                _verify_condition(rule, quote, at, "TRIGGERED", account.mode)
            elif (
                intent.source != "HUMAN_CONFIRM" or intent.confirmation_token_hash is not None
                or authorized_terms != _terms(intent)
            ):
                raise PermissionError("A consumed human confirmation is required")
            if account.revision != intent.account_revision or not intent.expires_at or at >= intent.expires_at:
                raise ExecutionConflict("Reserved authorization is stale")
            if get_halt_state(db, account.id) is not None:
                raise ExecutionConflict("Execution halted")
            if isinstance(bridge, QmtBridgeClient) and epoch is None:
                raise ExecutionConflict("Bridge session is unavailable before dispatch")
        except (ExecutionConflict, PermissionError) as exc:
            _release(intent, "BLOCKED", str(exc), at)
            return intent
        if not _reserve(db, intent, at, quote=quote, quotes=quotes, limits=limits):
            _release(intent, "BLOCKED", intent.error_message, at)
            return intent
        intent.status = "DISPATCHING"
        payload = {
            "exchange": live_quote_code(intent.symbol)[:2].upper(),
            "symbol": intent.symbol, "side": intent.side, "quantity": intent.quantity,
            "price": intent.price, "short_remark_token": intent.client_order_token,
        }
        db.add(BrokerOrder(
            account_id=account.id, broker_trading_day=_trading_day(at), exchange=payload["exchange"],
            symbol=intent.symbol, side=intent.side, quantity=intent.quantity, price=intent.price,
            filled_quantity=0, remaining_quantity=intent.quantity, status="DISPATCHING",
            short_remark_token=intent.client_order_token, source="PLATFORM",
        ))
        account_id = account.id

    if get_halt_state(db, account_id) is not None:
        with _write(db):
            intent = _intent(db, intent_id)
            order = _broker_order(db, intent)
            _release(intent, "BLOCKED", "Execution halted before broker handoff", utc_now(now))
            if order is not None:
                order.status, order.remaining_quantity = "BLOCKED", 0
        return intent
    db.rollback()

    # Once admitted, a missing reply is ambiguous. Never repeat this command.
    broker_id = None
    try:
        result = bridge.request("PLACE_ORDER", **payload, **({"session_epoch": epoch} if epoch else {}))
        if not isinstance(result, dict) or not (
            result.get("broker_order_id") or type(result.get("seq")) is int and result["seq"] > 0
        ):
            raise BridgeUnavailable("Broker returned no confirmed submission receipt")
        broker_id = result.get("broker_order_id")
        status, error = "ACKNOWLEDGED", None
    except BridgeCommandError as exc:
        status, error = ("REJECTED" if exc.code == "PROTOCOL_ERROR" else "UNKNOWN"), str(exc)
    except (BridgeUnavailable, BrokerQueryError, ProtocolError, TimeoutError, OSError) as exc:
        status, error = "UNKNOWN", str(exc)

    with _write(db):
        intent = _intent(db, intent_id)
        order = _broker_order(db, intent)
        # The periodic reconciler may already have stronger, more recent broker evidence.
        if intent.status == "DISPATCHING" and order is not None and order.status == "DISPATCHING":
            order.status = status
            order.broker_order_id = broker_id
            if status == "REJECTED":
                order.remaining_quantity = 0
                _release(intent, status, error, utc_now(now))
            else:
                intent.status, intent.broker_order_id = status, broker_id
                intent.error_message, intent.updated_at = error, utc_now(now)
    if isinstance(bridge, QmtBridgeClient) and status == "ACKNOWLEDGED":
        try:
            sync_live_account(db, account_id, bridge)
        except Exception:
            logger.exception("Post-submit reconciliation failed for account %s", account_id)
    return _intent(db, intent_id)


def recover_pending_intents(db: Session) -> dict:
    """Run under the instance lock at startup before the scheduler or routes process requests."""
    at = utc_now()
    released = unknown = 0
    with _write(db):
        intents = list(db.scalars(select(OrderIntent).where(or_(
            OrderIntent.status.in_({"AUTHORIZED", "RESERVED", "DISPATCHING"}),
            (OrderIntent.status == "ACKNOWLEDGED") & OrderIntent.broker_order_id.is_(None),
        ))))
        for intent in intents:
            if intent.status in {"AUTHORIZED", "RESERVED"}:
                _release(intent, "BLOCKED", "Interrupted before broker handoff", at)
                released += 1
            else:
                order = _broker_order(db, intent)
                if order is not None:
                    order.status = "UNKNOWN"
                intent.status = "UNKNOWN"
                intent.error_message = "Broker handoff is unconfirmed after restart"
                intent.updated_at = at
                unknown += 1
    return {"released": released, "unknown": unknown}


def activate_halt(db: Session, account_id: int | None, reason: str, triggered_by: str) -> ExecutionHaltState:
    at = utc_now()
    with _write(db):
        account = _account(db, account_id) if account_id is not None else None
        halt = db.scalar(select(ExecutionHaltState).filter_by(account_id=account_id))
        already_halted = halt is not None and halt.is_halted
        if halt is None:
            halt = ExecutionHaltState(account_id=account_id)
            db.add(halt)
        halt.is_halted, halt.reason, halt.triggered_by = True, reason, triggered_by
        halt.triggered_at, halt.resumed_at, halt.resumed_by, halt.updated_at = at, None, None, at
        intents = update(OrderIntent).where(
            OrderIntent.status.in_({"DRAFT", "AUTHORIZED", "RESERVED"}),
            OrderIntent.source.in_({"HUMAN_CONFIRM", "ARMED_CONDITION"}),
        )
        rules = update(ArmedConditionalOrder).where(
            ArmedConditionalOrder.status == "ARMED",
            ArmedConditionalOrder.account_id.in_(select(GuardianAccount.id).where(GuardianAccount.mode.in_(LIVE_MODES))),
        )
        if account_id is not None:
            intents = intents.where(OrderIntent.account_id == account_id)
            rules = rules.where(ArmedConditionalOrder.account_id == account_id)
        db.execute(intents.values(
            status="BLOCKED", confirmation_token_hash=None, error_message="Execution halted",
            reserved_cash="0", reserved_qty=0, updated_at=at,
        ))
        db.execute(rules.values(status="PAUSED", pause_reason="HALTED", updated_at=at))
        db.flush()
        if not already_halted:
            _fence_bridge_sessions(account)
    return halt


def resume_halt(
    db: Session, account_id: int | None, resumed_by: str, *, acknowledge_unresolved: bool = False,
) -> ExecutionHaltState:
    if not resumed_by.strip():
        raise ValueError("A resume actor is required")
    at = utc_now()
    with _write(db):
        halt = db.scalar(select(ExecutionHaltState).filter_by(account_id=account_id))
        if halt is None or not halt.is_halted:
            raise ExecutionConflict("This scope has no active halt")
        if not acknowledge_unresolved:
            for model in (OrderIntent, BrokerOrder):
                unresolved = select(model.id).where(or_(
                    model.status.in_({"RESERVED", "DISPATCHING", "UNKNOWN"}),
                    (model.status == "ACKNOWLEDGED") & model.broker_order_id.is_(None),
                ))
                if account_id is not None:
                    unresolved = unresolved.where(model.account_id == account_id)
                if db.scalar(unresolved.limit(1)) is not None:
                    raise ExecutionConflict("Unresolved orders require reconciliation or explicit acknowledgement")
        halt.is_halted, halt.resumed_at, halt.resumed_by, halt.updated_at = False, at, resumed_by, at
    return halt


def cancel_open_orders(db: Session, account_id: int, bridge_client=None, *, confirm_cancel: bool = False) -> dict:
    if confirm_cancel is not True:
        raise PermissionError("Explicit open-order cancellation confirmation is required")
    bridge = _bound_bridge(_account(db, account_id), bridge_client)
    db.rollback()
    if not sync_live_account(db, account_id, bridge):
        raise ExecutionConflict("Broker snapshot unavailable")
    eligible = {"ACKNOWLEDGED", "PART_FILLED"}
    order_ids = list(db.scalars(select(BrokerOrder.id).where(
        BrokerOrder.account_id == account_id, BrokerOrder.status.in_(eligible),
        BrokerOrder.broker_order_id.is_not(None), BrokerOrder.remaining_quantity > 0,
    )))
    requested, failed = [], []
    for order_id in order_ids:
        with _write(db):
            order = db.get(BrokerOrder, order_id, populate_existing=True)
            if order is None or order.status not in eligible or order.remaining_quantity <= 0:
                continue
            previous_status = order.status
            broker_id = order.broker_order_id
            order.status = "CANCEL_PENDING"
        try:
            bridge.request("CANCEL_ORDER", broker_order_id=broker_id)
            requested.append(broker_id)
        except (BridgeCommandError, BridgeUnavailable, BrokerQueryError, ProtocolError, TimeoutError, OSError) as exc:
            with _write(db):
                order = db.get(BrokerOrder, order_id, populate_existing=True)
                if order is not None and order.status == "CANCEL_PENDING":
                    order.status = previous_status if isinstance(exc, BridgeCommandError) else "UNKNOWN"
            failed.append({"broker_order_id": broker_id, "error": str(exc)})
    return {"requested": requested, "failed": failed}
