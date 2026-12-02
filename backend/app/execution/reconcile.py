from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from threading import Lock
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, sessionmaker

from app.execution.bridge_client import BridgeUnavailable, QmtBridgeClient
from app.models.entities import AccountHolding, BrokerEventLog, BrokerOrder, BrokerTrade, GuardianAccount
from app.portfolio.accounts import list_account_holdings
from qmt_bridge.protocol import BrokerQueryError

if TYPE_CHECKING:
    from apscheduler.job import Job
    from apscheduler.schedulers.base import BaseScheduler


_TERMINAL = {"FILLED", "CANCELED", "REJECTED", "BLOCKED"}
_ORDER_PROGRESS = {
    "DRAFT": 0,
    "AUTHORIZED": 1,
    "RESERVED": 2,
    "DISPATCHING": 3,
    "ACKNOWLEDGED": 4,
    "PART_FILLED": 5,
    "CANCEL_PENDING": 6,
}


def _snapshot_day(snapshot: dict) -> str:
    """Require every component before using absence as evidence."""
    try:
        day = snapshot["broker_trading_day"]
        if date.fromisoformat(day).isoformat() != day or not Decimal(snapshot["cash"]).is_finite():
            raise ValueError
        if any(not isinstance(snapshot[key], list) for key in ("orders", "trades", "positions")):
            raise ValueError
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise BrokerQueryError("Incomplete broker snapshot") from exc
    return day


def _advance_order(order: BrokerOrder, filled: int, status: str | None = None, *, snapshot: bool = False) -> None:
    if not 0 <= filled <= order.quantity:
        raise BrokerQueryError("Broker fills exceed valid order quantity")
    if status == "FILLED":
        filled = order.quantity
    order.filled_quantity = max(order.filled_quantity, filled)
    order.remaining_quantity = order.quantity - order.filled_quantity

    if order.remaining_quantity == 0:
        order.status = "FILLED"
    elif order.status in _TERMINAL:
        return
    elif status in _TERMINAL:
        order.status = status
    elif status == "UNKNOWN":
        order.status = "UNKNOWN"
    elif snapshot and order.status == "CANCEL_PENDING" and status in {"ACKNOWLEDGED", "PART_FILLED"}:
        order.status = status
    elif status is not None and _ORDER_PROGRESS.get(status, -1) > _ORDER_PROGRESS.get(order.status, -1):
        order.status = status

    if order.filled_quantity and order.status in _ORDER_PROGRESS and _ORDER_PROGRESS[order.status] < 5:
        order.status = "PART_FILLED"


