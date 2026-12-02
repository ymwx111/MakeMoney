import ast
import builtins
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from decimal import Decimal
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.execution.bridge_client import QmtBridgeClient
from qmt_bridge.protocol import BrokerQueryError, PROTOCOL_VERSION, decode, encode, make_frame
from qmt_bridge.xt_adapter import XtAdapter


BACKEND = Path(__file__).resolve().parents[1]
ACCOUNT = "contract-account"
BUY = dict(exchange="SZ", symbol="000001", side="BUY", quantity=100, price="10.25")
TOKEN = "A" * 20


class SharedBridgeContract:
    def test_order_fill_cancel_and_snapshot_contract(self):
        baseline = self.request("SNAPSHOT")
        self.assertEqual(baseline["orders"], [])
        self.assertEqual(baseline["positions"], [])
        self.assertEqual(baseline["trades"], [])

        placed = self.request("PLACE_ORDER", **BUY, short_remark_token=TOKEN)
        self.assertIsInstance(placed["seq"], int)
        self.assertGreater(placed["seq"], 0)
        (opened,) = self.request("QUERY_ORDERS")
        self.assertEqual(opened["short_remark_token"], TOKEN)
        self.assertEqual(opened["status"], "ACKNOWLEDGED")
        self.assertEqual(opened["filled_quantity"], 0)
        order_id = opened["broker_order_id"]

        self.fill_order(order_id, 40)
        (partial,) = self.request("QUERY_ORDERS")
        self.assertEqual(partial["status"], "PART_FILLED")
        self.assertEqual(partial["filled_quantity"], 40)
        canceled = self.request("CANCEL_ORDER", broker_order_id=order_id)
        self.assertIsInstance(canceled["seq"], int)
        self.assertGreater(canceled["seq"], 0)

        snapshot = self.request("SNAPSHOT")
        self.assertEqual(snapshot["broker_trading_day"], baseline["broker_trading_day"])
        self.assertEqual(Decimal(baseline["cash"]) - Decimal(snapshot["cash"]), Decimal("410"))
        (position,) = snapshot["positions"]
        self.assertEqual((position["exchange"], position["symbol"], position["quantity"]), ("SZ", "000001", 40))
        self.assertEqual(Decimal(position["avg_cost"]), Decimal("10.25"))
        (order,) = snapshot["orders"]
        self.assertEqual((order["status"], order["quantity"], order["filled_quantity"]), ("CANCELED", 100, 40))
        (trade,) = snapshot["trades"]
        self.assertEqual((trade["broker_order_id"], trade["quantity"], trade["side"]), (order_id, 40, "BUY"))

        events = self.events()
        (acknowledgment,) = [row for name, row in events if name == "ORDER_RESPONSE"]
        self.assertEqual(
            (acknowledgment["seq"], acknowledgment["broker_order_id"], acknowledgment["short_remark_token"]),
            (placed["seq"], order_id, TOKEN),
        )
        self.assertTrue(any(name == "ORDER_UPDATE" and row["broker_order_id"] == order_id for name, row in events))
        self.assertTrue(any(name == "TRADE_FILL" and row == trade for name, row in events))

    def test_non_ascii_and_oversize_remarks_are_rejected_before_dispatch(self):
        for token in ("a" * 21, "同花顺"):
            with self.subTest(token=token):
                self.assert_rejected_remark(token)
        self.assertEqual(self.request("QUERY_ORDERS"), [])

    def test_none_queries_raise_explicitly_and_empty_queries_succeed(self):
        for query in ("QUERY_ACCOUNT", "QUERY_ORDERS", "QUERY_TRADES", "QUERY_POSITIONS"):
            with self.subTest(query=query):
                self.set_none_query(query)
                with self.assertRaises(BrokerQueryError):
                    self.request(query)
                self.set_none_query(None)
                self.assertIsNotNone(self.request(query))
        self.assertEqual(self.request("QUERY_TRADES"), [])


