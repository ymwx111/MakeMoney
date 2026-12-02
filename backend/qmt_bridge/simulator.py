"""Deterministic broker ledger and callback faults for the standalone bridge."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .protocol import BrokerQueryError, Frame, ProtocolError, limit_terms, positive_price, validate_token


ACTIVE = {"ACKNOWLEDGED", "PART_FILLED"}
CALLBACK_EVENTS = {"ORDER_UPDATE", "TRADE_FILL", "ORDER_RESPONSE", "CANCEL_RESPONSE"}
QUERIES = {"QUERY_ACCOUNT", "QUERY_ORDERS", "QUERY_TRADES", "QUERY_POSITIONS", "SNAPSHOT"}


class Simulator:
    """In-process ledger with an optional atomic checkpoint for child restarts.

    Explicit fills are fee-free. Buy fills settle for sale on the next trading day.
    Snapshot cash and sellable quantities are net of outstanding order reservations.
    """

    def __init__(self, account_ref: str, state_file: Path | None = None):
        self.account_ref = account_ref
        self.state_file = state_file
        self.connected = True
        self._events: list[tuple[str, dict]] = []
        self._held: Frame | None = None
        self._released: list[Frame] = []
        self.duplicate = False
        self.out_of_order = False
        self.drop = False
        self.none_query: str | None = None
        self._state = {
            "account_ref": account_ref,
            "broker_trading_day": "2025-01-02",
            "balance": "500000",
            "seq": 0,
            "orders": {},
            "trades": {},
            "positions": {},
        }
        if state_file is not None and state_file.exists():
            state = json.loads(state_file.read_text(encoding="utf-8"))
            if state.get("account_ref") != account_ref:
                raise ProtocolError("simulator checkpoint belongs to another account")
            self._state = state

    @property
    def trading_day(self) -> str:
        return self._state["broker_trading_day"]

    def _commit(self, **changes) -> None:
        state = self._state | changes
        if self.state_file is not None:
            temp_path = None
            try:
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", newline="\n", delete=False,
                    dir=self.state_file.parent, prefix=f"{self.state_file.name}.",
                ) as file:
                    temp_path = Path(file.name)
                    json.dump(state, file, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
                    file.flush()
                    os.fsync(file.fileno())
                temp_path.replace(self.state_file)
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
        self._state = state

    def _business_event(self, name: str, data: dict) -> None:
        if self.connected:
            self._events.append((name, data.copy()))

    def drain_events(self) -> list[tuple[str, dict]]:
        events, self._events = self._events, []
        return events

    def _release_held(self) -> None:
        if self._held is not None:
            self._released.append(self._held)
            if self.duplicate:
                self._released.append(self._held)
            self._held = None

    def deliver(self, frames: list[Frame]) -> list[Frame]:
        """Inject delivery faults after assigning stable event identities."""
        delivered, self._released = self._released, []
        for frame in frames:
            if frame["name"] not in CALLBACK_EVENTS:
                delivered.append(frame)
            elif not self.drop:
                if self.out_of_order and self._held is None:
                    self._held = frame
                    continue
                delivered.append(frame)
                if self.duplicate:
                    delivered.append(frame)
                self._release_held()
                delivered.extend(self._released)
                self._released.clear()
        return delivered

    def configure_faults(
        self, *, duplicate: bool = False, out_of_order: bool = False, drop: bool = False,
        none_query: str | None = None,
    ) -> dict:
        if any(type(flag) is not bool for flag in (duplicate, out_of_order, drop)):
            raise ProtocolError("callback faults require boolean values")
        if none_query not in (None, False) and none_query not in QUERIES:
            raise ProtocolError("unknown None query fault target")
        self._release_held()
        self.duplicate, self.out_of_order, self.drop = duplicate, out_of_order, drop
        self.none_query = none_query or None
        return {}

    def disconnect(self) -> dict:
        self._release_held()
        self.connected = False
        self._events.append(("DISCONNECTED", {"broker_trading_day": self.trading_day}))
        return {}

    def reconnect(self) -> dict:
        self._release_held()
        self.connected = True
        self._events.append(("RECONNECTED", {"broker_trading_day": self.trading_day}))
        return {}

    def rollover(self, broker_trading_day: str | None = None) -> dict:
        current = date.fromisoformat(self.trading_day)
        if broker_trading_day is None:
            next_day = current + timedelta(days=1)
            while next_day.weekday() >= 5:
                next_day += timedelta(days=1)
        else:
            next_day = date.fromisoformat(broker_trading_day)
        if next_day <= current:
            raise ProtocolError("rollover requires a later trading day")
        day = next_day.isoformat()
        positions = {
            key: row | {"sellable": row["quantity"]}
            for key, row in self._state["positions"].items()
        }
        self._commit(broker_trading_day=day, positions=positions)
        self._release_held()
        self._business_event("TRADING_DAY", {"broker_trading_day": day})
        return {"broker_trading_day": day}

    def _require_connection(self) -> None:
        if not self.connected:
            raise ConnectionError("simulated broker is disconnected")

    def _query(self, name: str) -> None:
        if not self.connected or self.none_query == name:
            raise BrokerQueryError(f"{name} returned unavailable evidence")

    def _today_rows(self, ledger: str) -> list[dict]:
        return [row for row in self._state[ledger].values() if row["broker_trading_day"] == self.trading_day]

    def _available_cash(self) -> Decimal:
        reserved = sum(
            Decimal(row["price"]) * row["remaining_quantity"]
            for row in self._today_rows("orders") if row["side"] == "BUY" and row["status"] in ACTIVE
        )
        return Decimal(self._state["balance"]) - reserved

    def _available_shares(self, position: dict) -> int:
        reserved = sum(
            row["remaining_quantity"]
            for row in self._today_rows("orders")
            if row["side"] == "SELL" and row["status"] in ACTIVE
            and (row["exchange"], row["symbol"]) == (position["exchange"], position["symbol"])
        )
        return position["sellable"] - reserved

    def query_account(self) -> dict:
        self._query("QUERY_ACCOUNT")
        return {"cash": format(self._available_cash(), "f")}

    def query_orders(self) -> list[dict]:
        self._query("QUERY_ORDERS")
        return [row.copy() for row in self._today_rows("orders")]

    def query_trades(self) -> list[dict]:
        self._query("QUERY_TRADES")
        return [row.copy() for row in self._today_rows("trades")]

    def query_positions(self) -> list[dict]:
        self._query("QUERY_POSITIONS")
        return [
            row | {"sellable": self._available_shares(row)}
            for row in self._state["positions"].values() if row["quantity"]
        ]

    def snapshot(self) -> dict:
        self._query("SNAPSHOT")
        return {
            "broker_trading_day": self.trading_day,
            **self.query_account(),
            "positions": self.query_positions(),
            "orders": self.query_orders(),
            "trades": self.query_trades(),
        }

    def place_order(
        self, exchange: str, symbol: str, side: str, quantity: int, price: str, short_remark_token: str,
    ) -> dict:
        self._require_connection()
        token = validate_token(short_remark_token)
        seq, _ = self._place(exchange, symbol, side, quantity, price, token, source="PLATFORM")
        return {"seq": seq}

    def external_order(self, exchange: str, symbol: str, side: str, quantity: int, price: str) -> dict:
        _, order_id = self._place(exchange, symbol, side, quantity, price, None, source="EXTERNAL")
        return {"broker_order_id": order_id}

    def _place(
        self, exchange: str, symbol: str, side: str, quantity: int, price: str, token: str | None, *, source: str,
    ) -> tuple[int, str]:
        limit = limit_terms(exchange, symbol, side, quantity, price)
        position = self._state["positions"].get(f"{exchange}:{symbol}")
        if side == "BUY" and limit * quantity > self._available_cash():
            raise ProtocolError("insufficient cash")
        if side == "SELL" and (position is None or quantity > self._available_shares(position)):
            raise ProtocolError("insufficient sellable shares")

        seq = self._state["seq"] + 1
        order_id = f"sim-{seq}"
        order = {
            "broker_order_id": order_id,
            "broker_trading_day": self.trading_day,
            "exchange": exchange,
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "price": format(limit, "f"),
            "filled_quantity": 0,
            "remaining_quantity": quantity,
            "status": "ACKNOWLEDGED",
            "short_remark_token": token,
            "source": source,
        }
        self._commit(seq=seq, orders=self._state["orders"] | {order_id: order})
        if source == "PLATFORM":
            self._business_event("ORDER_RESPONSE", {
                "broker_order_id": order_id, "seq": seq, "short_remark_token": token,
            })
        self._business_event("ORDER_UPDATE", order)
        return seq, order_id

    def _active_order(self, broker_order_id: str) -> dict:
        order = self._state["orders"].get(str(broker_order_id))
        if order is None or order["broker_trading_day"] != self.trading_day or order["status"] not in ACTIVE:
            raise ProtocolError("no active order with that broker id")
        return order

    def fill(self, broker_order_id: str, quantity: int, price: str | None = None, *, external: bool = False) -> dict:
        order = self._active_order(broker_order_id)
        if external and order["source"] != "EXTERNAL":
            raise ProtocolError("order did not originate externally")
        if type(quantity) is not int or not 0 < quantity <= order["remaining_quantity"]:
            raise ProtocolError("invalid fill quantity")
        limit = Decimal(order["price"])
        fill_price = limit if price is None else positive_price(price)
        buy = order["side"] == "BUY"
        if (buy and fill_price > limit) or (not buy and fill_price < limit):
            raise ProtocolError("fill price violates order limit")

        balance = Decimal(self._state["balance"])
        exchange, symbol = order["exchange"], order["symbol"]
        key = f"{exchange}:{symbol}"
        position = self._state["positions"].get(key, {
            "exchange": exchange, "symbol": symbol, "name": "", "quantity": 0, "sellable": 0, "avg_cost": "0",
        }).copy()
        if buy:
            new_quantity = position["quantity"] + quantity
            cost = Decimal(position["avg_cost"]) * position["quantity"] + fill_price * quantity
            position.update(quantity=new_quantity, avg_cost=format(cost / new_quantity, "f"))
            balance -= fill_price * quantity
        else:
            position["quantity"] -= quantity
            position["sellable"] -= quantity
            balance += fill_price * quantity

        remaining = order["remaining_quantity"] - quantity
        order = order | {
            "filled_quantity": order["filled_quantity"] + quantity,
            "remaining_quantity": remaining,
            "status": "PART_FILLED" if remaining else "FILLED",
        }
        seq = self._state["seq"] + 1
        trade_id = str(seq)
        trade = {
            "broker_trade_id": trade_id,
            **{field: order[field] for field in (
                "broker_order_id", "broker_trading_day", "exchange", "symbol", "side", "source", "short_remark_token",
            )},
            "quantity": quantity,
            "price": format(fill_price, "f"),
        }
        self._commit(
            seq=seq,
            balance=format(balance, "f"),
            orders=self._state["orders"] | {order["broker_order_id"]: order},
            trades=self._state["trades"] | {trade_id: trade},
            positions=self._state["positions"] | {key: position},
        )
        self._business_event("TRADE_FILL", trade)
        self._business_event("ORDER_UPDATE", order)
        return {"broker_trade_id": trade_id}

    def cancel_order(self, broker_order_id: str) -> dict:
        self._require_connection()
        return self._cancel(broker_order_id, external=False)

    def external_cancel(self, broker_order_id: str) -> dict:
        return self._cancel(broker_order_id, external=True)

    def _cancel(self, broker_order_id: str, *, external: bool) -> dict:
        order = self._active_order(broker_order_id) | {"status": "CANCELED"}
        seq = self._state["seq"] + 1
        self._commit(seq=seq, orders=self._state["orders"] | {order["broker_order_id"]: order})
        if not external:
            self._business_event("CANCEL_RESPONSE", {"broker_order_id": order["broker_order_id"], "seq": seq, "cancel_result": 0})
        self._business_event("ORDER_UPDATE", order)
        return {"seq": seq}

    @staticmethod
    def close() -> None:
        pass

    @staticmethod
    def crash() -> None:
        os._exit(86)