class BrokerReconciler:
    """Apply broker evidence from a started bridge in one main-process transaction."""

    def __init__(self, client: QmtBridgeClient, session_factory: sessionmaker[Session], account_id: int):
        self.client = client
        self.session_factory = session_factory
        self.account_id = account_id
        self._writer = Lock()

    def sync(self) -> bool:
        """Merge buffered callbacks and refresh the account from a complete snapshot."""
        return self._sync()

    def finalize_day(self, broker_trading_day: str) -> bool:
        """Persist the complete day-end evidence while the broker can still query that day."""
        return self._sync(broker_trading_day)

    def schedule(
        self,
        scheduler: BaseScheduler,
        *,
        interval_seconds: float,
        closed_trading_day: Callable[[], str | None] | None = None,
    ) -> Job:
        """Schedule an initial sync and periodic repair for an explicitly configured account."""
        def reconcile_scheduled() -> None:
            day = closed_trading_day() if closed_trading_day is not None else None
            self._sync(day)

        return scheduler.add_job(
            reconcile_scheduled,
            "interval",
            seconds=interval_seconds,
            next_run_time=datetime.now(timezone.utc),
            id=f"broker-reconcile-{self.account_id}",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )

    def _sync(self, close_day: str | None = None) -> bool:
        with self._writer:
            # The pipe reader buffers callbacks before and during the snapshot query.
            try:
                snapshot, epoch = self.client.request_with_epoch("SNAPSHOT")
                day = _snapshot_day(snapshot)
            except (BrokerQueryError, BridgeUnavailable):
                snapshot, day, epoch = None, None, None
            events = self.client.drain_events()
            try:
                with self.session_factory.begin() as db:
                    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
                    account = db.get(GuardianAccount, self.account_id)
                    expected_mode = "QMT_SIM" if self.client.mode == "simulator" else "QMT_LIVE"
                    if account is None or account.mode != expected_mode or account.broker_account_ref != self.client.account_ref:
                        raise ValueError("Guardian account does not match the bound QMT bridge")

                    last_day = db.scalar(select(func.max(BrokerEventLog.broker_trading_day)).where(
                        BrokerEventLog.account_id == self.account_id, BrokerEventLog.name == "DAY_OBSERVED",
                    ))
                    if day is not None and last_day is not None and day < last_day:
                        snapshot, day = None, None
                    effective_day = day or last_day
                    for event in events:
                        self._merge_event(db, event, effective_day)
                    if snapshot is None:
                        return False

                    self._merge_snapshot(db, account, snapshot, day)
                    if day != last_day:
                        self._log_snapshot(db, "DAY_OBSERVED", day, epoch, {})
                    if close_day == day:
                        self._log_snapshot(db, "DAY_FINALIZED", day, epoch, snapshot)
                    return close_day is None or close_day == day
            except BaseException:
                self.client.restore_events(events)
                raise

    def _merge_event(self, db: Session, event: dict, current_day: str | None) -> None:
        if event["kind"] != "event" or event["account_ref"] != self.client.account_ref:
            return
        name, row = event["name"], event["payload"]
        wrote = db.execute(insert(BrokerEventLog).values(
            account_id=self.account_id,
            session_epoch=event["session_epoch"],
            seq=event["seq"],
            name=name,
            ts=event["ts"],
            broker_trading_day=row.get("broker_trading_day"),
            payload=row,
        ).on_conflict_do_nothing(index_elements=["session_epoch", "seq"])).rowcount
        if wrote and name == "ORDER_UPDATE":
            self._merge_order(db, row, current_day=current_day)
        elif wrote and name == "TRADE_FILL":
            self._merge_trade(db, row)

    def _order_key(self, row: dict) -> dict:
        return {
            "account_id": self.account_id,
            "broker_trading_day": row["broker_trading_day"],
            "exchange": row["exchange"],
            "broker_order_id": row["broker_order_id"],
        }

    def _merge_order(
        self, db: Session, row: dict, *, current_day: str | None = None, snapshot: bool = False,
    ) -> None:
        key = self._order_key(row)
        order = db.scalar(select(BrokerOrder).filter_by(**key))
        token = row.get("short_remark_token")
        mapped = None
        if token and order is None and row["source"] == "PLATFORM":
            mapped = db.scalar(select(BrokerOrder).filter_by(account_id=self.account_id, short_remark_token=token))
            if (
                mapped is not None and mapped.broker_order_id is None and mapped.source == "PLATFORM"
                and mapped.broker_trading_day == row["broker_trading_day"] and mapped.exchange == row["exchange"]
                and mapped.symbol == row["symbol"] and mapped.side == row["side"] and mapped.quantity == row["quantity"]
                and Decimal(mapped.price) == Decimal(row["price"])
            ):
                order = mapped
                order.broker_order_id = row["broker_order_id"]

        if order is None:
            # Simulator provenance is part of its ledger. A live remark alone cannot prove local dispatch.
            source = row["source"] if self.client.mode == "simulator" else "EXTERNAL"
            order = BrokerOrder(
                **key, symbol=row["symbol"], side=row["side"], quantity=row["quantity"], price=row["price"],
                filled_quantity=0, status="UNKNOWN", source=source,
                short_remark_token=token if source == "PLATFORM" and mapped is None else None,
            )
            db.add(order)

        status = row["status"]
        if current_day and order.broker_trading_day < current_day and status not in _TERMINAL:
            status = "UNKNOWN"
        fills = db.scalar(select(func.coalesce(func.sum(BrokerTrade.quantity), 0)).filter_by(**key))
        _advance_order(order, max(row["filled_quantity"], fills), status, snapshot=snapshot)
        db.flush()
        if order.source == "PLATFORM":
            db.execute(update(BrokerTrade).filter_by(**key).where(BrokerTrade.source != "PLATFORM").values(source="PLATFORM"))

    def _merge_trade(self, db: Session, row: dict) -> None:
        key = self._order_key(row)
        trade_key = {**key, "broker_trade_id": row["broker_trade_id"]}
        del trade_key["broker_order_id"]
        order = db.scalar(select(BrokerOrder).filter_by(**key))
        source = order.source if order is not None else (row["source"] if self.client.mode == "simulator" else "EXTERNAL")
        wrote = db.execute(insert(BrokerTrade).values(
            **trade_key, broker_order_id=row["broker_order_id"], symbol=row["symbol"], side=row["side"],
            quantity=row["quantity"], price=row["price"], source=source,
        ).on_conflict_do_nothing(index_elements=list(trade_key))).rowcount
        if wrote and order is not None:
            fills = db.scalar(select(func.sum(BrokerTrade.quantity)).filter_by(**key))
            _advance_order(order, fills)
            db.flush()

    def _merge_snapshot(self, db: Session, account: GuardianAccount, snapshot: dict, day: str) -> None:
        for row in snapshot["orders"]:
            self._merge_order(db, row, snapshot=True)
        for row in snapshot["trades"]:
            self._merge_trade(db, row)

        seen_orders = {(row["broker_trading_day"], row["exchange"], row["broker_order_id"]) for row in snapshot["orders"]}
        unresolved_orders = db.scalars(select(BrokerOrder).where(
            BrokerOrder.account_id == self.account_id,
            BrokerOrder.broker_trading_day < day,
            BrokerOrder.status.not_in(_TERMINAL | {"UNKNOWN"}),
        ))
        for order in unresolved_orders:
            if (order.broker_trading_day, order.exchange, order.broker_order_id) not in seen_orders:
                order.status = "UNKNOWN"

        # A fill can already be included in the asset query. Only snapshots set cash and holdings.
        positions = {(row["exchange"], row["symbol"]): row for row in snapshot["positions"]}
        holdings = {(row.exchange, row.symbol): row for row in list_account_holdings(db, self.account_id)}
        changed = positions.keys() != holdings.keys()
        for key, row in positions.items():
            values = {field: row[field] for field in ("name", "quantity", "sellable", "avg_cost")}
            holding = holdings.get(key)
            if holding is None:
                db.add(AccountHolding(account_id=self.account_id, exchange=key[0], symbol=key[1], **values))
            else:
                for field, value in values.items():
                    if getattr(holding, field) != value:
                        setattr(holding, field, value)
                        changed = True
        for key in holdings.keys() - positions.keys():
            db.delete(holdings[key])

        cash = str(snapshot["cash"])
        if changed or account.cash != cash or account.coverage != "FULL":
            account.revision += 1
        account.cash = cash
        account.coverage = "FULL"
        account.source = "BROKER_SYNC"
        account.as_of = datetime.now(timezone.utc).isoformat()

    def _log_snapshot(self, db: Session, name: str, day: str, epoch: str, payload: dict) -> None:
        key = {"account_id": self.account_id, "broker_trading_day": day, "name": name}
        if db.scalar(select(BrokerEventLog.id).filter_by(**key)) is None:
            db.add(BrokerEventLog(
                **key, session_epoch=epoch, seq=None, payload=payload,
                ts=datetime.now(timezone.utc).isoformat(),
            ))