class FakeXtTrader:
    """Small SDK double that traps synchronous SDK queries on a callback stack."""

    def __init__(self, path, session_id):
        self.lifecycle = []
        self.callback = None
        self.in_callback = False
        self.callback_query_calls = []
        self.place_calls = []
        self.none_query = None
        self.order = None
        self.trade = None
        self.cash = Decimal("1000000")

    def register_callback(self, callback):
        self.callback = callback
        self.lifecycle.append("register")

    def start(self):
        self.lifecycle.append("start")

    def set_relaxed_response_order_enabled(self, enabled):
        self.lifecycle.append(("relaxed", enabled))

    def connect(self):
        self.lifecycle.append("connect")
        return 0

    def subscribe(self, account):
        self.lifecycle.append(("subscribe", account.account_id))
        return 0

    def stop(self):
        self.lifecycle.append("stop")

    def callback_with_copy(self, method, record):
        raw = SimpleNamespace(**vars(record))
        self.in_callback = True
        try:
            getattr(self.callback, method)(raw)
        finally:
            self.in_callback = False
        # The SDK owns the raw object after the callback returns.
        raw.__dict__.clear()

    def order_stock_async(self, account, code, order_type, quantity, price_type, price, strategy_name, order_remark):
        self.place_calls.append((account.account_id, code, order_type, quantity, price_type, price, strategy_name, order_remark))
        self.order = SimpleNamespace(
            account_id=account.account_id, stock_code=code, order_id=17, order_type=order_type,
            order_volume=quantity, price=price, traded_volume=0, order_status=50,
            strategy_name=strategy_name, order_remark=order_remark,
        )
        self.callback_with_copy("on_order_stock_async_response", SimpleNamespace(
            account_id=account.account_id, order_id=self.order.order_id, seq=101, order_remark=order_remark,
        ))
        self.callback_with_copy("on_stock_order", self.order)
        return 101

    def cancel_order_stock_async(self, account, order_id):
        if order_id != self.order.order_id:
            raise AssertionError("SDK cancel called for an unexpected order")
        self.order.order_status = 53 if self.order.traded_volume else 54
        self.callback_with_copy("on_stock_order", self.order)
        return 102

    def fill(self, order_id, quantity):
        if str(self.order.order_id) != order_id:
            raise AssertionError("SDK fill called for an unexpected order")
        self.cash -= Decimal(str(self.order.price)) * quantity
        self.order.traded_volume += quantity
        self.order.order_status = 55
        self.trade = SimpleNamespace(
            account_id=self.order.account_id, stock_code=self.order.stock_code,
            order_id=self.order.order_id, order_type=self.order.order_type,
            traded_id="trade-1", traded_volume=quantity, traded_price=self.order.price,
            strategy_name=self.order.strategy_name, order_remark=self.order.order_remark,
        )
        self.callback_with_copy("on_stock_trade", self.trade)
        self.callback_with_copy("on_stock_order", self.order)

    def query(self, name, result):
        if self.in_callback:
            self.callback_query_calls.append(name)
            raise AssertionError(f"SDK sync query during callback: {name}")
        return None if self.none_query == name else result

    def query_stock_asset(self, account):
        return self.query("QUERY_ACCOUNT", SimpleNamespace(account_id=account.account_id, cash=float(self.cash)))

    def query_stock_orders(self, account):
        return self.query("QUERY_ORDERS", [self.order] if self.order else [])

    def query_stock_trades(self, account):
        return self.query("QUERY_TRADES", [self.trade] if self.trade else [])

    def query_stock_positions(self, account):
        positions = []
        if self.trade:
            positions.append(SimpleNamespace(
                account_id=account.account_id, stock_code=self.order.stock_code, volume=self.order.traded_volume,
                can_use_volume=0, avg_price=self.order.price,
            ))
        return self.query("QUERY_POSITIONS", positions)


