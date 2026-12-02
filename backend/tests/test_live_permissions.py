from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.database import create_database_engine, get_db
from app.core.runtime_guard import get_local_session_token
from app.execution import conditional_orders, order_service
from app.execution.live_risk import LIVE_RISK_LIMITS, evaluate_live_risk
from app.main import app
from app.models.entities import (
    AccountHolding, ArmedConditionalOrder, BrokerEventLog, BrokerOrder, GuardianAccount, OrderIntent,
)


BACKEND = Path(__file__).resolve().parents[1]
NOW = datetime(2025, 1, 2, 2, 0, tzinfo=UTC)
DAY = "2025-01-02"
SYMBOL = "600206"
CODE = "sh600206"
QUOTE = {
    "symbol": SYMBOL, "name": "Example equity", "as_of": NOW.isoformat(),
    "price": 10, "previous_close": 10, "change": 0, "change_pct": 0, "volume": 1000,
}
ORDER = {"symbol": SYMBOL, "name": "Example equity", "side": "BUY", "price": "10.00", "quantity": 100}


class RecordingBridge:
    mode = "simulator"
    account_ref = "permissions-test"
    session_epoch = "permissions-test-epoch"

    def __init__(self):
        self.calls = []
        self._lock = Lock()

    def request(self, operation, *, session_epoch=None, **payload):
        with self._lock:
            self.calls.append((operation, payload))
            if operation == "PLACE_ORDER":
                return {"seq": len(self.calls)}
            if operation == "CANCEL_ORDER":
                return {"accepted": True}
            raise AssertionError(f"Unexpected bridge operation {operation}")

    @property
    def submissions(self):
        return [payload for operation, payload in self.calls if operation == "PLACE_ORDER"]


class ExecutionFixture:
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.url = f"sqlite:///{(self.path / 'execution.db').as_posix()}"
        self.engine = create_database_engine(self.url)
        self.addCleanup(self.engine.dispose)
        config = Config(str(BACKEND / "alembic.ini"))
        with (
            self.engine.begin() as connection,
            patch.object(logging.getLogger("alembic.runtime.migration"), "disabled", True),
        ):
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        self.sessions = sessionmaker(self.engine, autoflush=False)
        self.bridge = RecordingBridge()
        with self.sessions.begin() as db:
            account = GuardianAccount(
                mode="QMT_SIM", name="P5 test", broker_account_ref=self.bridge.account_ref,
                cash="500000", coverage="FULL", source="BROKER_SYNC", as_of=NOW.isoformat(),
            )
            db.add(account)
            db.flush()
            self.account_id = account.id

    def add_holding(self, quantity=300, sellable=300):
        values = {
            "symbol": SYMBOL, "exchange": "SH", "name": "Example equity",
            "quantity": quantity, "sellable": sellable, "avg_cost": "10",
        }
        with self.sessions.begin() as db:
            db.add(AccountHolding(account_id=self.account_id, **values))

    def draft(self, *, quote=QUOTE, quotes=None, limits=LIVE_RISK_LIMITS, **overrides):
        with self.sessions() as db:
            intent, token, risk = order_service.create_order_intent(
                db, account_id=self.account_id, now=NOW, quote=quote, quotes=quotes, limits=limits,
                **(ORDER | overrides),
            )
            self.assertEqual(intent.status, "DRAFT")
            return intent.id, token, risk

    def confirm(self, intent_id, token, **overrides):
        args = {"now": NOW, "quote": QUOTE, "bridge_client": self.bridge} | overrides
        with self.sessions() as db:
            return order_service.confirm_order_intent(db, intent_id, token, **args).status

    def api_client(self, *, bridge=True, credential=True):
        def test_db():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        if bridge:
            self.enterContext(patch.object(order_service, "get_bridge", return_value=self.bridge))
        headers = {"X-MakeMoney-Token": get_local_session_token()} if credential else None
        client = TestClient(app, base_url="http://localhost", headers=headers)
        self.addCleanup(client.close)
        return client

    def condition_body(self, **overrides):
        return {
            "account_id": self.account_id, "symbol": SYMBOL, "name": "Example equity", "side": "SELL",
            "rule_kind": "HARD_STOP_LOSS", "quantity_cap": 100, "trigger_price": "10",
            "expires_at": (NOW + timedelta(hours=2)).isoformat(),
        } | overrides

    def read_intent(self, intent_id):
        with self.sessions() as db:
            return db.get(OrderIntent, intent_id)


