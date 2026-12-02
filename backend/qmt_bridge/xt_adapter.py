"""Translate the miniQMT stock SDK into the bridge protocol's broker data."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import logging
import math
from queue import Empty, SimpleQueue
from secrets import randbelow
from threading import Lock
from typing import Any

from .protocol import BrokerQueryError, ProtocolError, limit_terms, validate_token


logger = logging.getLogger(__name__)
MARKET_TIMEZONE = timezone(timedelta(hours=8))
PLATFORM_STRATEGY = "MakeMoney"

# https://dict.thinktrader.net/nativeApi/xttrader.html#委托状态-order-status
ORDER_STATUS = {
    48: "DISPATCHING",
    49: "DISPATCHING",
    50: "ACKNOWLEDGED",
    51: "CANCEL_PENDING",
    52: "CANCEL_PENDING",
    53: "CANCELED",
    54: "CANCELED",
    55: "PART_FILLED",
    56: "FILLED",
    57: "REJECTED",
    255: "UNKNOWN",
}
ORDER_FIELDS = (
    "account_id", "stock_code", "order_id", "order_time", "order_type", "order_volume",
    "price", "traded_volume", "order_status", "strategy_name", "order_remark",
)
TRADE_FIELDS = (
    "account_id", "stock_code", "order_id", "traded_id", "traded_time", "order_type",
    "traded_volume", "traded_price", "strategy_name", "order_remark",
)
RESPONSE_FIELDS = ("account_id", "order_id", "seq", "order_remark")
ERROR_FIELDS = ("account_id", "order_id", "error_id", "error_msg", "order_remark")


def _load_sdk() -> tuple:
    from xtquant import xtconstant
    from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
    from xtquant.xttype import StockAccount

    return XtQuantTrader, XtQuantTraderCallback, StockAccount, xtconstant


def _today() -> str:
    return datetime.now(MARKET_TIMEZONE).date().isoformat()


def _trading_day(value: int | str | None, fallback: str) -> str:
    if not value:
        return fallback
    text = str(value)
    if len(text) == 10 and "-" in text:
        return date.fromisoformat(text).isoformat()
    if len(text) in (8, 14) and text.startswith(("19", "20")):
        return datetime.strptime(text[:8], "%Y%m%d").date().isoformat()
    if len(text) in (10, 13) and text.isascii() and text.isdecimal():
        seconds = int(text) / (1000 if len(text) == 13 else 1)
        return datetime.fromtimestamp(seconds, MARKET_TIMEZONE).date().isoformat()
    # Some brokers send only the time of day. Preserve the callback's observed calendar day.
    if len(text) <= 9 and text.isascii() and text.isdecimal():
        return fallback
    raise ValueError("unsupported SDK trading timestamp")


def _copy_fields(data: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: getattr(data, field, None) for field in fields}


def _instrument(code: str) -> tuple[str, str]:
    symbol, exchange = code.rsplit(".", 1)
    return exchange, symbol


def _decimal_string(value: Any) -> str:
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("non-finite SDK decimal")
    return format(number, "f")


class XtAdapter:
    """One subscribed account. SDK callback methods only copy and enqueue records."""

    def __init__(self, account_ref: str, path: str, *, sdk: tuple | None = None):
        trader_type, callback_type, account_type, self.constants = sdk if sdk is not None else _load_sdk()
        self.account_ref = account_ref
        self.account = account_type(account_ref)
        self.connected = False
        self._callback_generation = 0
        self._callback_lock = Lock()
        self._events: SimpleQueue[tuple[str, dict, str]] = SimpleQueue()
        self.trader = trader_type(path, randbelow(2**31 - 1) + 1)
        adapter = self

        # See the SDK callback and data-structure contracts in the official xttrader reference.
        class Callback(callback_type):
            def on_disconnected(self):
                adapter._enqueue("DISCONNECTED", {})

            def on_stock_order(self, data):
                adapter._enqueue("ORDER_UPDATE", _copy_fields(data, ORDER_FIELDS))

            def on_stock_trade(self, data):
                adapter._enqueue("TRADE_FILL", _copy_fields(data, TRADE_FIELDS))

            def on_order_stock_async_response(self, data):
                adapter._enqueue("ORDER_RESPONSE", _copy_fields(data, RESPONSE_FIELDS))

            def on_cancel_order_stock_async_response(self, data):
                adapter._enqueue("CANCEL_RESPONSE", _copy_fields(data, RESPONSE_FIELDS + ("cancel_result",)))

            def on_order_error(self, data):
                adapter._enqueue("ORDER_ERROR", _copy_fields(data, ERROR_FIELDS))

            def on_cancel_error(self, data):
                adapter._enqueue("CANCEL_ERROR", _copy_fields(data, ERROR_FIELDS))

        self.callback = Callback()
        try:
            self.trader.register_callback(self.callback)
            self.trader.start()
            self.trader.set_relaxed_response_order_enabled(True)
            with self._callback_lock:
                self.connected = True
            if self.trader.connect() != 0 or not self.connected:
                raise ConnectionError("miniQMT connect failed")
            if self.trader.subscribe(self.account) != 0 or not self.connected:
                raise ConnectionError("miniQMT account subscription failed")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.connected = False
        self.trader.stop()

    def _enqueue(self, name: str, data: dict) -> None:
        if data.get("account_id") not in (None, self.account_ref):
            return
        with self._callback_lock:
            if name == "DISCONNECTED":
                self.connected = False
            if name in ("ORDER_UPDATE", "TRADE_FILL", "DISCONNECTED"):
                self._callback_generation += 1
            self._events.put((name, data, _today()))

    def drain_events(self) -> list[tuple[str, dict]]:
        events = []
        while True:
            try:
                name, data, day = self._events.get_nowait()
            except Empty:
                return events
            try:
                if name == "ORDER_UPDATE":
                    data = self._order(data, day)
                elif name == "TRADE_FILL":
                    data = self._trade(data, day)
                elif name == "ORDER_RESPONSE":
                    data = {
                        "broker_order_id": str(data["order_id"]) if data["order_id"] else None,
                        "seq": data["seq"], "short_remark_token": self._provenance(data)["short_remark_token"],
                    }
                elif name == "CANCEL_RESPONSE":
                    data = {
                        "broker_order_id": str(data["order_id"]) if data["order_id"] else None,
                        "seq": data["seq"], "cancel_result": data["cancel_result"],
                    }
                events.append((name, data))
            except (ArithmeticError, TypeError, ValueError, KeyError, AttributeError):
                logger.warning("miniQMT callback contained unrecognized %s data", name)
                events.append(("BROKER_DATA_ERROR", {"event": name}))

    def _query(self, method_name: str) -> Any:
        if not self.connected:
            raise BrokerQueryError("miniQMT is disconnected")
        try:
            result = getattr(self.trader, method_name)(self.account)
        except Exception as error:
            raise BrokerQueryError(f"miniQMT {method_name} failed") from error
        if result is None or not self.connected:
            raise BrokerQueryError(f"miniQMT {method_name} returned unavailable evidence")
        return result

    def _verify_account(self, data: Any) -> None:
        if getattr(data, "account_id", None) not in (None, self.account_ref):
            raise BrokerQueryError("miniQMT query returned an unexpected account")

    def query_account(self) -> dict:
        data = self._query("query_stock_asset")
        self._verify_account(data)
        try:
            return {"cash": _decimal_string(data.cash)}
        except (ArithmeticError, AttributeError, ValueError) as error:
            raise BrokerQueryError("miniQMT returned invalid account cash") from error

    def _query_rows(self, name: str, convert) -> list[dict]:
        data = self._query(name)
        if not isinstance(data, list):
            raise BrokerQueryError(f"miniQMT {name} returned an invalid result type")
        try:
            rows = []
            for row in data:
                self._verify_account(row)
                rows.append(convert(row))
            return rows
        except (ArithmeticError, TypeError, AttributeError, ValueError, KeyError) as error:
            raise BrokerQueryError(f"miniQMT {name} returned invalid records") from error

    def query_orders(self) -> list[dict]:
        day = _today()
        return self._query_rows("query_stock_orders", lambda row: self._order(_copy_fields(row, ORDER_FIELDS), day))

    def query_trades(self) -> list[dict]:
        day = _today()
        return self._query_rows("query_stock_trades", lambda row: self._trade(_copy_fields(row, TRADE_FIELDS), day))

    def query_positions(self) -> list[dict]:
        return self._query_rows("query_stock_positions", self._position)

    def snapshot(self) -> dict:
        with self._callback_lock:
            generation = self._callback_generation
        day = _today()
        snapshot = {
            "broker_trading_day": day,
            "orders": self.query_orders(),
            "trades": self.query_trades(),
            "positions": self.query_positions(),
            **self.query_account(),
        }
        with self._callback_lock:
            if generation != self._callback_generation or day != _today() or not self.connected:
                raise BrokerQueryError("miniQMT changed during snapshot; retry reconciliation")
        return snapshot

    def place_order(
        self, exchange: str, symbol: str, side: str, quantity: int, price: str, short_remark_token: str,
    ) -> dict:
        limit = float(limit_terms(exchange, symbol, side, quantity, price))
        if not math.isfinite(limit) or limit <= 0:
            raise ProtocolError("order price is out of SDK range")
        validate_token(short_remark_token)
        if not self.connected:
            raise ConnectionError("miniQMT is disconnected")
        seq = self.trader.order_stock_async(
            self.account,
            f"{symbol}.{exchange}",
            self.constants.STOCK_BUY if side == "BUY" else self.constants.STOCK_SELL,
            quantity,
            self.constants.FIX_PRICE,
            limit,
            PLATFORM_STRATEGY,
            short_remark_token,
        )
        return self._submission(seq)

    def cancel_order(self, broker_order_id: str) -> dict:
        if not self.connected:
            raise ConnectionError("miniQMT is disconnected")
        if not isinstance(broker_order_id, str) or not (
            broker_order_id.isascii() and broker_order_id.isdecimal() and int(broker_order_id) > 0
        ):
            raise ProtocolError("invalid broker order id")
        return self._submission(self.trader.cancel_order_stock_async(self.account, int(broker_order_id)))

    @staticmethod
    def _submission(seq: int) -> dict:
        if not isinstance(seq, int) or seq <= 0:
            raise RuntimeError("miniQMT rejected the asynchronous request")
        return {"seq": seq}

    def _side(self, order_type: int) -> str:
        if order_type == self.constants.STOCK_BUY:
            return "BUY"
        if order_type == self.constants.STOCK_SELL:
            return "SELL"
        return "UNKNOWN"

    @staticmethod
    def _provenance(data: dict) -> dict:
        try:
            token = validate_token(data.get("order_remark"))
        except ProtocolError:
            token = None
        source = "PLATFORM" if token and data.get("strategy_name") == PLATFORM_STRATEGY else "EXTERNAL"
        return {"short_remark_token": token, "source": source}

    def _order(self, data: dict, day: str) -> dict:
        exchange, symbol = _instrument(data["stock_code"])
        quantity, filled = int(data["order_volume"]), int(data["traded_volume"])
        return {
            "broker_order_id": str(int(data["order_id"])),
            "broker_trading_day": _trading_day(data["order_time"], day),
            "exchange": exchange,
            "symbol": symbol,
            "side": self._side(data["order_type"]),
            "quantity": quantity,
            "price": _decimal_string(data["price"]),
            "filled_quantity": filled,
            "remaining_quantity": max(0, quantity - filled),
            "status": ORDER_STATUS.get(data["order_status"], "UNKNOWN"),
            **self._provenance(data),
        }

    def _trade(self, data: dict, day: str) -> dict:
        exchange, symbol = _instrument(data["stock_code"])
        if not data["traded_id"]:
            raise ValueError("missing SDK trade id")
        return {
            "broker_trade_id": str(data["traded_id"]),
            "broker_order_id": str(int(data["order_id"])),
            "broker_trading_day": _trading_day(data["traded_time"], day),
            "exchange": exchange,
            "symbol": symbol,
            "side": self._side(data["order_type"]),
            "quantity": int(data["traded_volume"]),
            "price": _decimal_string(data["traded_price"]),
            **self._provenance(data),
        }

    @staticmethod
    def _position(data: Any) -> dict:
        exchange, symbol = _instrument(data.stock_code)
        avg_cost = getattr(data, "avg_price", None)
        return {
            "exchange": exchange,
            "symbol": symbol,
            "name": getattr(data, "stock_name", "") or "",
            "quantity": int(data.volume),
            "sellable": int(data.can_use_volume),
            "avg_cost": _decimal_string(data.open_price if avg_cost is None else avg_cost),
        }