class XtAdapterContractTests(SharedBridgeContract, unittest.TestCase):
    def setUp(self):
        self.trader = FakeXtTrader("test-sdk", 1)
        constants = SimpleNamespace(STOCK_BUY=23, STOCK_SELL=24, FIX_PRICE=11)
        sdk = (lambda path, session_id: self.trader, object, lambda ref: SimpleNamespace(account_id=ref), constants)
        self.adapter = XtAdapter(ACCOUNT, "test-sdk", sdk=sdk)
        self.addCleanup(self.adapter.close)
        self.assertIn(("relaxed", True), self.trader.lifecycle)
        self.assertIn(("subscribe", ACCOUNT), self.trader.lifecycle)
        self.addCleanup(lambda: self.assertEqual(self.trader.callback_query_calls, []))

    def request(self, name, **payload):
        return getattr(self.adapter, name.lower())(**payload)

    def events(self):
        return self.adapter.drain_events()

    def fill_order(self, order_id, quantity):
        self.trader.fill(order_id, quantity)
        (call,) = self.trader.place_calls
        self.assertEqual(call[-1], TOKEN)
        self.assertTrue(call[-1].isascii())
        self.assertLessEqual(len(call[-1]), 20)

    def set_none_query(self, query):
        self.trader.none_query = query

    def assert_rejected_remark(self, token):
        with self.assertRaises(ValueError):
            self.request("PLACE_ORDER", **BUY, short_remark_token=token)
        self.assertEqual(self.trader.place_calls, [])

    def test_sdk_data_from_another_account_cannot_enter_the_bound_stream(self):
        self.request("PLACE_ORDER", **BUY, short_remark_token=TOKEN)
        self.events()
        other = SimpleNamespace(**(vars(self.trader.order) | {"account_id": "other"}))
        self.trader.callback_with_copy("on_stock_order", other)
        self.assertEqual(self.events(), [])
        self.trader.order = other
        with self.assertRaises(BrokerQueryError):
            self.request("QUERY_ORDERS")


class SimulatorBridgeContractTests(SharedBridgeContract, unittest.TestCase):
    def setUp(self):
        self.client = QmtBridgeClient("simulator", ACCOUNT, request_timeout=5).start()
        self.addCleanup(self.client.close)

    def request(self, name, **payload):
        return self.client.request(name, **payload)

    def events(self):
        return [(frame["name"], frame["payload"]) for frame in self.client.drain_events()]

    def fill_order(self, order_id, quantity):
        self.request("SIM_FILL", broker_order_id=order_id, quantity=quantity)

    def set_none_query(self, query):
        self.request("SIM_FAULT", none_query=query)

    def assert_rejected_remark(self, token):
        with self.assertRaises(ValueError):
            self.request("PLACE_ORDER", **BUY, short_remark_token=token)

    def test_subprocess_and_heartbeat(self):
        self.assertNotEqual(self.client.pid, os.getpid())
        self.assertGreater(self.client.pid, 0)
        self.request("HEARTBEAT")
        self.assertIsNotNone(self.client.last_heartbeat)

    def test_concurrent_requests_are_correlated_with_their_responses(self):
        self.request("PLACE_ORDER", **BUY, short_remark_token=TOKEN)
        (order,) = self.request("QUERY_ORDERS")
        self.fill_order(order["broker_order_id"], 40)
        names = ("QUERY_ACCOUNT", "QUERY_ORDERS", "QUERY_TRADES", "QUERY_POSITIONS", "SNAPSHOT")
        expected = {name: self.request(name) for name in names}
        with ThreadPoolExecutor(max_workers=8) as executor:
            pending = [(name, executor.submit(self.request, name)) for name in names * 4]
            for name, result in pending:
                self.assertEqual(result.result(timeout=5), expected[name])

    def test_application_lifespan_closes_active_bridge_without_xtquant(self):
        from fastapi.testclient import TestClient

        real_import = builtins.__import__

        def import_without_xtquant(name, *args, **kwargs):
            if name.split(".")[0] == "xtquant":
                raise ModuleNotFoundError(name)
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", import_without_xtquant):
            import app.main as application

            with (
                patch.object(application, "SingleInstanceLock", nullcontext),
                patch.object(application, "bootstrap_database"),
                patch.object(application, "_seed_defaults"),
                patch.object(application, "start_scheduler"),
                TestClient(application.app, base_url="http://localhost") as test_client,
            ):
                self.assertEqual(test_client.get("/health").status_code, 200)
                self.assertIsNotNone(self.client.pid)
            self.assertIsNone(self.client.pid)