class LivePermissionTests(ExecutionFixture, unittest.TestCase):
    def test_concurrent_confirm_consumes_one_token_and_sends_one_order(self):
        intent_id, token, risk = self.draft()
        self.assertTrue(risk["risk_passed"], risk)
        workers = 8
        start = Barrier(workers)

        def confirm_once(_):
            start.wait(timeout=10)
            try:
                return self.confirm(intent_id, token)
            except (PermissionError, order_service.ExecutionConflict):
                return "DENIED"

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(confirm_once, range(workers)))
        self.assertEqual(results.count("DENIED"), workers - 1, results)
        self.assertEqual(len(self.bridge.submissions), 1)
        self.assertEqual(len(self.bridge.submissions[0]["short_remark_token"]), 20)
        self.assertTrue(self.bridge.submissions[0]["short_remark_token"].isascii())
        self.assertIsNone(self.read_intent(intent_id).confirmation_token_hash)

    def test_daily_quota_race_reserves_before_dispatch(self):
        self._assert_one_capacity_winner(replace(LIVE_RISK_LIMITS, max_daily_orders=1), "daily_order_count")

    def test_daily_notional_race_reserves_before_dispatch(self):
        self._assert_one_capacity_winner(
            replace(LIVE_RISK_LIMITS, max_daily_notional=Decimal("1900")), "daily_notional",
        )

    def test_cash_race_reserves_before_dispatch(self):
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).cash = "1500"
        self._assert_one_capacity_winner(replace(
            LIVE_RISK_LIMITS, max_single_position_pct=Decimal("1"), max_total_position_pct=Decimal("1"),
        ), "available_cash")

    def _assert_one_capacity_winner(self, limits, blocking_check):
        other = QUOTE | {"symbol": "600207"}
        quotes = {CODE: QUOTE, "sh600207": other}
        drafts = []
        for quote in quotes.values():
            intent_id, token, risk = self.draft(symbol=quote["symbol"], quote=quote, quotes=quotes, limits=limits)
            self.assertTrue(risk["risk_passed"], risk)
            drafts.append((intent_id, token, quote))
        start = Barrier(2)

        def confirm_once(args):
            intent_id, token, quote = args
            start.wait(timeout=10)
            self.confirm(intent_id, token, quote=quote, quotes=quotes, limits=limits)
            return self.read_intent(intent_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm_once, drafts))
        self.assertEqual(len(self.bridge.submissions), 1, [intent.status for intent in results])
        (rejected,) = [intent for intent in results if intent.status == "BLOCKED"]
        self.assertEqual(next(check["status"] for check in rejected.risk_checks_json
                              if check["rule"] == blocking_check), "BLOCK")

    def test_manual_tampering_and_stale_revision_make_zero_broker_calls(self):
        intent_id, token, _ = self.draft()
        for overrides in (
            {"price": Decimal("10.01")}, {"quantity": 200}, {"side": "SELL"},
            {"symbol": "600207"}, {"account_id": self.account_id + 1}, {"account_revision": 77},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
                    self.confirm(intent_id, token, **overrides)
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).revision += 1
        with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
            self.confirm(intent_id, token)
        self.assertEqual(self.bridge.calls, [])

    def test_signed_draft_cannot_be_tampered_in_storage(self):
        intent_id, token, _ = self.draft()
        with self.sessions.begin() as db:
            db.get(OrderIntent, intent_id).quantity = 200
        with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
            self.confirm(intent_id, token)
        self.assertEqual(self.bridge.calls, [])

    def test_ai_agent_team_and_legacy_sources_can_only_make_drafts(self):
        for source in ("AI_PROPOSAL", "AI_AGENT", "AGENT_TEAM", "LEGACY_MONITOR", "PAPER_AUTO", "MONITOR_RULE"):
            with self.subTest(source=source):
                intent_id, token, _ = self.draft(source=source)
                self.assertIsNone(token)
                with self.assertRaises((PermissionError, order_service.ExecutionConflict)):
                    self.confirm(intent_id, "forged")
                self.assertEqual(self.read_intent(intent_id).status, "DRAFT")
        self.assertEqual(self.bridge.calls, [])

    def test_mutations_require_local_session_and_reject_untrusted_rule_terms(self):
        client = self.api_client(credential=False)
        draft = ORDER | {"account_id": self.account_id}
        for path, body in (
            ("/api/execution/intents", draft),
            ("/api/execution/intents/1/confirm", {"confirmation_token": "forged"}),
            ("/api/execution/halt", {"reason": "unauthorized"}),
            ("/api/conditions/1/arm", self.condition_body()),
        ):
            with self.subTest(path=path):
                self.assertEqual(client.post(path, json=body).status_code, 403)
        client.headers["X-MakeMoney-Token"] = get_local_session_token()
        self.add_holding()
        for changes in ({"source": "AI_PROPOSAL"}, {"side": "BUY"}, {"grant_hash": "forged"}):
            response = client.post("/api/conditions/1/arm", json=self.condition_body(**changes))
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.bridge.calls, [])

    def test_user_can_arm_revoke_and_rearm_held_sell_protection(self):
        client = self.api_client()
        self.add_holding(quantity=125, sellable=125)
        arm = conditional_orders.arm_conditional_order
        with patch.object(conditional_orders, "arm_conditional_order", side_effect=lambda *a, **kw: arm(
            *a, **kw, now=NOW,
        )):
            excessive = client.post("/api/conditions", json=self.condition_body(quantity_cap=126))
            self.assertEqual(excessive.status_code, 422, excessive.text)
            unheld = client.post("/api/conditions", json=self.condition_body(symbol="600207"))
            self.assertIn(unheld.status_code, {403, 404, 422}, unheld.text)
            created = client.post("/api/conditions", json=self.condition_body())
            self.assertEqual(created.status_code, 201, created.text)
            first = created.json()
            self.assertEqual(first["status"], "ARMED")
            self.assertEqual(len(first["grant_hash"]), 64)
            revoke = client.post(f"/api/conditions/{first['id']}/revoke")
            self.assertEqual(revoke.status_code, 200, revoke.text)
            self.assertEqual(revoke.json()["status"], "REVOKED")
            rearmed = client.post(f"/api/conditions/{first['id']}/arm", json=self.condition_body(quantity_cap=125))
            self.assertEqual(rearmed.status_code, 200, rearmed.text)
            self.assertEqual(rearmed.json()["status"], "ARMED")
            self.assertNotEqual(rearmed.json()["grant_hash"], first["grant_hash"])
        self.assertEqual(client.get("/api/conditions").json()[0]["id"], first["id"])
        self.assertEqual(self.bridge.calls, [])

    def test_forged_or_mutated_condition_grant_cannot_dispatch(self):
        self.add_holding()
        with self.assertRaises(PermissionError):
            self.draft(source="ARMED_CONDITION")
        with self.sessions() as db:
            rule = conditional_orders.arm_conditional_order(
                db, **self.condition_body(
                    expires_at=NOW + timedelta(hours=2), armed_by="operator",
                ), now=NOW - timedelta(seconds=15),
            )
            condition_id = rule.id
        with self.sessions.begin() as db:
            rule = db.get(ArmedConditionalOrder, condition_id)
            rule.last_evaluated_at = NOW.replace(tzinfo=None)
            rule.last_price = "10"
            rule.quantity_cap += 100
        with self.sessions() as db:
            with self.assertRaises(PermissionError):
                order_service.dispatch_armed_condition(
                    db, condition_id, quote=QUOTE, now=NOW, bridge_client=self.bridge,
                )
        self.assertEqual(self.bridge.calls, [])

    def test_token_is_only_returned_on_creation_and_confirm_rejects_tampering(self):
        client = self.api_client()
        create = order_service.create_order_intent
        confirm = order_service.confirm_order_intent
        with (
            patch.object(order_service, "create_order_intent", side_effect=lambda *a, **kw: create(
                *a, **kw, now=NOW, quote=QUOTE,
            )),
            patch.object(order_service, "confirm_order_intent", side_effect=lambda *a, **kw: confirm(
                *a, **kw, now=NOW, quote=QUOTE,
            )),
        ):
            response = client.post("/api/execution/intents", json=ORDER | {"account_id": self.account_id})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            body = response.json()
            self.assertTrue(body["risk"]["risk_passed"], body["risk"])
            self.assertNotIn("confirmation_token_hash", body)
            token = body["confirmation_token"]
            row = self.read_intent(body["id"])
            self.assertIsNotNone(row.confirmation_token_hash)
            self.assertNotEqual(row.confirmation_token_hash, token)
            rows = client.get("/api/execution/intents").json()
            self.assertNotIn("confirmation_token", rows[0])
            self.assertNotIn("confirmation_token_hash", rows[0])
            confirm_path = f"/api/execution/intents/{body['id']}/confirm"
            invalid = client.post(confirm_path, json={"confirmation_token": token, "quantity": 200})
            self.assertIn(invalid.status_code, {403, 409}, invalid.text)
            self.assertEqual(self.bridge.calls, [])
            valid = client.post(confirm_path, json={"confirmation_token": token})
            self.assertEqual(valid.status_code, 200, valid.text)
            repeated = client.post(confirm_path, json={"confirmation_token": token})
            self.assertIn(repeated.status_code, {403, 409}, repeated.text)
            self.assertEqual(len(self.bridge.submissions), 1)

    def test_active_phone_order_and_real_sellable_quantity_are_enforced(self):
        self.add_holding(quantity=300, sellable=220)
        with self.sessions.begin() as db:
            db.add(BrokerOrder(
                account_id=self.account_id, broker_trading_day=DAY, exchange="SH", symbol=SYMBOL,
                broker_order_id="phone-1", side="SELL", quantity=80, price="10",
                filled_quantity=0, remaining_quantity=80, status="ACKNOWLEDGED", source="EXTERNAL",
            ))
            db.add(BrokerEventLog(
                account_id=self.account_id, session_epoch="execution-snapshot", name="EXECUTION_SNAPSHOT",
                broker_trading_day=DAY, ts=NOW.isoformat(), payload={"orders": [[DAY, "SH", "phone-1", 80]]},
            ))
        self.assertTrue(self._risk(side="SELL", quantity=200)["risk_passed"])
        self.assertFalse(self._risk(side="SELL", quantity=300)["risk_passed"])
        with self.sessions.begin() as db:
            db.add(BrokerOrder(
                account_id=self.account_id, broker_trading_day=DAY, exchange="SH", symbol=SYMBOL,
                broker_order_id="phone-2", side="SELL", quantity=40, price="10",
                filled_quantity=0, remaining_quantity=40, status="ACKNOWLEDGED", source="EXTERNAL",
            ))
        self.assertFalse(self._risk(side="SELL", quantity=200)["risk_passed"])

    def _risk(self, *, quote=QUOTE, now=NOW, limits=LIVE_RISK_LIMITS, **overrides):
        intent = OrderIntent(account_id=self.account_id, **(ORDER | overrides))
        with self.sessions() as db:
            return evaluate_live_risk(db, intent, quote=quote, now=now, limits=limits)

    def test_buy_lot_and_sell_odd_lot_full_close(self):
        self.add_holding(quantity=125, sellable=125)
        self.assertFalse(self._risk(quantity=125)["risk_passed"])
        self.assertFalse(self._risk(side="SELL", quantity=25)["risk_passed"])
        self.assertTrue(self._risk(side="SELL", quantity=125)["risk_passed"])

    def test_cash_must_cover_fees_and_order_must_fit_notional_cap(self):
        limits = replace(
            LIVE_RISK_LIMITS, max_single_position_pct=Decimal("1"), max_total_position_pct=Decimal("1"),
            max_order_notional=Decimal("999"),
        )
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).cash = "1004.99"
        risk = self._risk(limits=limits)
        checks = {check["rule"]: check["status"] for check in risk["checks"]}
        self.assertEqual(checks["available_cash"], "BLOCK", risk)
        self.assertEqual(checks["per_order_notional"], "BLOCK", risk)

    def test_buy_only_caps_and_drawdown_do_not_prevent_valid_reduction(self):
        self.add_holding(quantity=1000, sellable=1000)
        limits = replace(
            LIVE_RISK_LIMITS, max_total_position_pct=Decimal(".01"), max_single_position_pct=Decimal(".01"),
            max_daily_drawdown_pct=Decimal(".001"),
        )
        quote = QUOTE | {"price": 9, "change": -1, "change_pct": -10}
        with self.sessions.begin() as db:
            db.get(GuardianAccount, self.account_id).cash = "2000"
        purchase = self._risk(price="9", quote=quote, limits=limits)
        checks = {check["rule"]: check["status"] for check in purchase["checks"]}
        for limit in ("single_position", "total_position", "daily_drawdown"):
            self.assertEqual(checks[limit], "BLOCK", purchase)
        reduction = self._risk(side="SELL", price="9", quote=quote, limits=limits)
        self.assertTrue(reduction["risk_passed"], reduction)

    def test_trading_time_halt_and_stale_price_block(self):
        for quote, now in (
            (QUOTE, NOW + timedelta(hours=2)),
            (QUOTE, NOW + timedelta(minutes=1)),
            (QUOTE | {"halted": True, "volume": 0}, NOW),
        ):
            with self.subTest(quote=quote, now=now):
                self.assertFalse(self._risk(quote=quote, now=now)["risk_passed"])

    def test_price_limit_by_board_and_st_status(self):
        for symbol, name, cap in (
            ("600206", "Example equity", "11.00"),
            ("300750", "Example equity", "12.00"),
            ("688001", "Example equity", "12.00"),
            ("830001", "Example equity", "13.00"),
            ("600206", "*ST Example equity", "10.50"),
        ):
            with self.subTest(symbol=symbol, name=name):
                quote = QUOTE | {"name": name, "symbol": symbol, "price": cap, "change": str(Decimal(cap) - 10)}
                inside = self._risk(symbol=symbol, name=name, price=cap, quote=quote)
                self.assertTrue(inside["risk_passed"], inside)
                outside = self._risk(symbol=symbol, name=name, price=str(Decimal(cap) + Decimal(".01")), quote=quote)
                self.assertFalse(outside["risk_passed"], outside)
