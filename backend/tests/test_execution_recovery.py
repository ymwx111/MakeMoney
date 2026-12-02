from __future__ import annotations

import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app import main
from app.core.database import create_database_engine
from app.core.runtime_guard import SingleInstanceLock
from app.execution import conditional_orders, order_service
from app.execution.bridge_client import BridgeUnavailable, QmtBridgeClient
from app.execution.reconcile import BrokerReconciler
from app.models.entities import (
    AccountState, ArmedConditionalOrder, BrokerOrder, GuardianAccount, MonitorRule, OrderIntent, TradeOrder,
)
from app.scheduler import jobs, monitor
from qmt_bridge.protocol import ProtocolError
from tests.test_live_permissions import BACKEND, CODE, DAY, NOW, QUOTE, SYMBOL, ExecutionFixture


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.replace(tzinfo=None) if tz is None else NOW.astimezone(tz)


class ExecutionRecoveryTests(ExecutionFixture, unittest.TestCase):
    def _restart_database(self):
        self.engine.dispose()
        self.engine = create_database_engine(self.url)
        self.addCleanup(self.engine.dispose)
        self.sessions = sessionmaker(self.engine, autoflush=False)
        with self.sessions() as db:
            return order_service.recover_pending_intents(db)

    def _crash_worker(self, intent_id, token, *, after_send):
        worker = """
import os
import sys
from unittest.mock import patch
from sqlalchemy.orm import Session
from app.core.database import create_database_engine
from app.execution import order_service
from app.execution.bridge_client import QmtBridgeClient
from tests.test_execution_recovery import FixedDatetime
from tests.test_live_permissions import NOW, QUOTE, RecordingBridge

url, intent_id, token, account_ref, sim_path, phase = sys.argv[1:]
if phase == "after":
    bridge = QmtBridgeClient("simulator", account_ref, state_file=sim_path).start()
    request = bridge.request

    def crash_on_receipt(operation, **payload):
        result = request(operation, **payload)
        if operation == "PLACE_ORDER":
            os._exit(73)
        return result

    bridge.request = crash_on_receipt
else:
    bridge = RecordingBridge()
    order_service._dispatch_reserved = lambda *args, **kwargs: os._exit(73)

with Session(create_database_engine(url), autoflush=False) as db, patch("app.execution.reconcile.datetime", FixedDatetime):
    order_service.confirm_order_intent(db, int(intent_id), token, now=NOW, quote=QUOTE, bridge_client=bridge)
"""
        completed = subprocess.run(
            [
                sys.executable, "-c", worker, self.url, str(intent_id), token, self.bridge.account_ref,
                str(self.path / "sim.json"), "after" if after_send else "before",
            ],
            cwd=BACKEND, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(completed.returncode, 73, completed.stderr)

    def test_crash_after_reservation_releases_only_provably_unsent_order(self):
        intent_id, token, _ = self.draft()
        self._crash_worker(intent_id, token, after_send=False)
        row = self.read_intent(intent_id)
        self.assertEqual(row.status, "RESERVED")
        self.assertGreater(float(row.reserved_cash), 0)
        self.assertEqual(self.bridge.calls, [])
        with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
            self.confirm(intent_id, token)

        self.engine.dispose()
        restored = create_database_engine(self.url)
        self.addCleanup(restored.dispose)
        self.sessions = sessionmaker(restored, autoflush=False)
        with (
            patch.object(main, "SingleInstanceLock", return_value=SingleInstanceLock(self.path / "app.lock")),
            patch.object(main, "SessionLocal", self.sessions),
            patch.object(main, "bootstrap_database"),
            patch.object(main, "start_scheduler"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            self.assertEqual(client.get("/health").status_code, 200)
        row = self.read_intent(intent_id)
        self.assertEqual((row.status, row.reserved_cash), ("BLOCKED", "0"))
        replacement_id, replacement_token, _ = self.draft()
        self.confirm(replacement_id, replacement_token)
        self.assertEqual(len(self.bridge.submissions), 1)

    def test_crash_after_bridge_send_is_unknown_until_real_broker_reconciliation(self):
        intent_id, token, _ = self.draft()
        self._crash_worker(intent_id, token, after_send=True)
        self.assertEqual(self.read_intent(intent_id).status, "DISPATCHING")
        bridge = self.enterContext(QmtBridgeClient(
            "simulator", self.bridge.account_ref, state_file=self.path / "sim.json",
        ))
        (broker_order,) = bridge.request("QUERY_ORDERS")
        broker_order_id = broker_order["broker_order_id"]
        self.assertEqual(self._restart_database(), {"released": 0, "unknown": 1})

        conflicting_id, conflicting_token, risk = self.draft()
        self.assertFalse(risk["risk_passed"])
        self.assertEqual(self.confirm(conflicting_id, conflicting_token), "BLOCKED")
        self.assertEqual(self.bridge.submissions, [])
        client = self.api_client()
        rows = client.get("/api/execution/intents").json()
        self.assertEqual((rows[0]["id"], rows[0]["status"]), (intent_id, "UNKNOWN"))
        status = client.get(f"/api/execution/status?account_id={self.account_id}").json()
        self.assertEqual(status["unresolved_unknown_count"], 1)

        reconcile = BrokerReconciler(bridge, self.sessions, self.account_id)
        self.assertTrue(reconcile.sync())
        row = self.read_intent(intent_id)
        self.assertEqual((row.status, row.broker_order_id), ("ACKNOWLEDGED", broker_order_id))
        bridge.request("SIM_FILL", broker_order_id=broker_order_id, quantity=40)
        self.assertTrue(reconcile.sync())
        self.assertEqual(self.read_intent(intent_id).status, "PART_FILLED")
        bridge.request("SIM_FILL", broker_order_id=broker_order_id, quantity=60)
        self.assertTrue(reconcile.sync())
        row = self.read_intent(intent_id)
        self.assertEqual((row.status, row.reserved_cash), ("FILLED", "0"))
        self.assertEqual(len(bridge.request("QUERY_ORDERS")), 1)
        self.assertEqual(client.get("/api/execution/status").json()["unresolved_unknown_count"], 0)

    def test_bridge_unavailable_and_timeout_are_unknown_and_never_retried(self):
        for failure, symbol, code in (
            (BridgeUnavailable("receipt lost"), SYMBOL, CODE),
            (TimeoutError("timed out"), "600207", "sh600207"),
        ):
            with self.subTest(failure=failure):
                quote = QUOTE | {"symbol": symbol}
                quotes = {CODE: QUOTE, code: quote}
                intent_id, token, _ = self.draft(symbol=symbol, quote=quote, quotes=quotes)
                with patch.object(self.bridge, "request", side_effect=failure) as request:
                    self.assertEqual(self.confirm(intent_id, token, quote=quote, quotes=quotes), "UNKNOWN")
                    request.assert_called_once()
                    self.assertEqual(request.call_args.args, ("PLACE_ORDER",))
                row = self.read_intent(intent_id)
                self.assertGreater(float(row.reserved_cash), 0)
                self.assertIn(str(failure), row.error_message)
                retry_id, retry_token, risk = self.draft(symbol=symbol, quote=quote, quotes=quotes)
                self.assertFalse(risk["risk_passed"])
                self.assertEqual(self.confirm(retry_id, retry_token, quote=quote, quotes=quotes), "BLOCKED")
        self.assertEqual(self.bridge.calls, [])
        client = self.api_client()
        self.assertEqual(client.get("/api/execution/status").json()["unresolved_unknown_count"], 2)

    def test_halt_survives_restart_and_cancel_requires_a_separate_confirmation(self):
        intent_id, token, _ = self.draft()
        with self.sessions.begin() as db:
            db.add(BrokerOrder(
                account_id=self.account_id, broker_trading_day=DAY, exchange="SH", symbol=SYMBOL,
                side="BUY", price="10", quantity=100, filled_quantity=0, remaining_quantity=100,
                status="ACKNOWLEDGED", source="EXTERNAL", broker_order_id="phone-42",
            ))
        client = self.api_client()
        halted = client.post("/api/execution/halt", json={"reason": "operator pause"})
        self.assertEqual(halted.status_code, 200, halted.text)
        self.assertTrue(halted.json()["is_halted"])
        self.assertEqual(self.bridge.calls, [])
        self.assertEqual(self._restart_database(), {"released": 0, "unknown": 0})
        status_url = f"/api/execution/status?account_id={self.account_id}"
        self.assertTrue(client.get(status_url).json()["is_halted"])
        with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
            self.confirm(intent_id, token)
        _, _, risk_while_halted = self.draft()
        self.assertFalse(risk_while_halted["risk_passed"])
        cancel_url = "/api/execution/cancel-open-orders"
        cancellation = {"account_id": self.account_id, "confirm_cancel": False}
        self.assertEqual(client.post(cancel_url, json=cancellation).status_code, 403)
        self.assertEqual(self.bridge.calls, [])
        canceled = client.post(cancel_url, json=cancellation | {"confirm_cancel": True})
        self.assertEqual(canceled.status_code, 200, canceled.text)
        self.assertEqual(canceled.json()["requested"], ["phone-42"])
        self.assertEqual(self.bridge.calls, [("CANCEL_ORDER", {"broker_order_id": "phone-42"})])
        resumed = client.post("/api/execution/halt/resume", json={"resumed_by": "operator"})
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertFalse(client.get(status_url).json()["is_halted"])
        self.assertIsNotNone(resumed.json()["resumed_at"])
        self.assertEqual(resumed.json()["resumed_by"], "operator")

    def test_account_and_global_halt_scopes_are_independent(self):
        with self.sessions.begin() as db:
            other = GuardianAccount(mode="QMT_SIM", name="Other account", broker_account_ref="other")
            db.add(other)
            db.flush()
            other_id = other.id
        client = self.api_client()

        def halted(account_id):
            return client.get(f"/api/execution/status?account_id={account_id}").json()["is_halted"]

        original = {"account_id": self.account_id}
        self.assertEqual(client.post("/api/execution/halt", json=original | {"reason": "one"}).status_code, 200)
        self.assertTrue(halted(self.account_id))
        self.assertFalse(halted(other_id))
        self.assertEqual(client.post("/api/execution/halt", json={"reason": "all"}).status_code, 200)
        self.assertTrue(halted(other_id))
        self.assertEqual(client.post("/api/execution/halt/resume", json={}).status_code, 200)
        self.assertTrue(halted(self.account_id))
        self.assertFalse(halted(other_id))

    def test_halt_between_reservation_and_dispatch_clears_the_grant(self):
        intent_id, token, _ = self.draft()
        dispatch = order_service._dispatch_reserved

        def halt_after_reservation(*args, **kwargs):
            self.assertEqual(self.read_intent(intent_id).status, "RESERVED")
            with self.sessions() as db:
                order_service.activate_halt(db, self.account_id, "operator pause", "operator")
            return dispatch(*args, **kwargs)

        with patch.object(order_service, "_dispatch_reserved", side_effect=halt_after_reservation):
            try:
                self.confirm(intent_id, token)
            except order_service.ExecutionConflict:
                pass
        intent = self.read_intent(intent_id)
        self.assertEqual((intent.status, intent.reserved_cash, intent.confirmation_token_hash), ("BLOCKED", "0", None))
        self.assertEqual(self.bridge.calls, [])

    def test_halt_fences_retired_bridge_epoch_and_preserves_open_broker_orders(self):
        bridge = self.enterContext(QmtBridgeClient(
            "simulator", self.bridge.account_ref, state_file=self.path / "sim.json", heartbeat_interval=0.1,
        ))
        terms = {"exchange": "SH", "symbol": SYMBOL, "side": "BUY", "quantity": 100, "price": "10.00"}
        bridge.request("PLACE_ORDER", **terms, short_remark_token="already-open")
        epoch = bridge.session_epoch
        self.assertIsNotNone(epoch)

        client = self.api_client(bridge=False)
        response = client.post("/api/execution/halt", json={"account_id": self.account_id, "reason": "operator pause"})
        self.assertEqual(response.status_code, 200, response.text)
        with self.assertRaises((BridgeUnavailable, ProtocolError)):
            bridge.request("PLACE_ORDER", **terms, short_remark_token="stale-generation", session_epoch=epoch)

        snapshot = bridge.request("SNAPSHOT")
        self.assertNotEqual(bridge.session_epoch, epoch)
        (open_order,) = snapshot["orders"]
        self.assertEqual((open_order["short_remark_token"], open_order["status"]), ("already-open", "ACKNOWLEDGED"))

    def test_resume_with_unresolved_orders_requires_explicit_acknowledgement(self):
        intent_id, token, _ = self.draft()
        with patch.object(self.bridge, "request", side_effect=BridgeUnavailable("no receipt")):
            self.assertEqual(self.confirm(intent_id, token), "UNKNOWN")
        client = self.api_client()
        scope = {"account_id": self.account_id}
        halt = client.post("/api/execution/halt", json=scope | {"reason": "missing receipt"})
        self.assertEqual(halt.status_code, 200, halt.text)
        url = "/api/execution/halt/resume"
        self.assertEqual(client.post(url, json=scope).status_code, 409)
        acknowledged = client.post(url, json=scope | {"acknowledge_unresolved": True})
        self.assertEqual(acknowledged.status_code, 200, acknowledged.text)
        self.assertFalse(acknowledged.json()["is_halted"])
        retry_id, retry_token, _ = self.draft()
        self.assertEqual(self.confirm(retry_id, retry_token), "BLOCKED")
        self.assertEqual(self.bridge.calls, [])

    def arm(self, **overrides):
        args = self.condition_body(
            expires_at=NOW + timedelta(hours=2), armed_by="operator", **overrides,
        )
        with self.sessions() as db:
            return conditional_orders.arm_conditional_order(db, **args, now=NOW - timedelta(seconds=15)).id

    def read_rule(self, rule_id):
        with self.sessions() as db:
            return db.get(ArmedConditionalOrder, rule_id)

    def evaluate(self, *, now=NOW, last_tick_at=None, price=10, as_of=None, split_symbols=None, halted=False):
        quote = QUOTE | {
            "price": price, "change": price - 10, "as_of": (as_of or now).isoformat(),
            "halted": halted,
        }
        with self.sessions() as db:
            return conditional_orders.evaluate_armed_conditions(
                db, {CODE: quote}, now, last_tick_at=last_tick_at, bridge_client=self.bridge, split_symbols=split_symbols,
            )

    def test_sleep_skips_missed_stop_and_pauses_trailing_then_accepts_a_new_tick(self):
        self.add_holding()
        hard = self.arm(trigger_price="9.50")
        trail = self.arm(rule_kind="TRAILING_TAKE_PROFIT", trigger_price=None, trailing_pct="5")
        self.evaluate()
        self.assertEqual(self.read_rule(trail).high_watermark, "10")

        wake = NOW + timedelta(seconds=120)
        result = self.evaluate(now=wake, price=9, last_tick_at=NOW, as_of=NOW + timedelta(seconds=15))
        self.assertTrue(result["coverage_gap"])
        self.assertEqual(self.read_rule(hard).status, "ARMED")
        paused = self.read_rule(trail)
        self.assertEqual((paused.status, paused.pause_reason, paused.high_watermark), ("PAUSED", "SLEEP_GAP", "10"))
        self.assertEqual(len(result["alerts"]), 2)
        self.evaluate(now=wake, price=9, last_tick_at=wake)
        self.assertEqual(self.bridge.calls, [])
        fresh_tick = wake + timedelta(seconds=15)
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).as_of = fresh_tick.isoformat()
        self.evaluate(now=fresh_tick, price=9, last_tick_at=wake)
        self.assertEqual(self.read_rule(hard).status, "TRIGGERED")
        (submission,) = self.bridge.submissions
        self.assertEqual((submission["side"], submission["quantity"]), ("SELL", 100))

    def test_split_stale_quote_and_abnormal_gap_pause_trailing_watermark(self):
        self.add_holding()
        trail = self.arm(rule_kind="TRAILING_TAKE_PROFIT", trigger_price=None, trailing_pct="5")
        cases = (
            ({"price": 9.1}, "ABNORMAL_GAP"),
            ({"price": 10, "split_symbols": {CODE}}, "CORPORATE_ACTION"),
            ({"price": 9, "as_of": NOW - timedelta(minutes=1)}, "STALE_QUOTE"),
            ({"price": 10.5, "halted": True}, "STALE_QUOTE"),
        )
        for index, (changes, reason) in enumerate(cases):
            with self.subTest(reason=reason):
                tick = NOW + timedelta(seconds=30 * index)
                self.evaluate(now=tick)
                result = self.evaluate(now=tick + timedelta(seconds=15), last_tick_at=tick, **changes)
                rule = self.read_rule(trail)
                self.assertEqual((rule.status, rule.pause_reason, rule.high_watermark), ("PAUSED", reason, "10"))
                self.assertEqual(len(result["alerts"]), 1)
                with self.sessions() as db:
                    conditional_orders.resume_conditional_order(db, trail, now=tick + timedelta(seconds=16))
                self.assertIsNone(self.read_rule(trail).high_watermark)
        self.assertEqual(self.bridge.calls, [])

    def test_monitor_counts_missed_trading_time_across_lunch_break(self):
        self.add_holding()
        with self.sessions() as db:
            rule = conditional_orders.arm_conditional_order(
                db, account_id=self.account_id, symbol=SYMBOL, rule_kind="TRAILING_TAKE_PROFIT",
                side="SELL", quantity_cap=100,
                expires_at=NOW + timedelta(hours=4), armed_by="operator", trailing_pct="5", now=NOW,
            )
            rule_id = rule.id
        morning = NOW + timedelta(hours=1, minutes=28)
        self.evaluate(now=morning, last_tick_at=morning - timedelta(seconds=15))
        wake = NOW + timedelta(hours=3, seconds=15)
        result = self.evaluate(now=wake, price=9.5, last_tick_at=morning)
        self.assertTrue(result["coverage_gap"])
        self.assertEqual(self.read_rule(rule_id).pause_reason, "SLEEP_GAP")
        self.assertEqual(self.bridge.calls, [])

    def test_trailing_high_watermark_increases_and_a_fresh_pullback_sells(self):
        self.add_holding()
        trail = self.arm(rule_kind="TRAILING_TAKE_PROFIT", trigger_price=None, trailing_pct="5")
        for i, price in enumerate((10, 10.5, 10.4, 9.95)):
            self.evaluate(now=NOW + timedelta(seconds=15 * i), price=price)
        rule = self.read_rule(trail)
        self.assertEqual((rule.high_watermark, rule.status), ("10.5", "TRIGGERED"))
        self.assertEqual(len(self.bridge.submissions), 1)

    def test_manual_track_condition_is_alert_only(self):
        self.add_holding()
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).mode = "MANUAL_TRACK"
        rule_id = self.arm()
        result = self.evaluate()
        self.assertEqual(self.read_rule(rule_id).status, "TRIGGERED")
        self.assertEqual(len(result["alerts"]), 1)
        self.assertEqual(self.bridge.calls, [])
        with self.sessions() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(OrderIntent)), 0)

    def test_timer_and_manual_scan_dispatch_one_armed_sell(self):
        self.add_holding()
        rule_id = self.arm()
        client = self.api_client()
        start = Barrier(2)

        def timer():
            start.wait(timeout=10)
            jobs._monitor_job_wrapper()

        def manual():
            start.wait(timeout=10)
            response = client.post("/api/monitor/scan-now")
            self.assertEqual(response.status_code, 200, response.text)

        with (
            patch.object(monitor, "datetime", FixedDatetime),
            patch.object(monitor, "last_scan_at", None),
            patch.object(monitor, "fetch_tencent_quotes", return_value={CODE: QUOTE}),
            patch.object(monitor, "send_webhook_notification"),
            patch.object(jobs, "SessionLocal", self.sessions),
            patch.object(jobs, "get_runtime_settings", return_value={"monitor_enabled": True}),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            tasks = [pool.submit(timer), pool.submit(manual)]
            for task in tasks:
                task.result(timeout=15)

        self.assertEqual(self.read_rule(rule_id).status, "TRIGGERED")
        self.assertEqual(len(self.bridge.submissions), 1)
        with self.sessions() as db:
            (intent,) = list(db.scalars(select(OrderIntent)))
            self.assertEqual((intent.source, intent.side, intent.condition_id), ("ARMED_CONDITION", "SELL", rule_id))

    def test_legacy_paper_auto_scan_uses_only_paper_ledger(self):
        with self.sessions.begin() as db:
            db.add(AccountState(id=1, cash=500_000))
            db.add(MonitorRule(
                symbol=SYMBOL, name="Example equity", rule_type="PRICE_BELOW", threshold=10,
                action_side="BUY", quantity=100, execution_mode="PAPER_AUTO",
            ))
        with (
            patch.object(order_service, "get_bridge", return_value=self.bridge),
            patch.object(monitor, "fetch_tencent_quotes", return_value={CODE: QUOTE}),
            patch.object(monitor, "send_webhook_notification"),
            self.sessions() as db,
        ):
            result = monitor.scan_monitor_rules(db, force=True)
            self.assertEqual(result["triggered_rules"], 1)
            self.assertEqual(db.scalar(select(func.count()).select_from(TradeOrder)), 1)
            self.assertEqual(db.scalar(select(func.count()).select_from(OrderIntent)), 0)
            self.assertEqual(db.scalar(select(func.count()).select_from(BrokerOrder)), 0)
        self.assertEqual(self.bridge.calls, [])