class ProtocolBoundaryTests(unittest.TestCase):
    def exchange_frames(self, epoch, frames):
        child = subprocess.run(
            [sys.executable, "-m", "qmt_bridge.main", "--mode", "simulator", "--account-ref", ACCOUNT, "--epoch", epoch],
            cwd=BACKEND, input="".join(frames), encoding="utf-8", capture_output=True, timeout=10, check=True,
        )
        return [decode(line) for line in child.stdout.splitlines()]

    def test_submit_response_precedes_order_callbacks_on_the_wire(self):
        epoch = uuid4().hex
        submit = make_frame(
            "request", ACCOUNT, epoch, 1, request_id="submit", name="PLACE_ORDER",
            payload=BUY | {"short_remark_token": TOKEN},
        )
        messages = self.exchange_frames(epoch, [encode(submit)])
        reply, acknowledgment, update = messages
        self.assertEqual((reply["kind"], reply["name"], reply["request_id"]), ("response", "PLACE_ORDER", "submit"))
        self.assertEqual((acknowledgment["kind"], acknowledgment["name"]), ("event", "ORDER_RESPONSE"))
        self.assertEqual((update["kind"], update["name"]), ("event", "ORDER_UPDATE"))
        self.assertEqual(acknowledgment["payload"]["seq"], reply["payload"]["result"]["seq"])
        self.assertEqual(acknowledgment["payload"]["broker_order_id"], update["payload"]["broker_order_id"])

    def test_child_rejects_invalid_commands_before_dispatch(self):
        epoch = uuid4().hex
        cases = (
            {"session_epoch": uuid4().hex},
            {"account_ref": "other"},
            {"version": "0.1"},
            {"payload": BUY | {"short_remark_token": "a" * 21}},
        )
        frames = []
        for index, changes in enumerate(cases, start=1):
            frame = make_frame(
                "request", ACCOUNT, epoch, index, request_id=str(index),
                name="PLACE_ORDER", payload=BUY | {"short_remark_token": TOKEN},
            )
            frames.append(encode(frame | changes))
        frames.append(encode(make_frame("request", ACCOUNT, epoch, 5, request_id="5", name="QUERY_ORDERS")))

        responses = {}
        for frame in self.exchange_frames(epoch, frames):
            self.assertEqual((frame["version"], frame["account_ref"], frame["session_epoch"]), (PROTOCOL_VERSION, ACCOUNT, epoch))
            if frame["kind"] == "response":
                responses[frame["request_id"]] = frame["payload"]
        self.assertEqual(responses["5"], {"ok": True, "result": []})
        for request_id in ("1", "2", "4"):
            self.assertIs(responses[request_id]["ok"], False)
        if "3" in responses:
            self.assertIs(responses["3"]["ok"], False)

    def test_bridge_package_does_not_import_database_modules(self):
        forbidden = {"sqlalchemy", "sqlite3", "app"}
        for path in sorted((BACKEND / "qmt_bridge").glob("*.py")):
            with self.subTest(file=path.name):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.ImportFrom):
                        modules = [node.module] if node.level == 0 else []
                    elif isinstance(node, ast.Import):
                        modules = [alias.name for alias in node.names]
                    else:
                        continue
                    self.assertFalse({module.split(".")[0] for module in modules} & forbidden)


if __name__ == "__main__":
    unittest.main()
