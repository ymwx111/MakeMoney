from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import monitor_routes
from app.core.database import Base, get_db
from app.main import app
from app.models.entities import (
    AccountState,
    AppSetting,
    MonitorAlert,
    MonitorRule,
    Position,
    TradeOrder,
    TradeProposal,
    WatchlistItem,
)
from app.scheduler import jobs, monitor
from app.team import orchestrator

SYMBOL = "600206"
CODE = "sh600206"
QUOTE = {"name": "有研新材", "price": 42.0, "change_pct": -4.0}
PREFIX = "/api/monitor"


class MonitorEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, autoflush=False)
        with self.sessions.begin() as db:
            db.add(AccountState(id=1, cash=500_000))

        def test_db():
            with self.sessions() as db:
                yield db

        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.quotes = self.enterContext(patch.object(monitor, "fetch_tencent_quotes", return_value={CODE: QUOTE}))
        self.stock_info = self.enterContext(patch.object(monitor_routes.market_data, "get_stock_info", return_value=QUOTE))
        self.webhook = self.enterContext(patch.object(monitor, "send_webhook_notification"))

    def create_rule(self, **changes) -> dict:
        response = self.client.post(f"{PREFIX}/rules", json={
            "symbol": SYMBOL, "rule_type": "PRICE_BELOW", "threshold": 42, "action_side": "BUY", **changes,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def scan(self, force: bool = True) -> dict:
        with self.sessions() as db:
            return monitor.scan_monitor_rules(db, force=force)

    def test_trading_time_uses_shanghai_weekday_and_inclusive_minutes(self):
        for hour, minute, expected in (
            (9, 29, False), (9, 30, True), (11, 30, True), (11, 31, False),
            (12, 59, False), (13, 0, True), (15, 0, True), (15, 1, False),
        ):
            with self.subTest(hour=hour, minute=minute):
                self.assertEqual(monitor.is_ashare_trading_time(datetime(2026, 6, 1, hour, minute)), expected)
        self.assertTrue(monitor.is_ashare_trading_time(datetime(2026, 6, 1, 1, 30, tzinfo=UTC)))
        self.assertFalse(monitor.is_ashare_trading_time(datetime(2026, 6, 6, 10)))

    def test_scheduler_registers_monitor_and_gates_automatic_scans(self):
        with patch.object(jobs, "scheduler") as scheduler:
            scheduler.running = False
            jobs.start_scheduler()
        args, kwargs = scheduler.add_job.call_args_list[1]
        self.assertEqual((kwargs["id"], kwargs["trigger"], kwargs["seconds"]), ("intraday_monitor", "interval", 15))
        scheduler.start.assert_called_once()
        self.create_rule(action_side="ALERT")
        with patch.object(monitor, "is_ashare_trading_time", return_value=False):
            with patch.object(jobs, "SessionLocal", self.sessions):
                args[0]()
            self.assertEqual(self.scan(force=False), {"skipped": True, "reason": "非A股交易时段"})
            self.quotes.assert_not_called()
            response = self.client.post(f"{PREFIX}/scan-now")
        self.assertEqual(response.json()["triggered_rules"], 1)
        self.quotes.assert_called_once_with([CODE])

    def test_rule_crud_pause_resume_and_live_quote_batch(self):
        first = self.create_rule(symbol="SH.600206")
        second = self.create_rule(rule_type="CHANGE_PCT_BELOW", threshold=-5, action_side="ALERT")
        self.assertEqual((first["symbol"], first["name"], first["quantity"]), (SYMBOL, QUOTE["name"], 100))
        self.assertTrue(first["created_at"].endswith("Z"))
        self.stock_info.assert_called_with(SYMBOL)
        url = f"{PREFIX}/rules/{first['id']}"
        response = self.client.patch(url, json={
            "status": "PAUSED", "threshold": 40, "quantity": 200,
            "execution_mode": "PAPER_AUTO", "one_shot": False, "note": "测试",
        })
        self.assertEqual(response.status_code, 200, response.text)
        patched = response.json()
        self.assertEqual((patched["status"], patched["threshold"], patched["quantity"]), ("PAUSED", 40, 200))
        self.assertEqual((patched["execution_mode"], patched["one_shot"], patched["note"]), ("PAPER_AUTO", False, "测试"))
        self.assertEqual(self.client.get(f"{PREFIX}/status").json()["active_rules_count"], 1)
        with patch.object(monitor_routes, "fetch_tencent_quotes", return_value={CODE: QUOTE}) as fetch:
            by_id = {row["id"]: row for row in self.client.get(f"{PREFIX}/rules").json()}
        fetch.assert_called_once_with([CODE])
        self.assertEqual(by_id[first["id"]]["current_price"], 42.0)
        self.assertEqual(by_id[first["id"]]["distance_pct"], -4.76)
        self.assertEqual(by_id[second["id"]]["current_change_pct"], -4.0)
        self.assertEqual(by_id[second["id"]]["distance_pct"], -1.0)
        self.assertEqual(self.client.patch(url, json={"status": "ACTIVE"}).json()["status"], "ACTIVE")
        self.assertEqual(self.client.delete(url).json(), {"ok": True})
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.client.patch(url, json={"status": "PAUSED"}).status_code, 404)

    def test_rule_validation(self):
        new_rule = {"symbol": SYMBOL, "rule_type": "PRICE_BELOW", "threshold": 42, "action_side": "SELL"}
        for invalid in (
            {"symbol": "unknown"}, {"rule_type": "BAD"}, {"action_side": "BAD"},
            {"execution_mode": "REAL"}, {"quantity": 99}, {"quantity": 100.5},
            {"threshold": "nan"}, {"cooldown_minutes": -1}, {"quantity": 2**63},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.post(f"{PREFIX}/rules", json={**new_rule, **invalid})
                self.assertEqual(response.status_code, 422, response.text)
        rule = self.create_rule()
        for invalid in ({"quantity": 99}, {"status": "TRIGGERED"}, {"threshold": None}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.patch(f"{PREFIX}/rules/{rule['id']}", json=invalid).status_code, 422)

    def test_price_and_percent_conditions_are_inclusive_and_skip_missing_quotes(self):
        cases = (
            ("PRICE_BELOW", 42, True), ("PRICE_BELOW", 41, False),
            ("PRICE_ABOVE", 42, True), ("PRICE_ABOVE", 43, False),
            ("CHANGE_PCT_BELOW", -4, True), ("CHANGE_PCT_BELOW", -5, False),
            ("CHANGE_PCT_ABOVE", -4, True), ("CHANGE_PCT_ABOVE", -3, False),
        )
        expected_ids = {
            self.create_rule(rule_type=kind, threshold=threshold, action_side="ALERT")["id"]: expected
            for kind, threshold, expected in cases
        }
        missing = self.create_rule(symbol="000001", action_side="ALERT")
        zero = self.create_rule(symbol="000002", action_side="ALERT")
        paused = self.create_rule(action_side="ALERT")
        self.client.patch(f"{PREFIX}/rules/{paused['id']}", json={"status": "PAUSED"})
        self.quotes.return_value = {CODE: QUOTE, "sz000002": {**QUOTE, "price": 0.0}}
        self.assertEqual(self.scan(), {
            "skipped": False, "checked_rules": 10, "triggered_rules": 4, "anomalies": 0, "quotes_fetched": 2,
        })
        self.quotes.assert_called_once_with([CODE, "sz000001", "sz000002"])
        with self.sessions() as db:
            for rule_id, expected in {**expected_ids, missing["id"]: False, zero["id"]: False}.items():
                row = db.get(MonitorRule, rule_id)
                self.assertEqual(row.trigger_count, int(expected))
                self.assertEqual(row.status, "TRIGGERED" if expected else "ACTIVE")
            self.assertEqual(db.query(TradeProposal).count(), 0)
            self.assertEqual(db.query(MonitorAlert).filter_by(alert_type="RULE_PROPOSAL", severity="INFO").count(), 4)
        self.assertEqual(self.webhook.call_count, 4)

    def test_notify_only_records_passed_and_blocked_pending_proposals(self):
        self.create_rule()
        self.create_rule(action_side="SELL")
        self.assertEqual(self.scan()["triggered_rules"], 2)
        with self.sessions() as db:
            proposals = {row.side: row for row in db.scalars(select(TradeProposal))}
            self.assertEqual(set(proposals), {"BUY", "SELL"})
            for proposal in proposals.values():
                self.assertEqual((proposal.source, proposal.status, proposal.suggested_price), ("MONITOR_RULE", "PENDING", 42))
            self.assertTrue(proposals["BUY"].risk_passed)
            self.assertFalse(proposals["SELL"].risk_passed)
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual({(row.alert_type, row.severity) for row in db.scalars(select(MonitorAlert))},
                             {("RULE_PROPOSAL", "INFO"), ("RULE_PROPOSAL", "WARN")})

    def test_paper_auto_uses_gateway_and_blocks_t1_and_invalid_lots(self):
        buy = self.create_rule(execution_mode="PAPER_AUTO", note="测试成交")
        self.create_rule(execution_mode="PAPER_AUTO", action_side="SELL")
        self.create_rule(execution_mode="PAPER_AUTO", quantity=150)
        with patch.object(monitor.paper_broker, "execute_order", wraps=monitor.paper_broker.execute_order) as execute:
            self.assertEqual(self.scan()["triggered_rules"], 3)
        execute.assert_called_once()
        with self.sessions() as db:
            order = db.scalars(select(TradeOrder)).one()
            self.assertEqual((order.symbol, order.side, order.quantity, order.fill_price), (SYMBOL, "BUY", 100, 42))
            self.assertEqual(order.note, "条件单自动执行: 测试成交")
            self.assertEqual(db.scalars(select(Position)).one().available_quantity, 0)
            self.assertEqual(db.get(AccountState, 1).cash, 495_795)
            self.assertEqual(db.get(MonitorRule, buy["id"]).status, "TRIGGERED")
            alerts = list(db.scalars(select(MonitorAlert).order_by(MonitorAlert.id)))
            self.assertEqual([(row.alert_type, row.severity) for row in alerts],
                             [("RULE_EXECUTED", "SUCCESS"), ("RULE_BLOCKED", "BLOCK"), ("RULE_BLOCKED", "BLOCK")])
            self.assertIn("当前可卖 0 股", alerts[1].message)
            self.assertIn("100 股整数倍", alerts[2].message)
        self.assertEqual(self.webhook.call_count, 3)
        self.assertEqual(self.scan()["triggered_rules"], 0)

    def test_paper_auto_rolls_back_order_if_scan_commit_fails(self):
        rule = self.create_rule(execution_mode="PAPER_AUTO")
        with self.sessions() as db:
            with patch.object(db, "commit", side_effect=RuntimeError("scan commit failed")):
                with self.assertRaisesRegex(RuntimeError, "scan commit failed"):
                    monitor.scan_monitor_rules(db, force=True)
            self.assertEqual(db.query(TradeOrder).count(), 0)
        self.webhook.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual(db.query(MonitorAlert).count(), 0)
            self.assertEqual(db.get(MonitorRule, rule["id"]).trigger_count, 0)
        self.assertEqual(self.scan()["triggered_rules"], 1)

    def test_paper_auto_records_broker_rejection_after_initial_risk_pass(self):
        self.create_rule(execution_mode="PAPER_AUTO")
        with self.sessions.begin() as db:
            db.get(AccountState, 1).cash = 4200
            db.add(AppSetting(key="max_single_position_pct", value="1.0"))
        with patch.object(monitor.paper_broker, "execute_order", wraps=monitor.paper_broker.execute_order) as execute:
            self.assertEqual(self.scan()["triggered_rules"], 1)
        execute.assert_called_once()
        with self.sessions() as db:
            alert = db.scalars(select(MonitorAlert)).one()
            self.assertEqual((alert.alert_type, alert.severity), ("RULE_BLOCKED", "BLOCK"))
            self.assertIn("可用资金不足", alert.message)
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual(db.get(AccountState, 1).cash, 4200)

    def test_cooldown_and_watchlist_anomaly_deduplicate_independently(self):
        rule = self.create_rule(one_shot=False, cooldown_minutes=60, action_side="ALERT")
        with self.sessions.begin() as db:
            db.add_all([WatchlistItem(symbol=SYMBOL), WatchlistItem(symbol="000001")])
        self.quotes.return_value = {CODE: QUOTE, "sz000001": {**QUOTE, "change_pct": 4}}
        self.assertEqual(self.scan()["anomalies"], 2)
        self.quotes.assert_called_once_with([CODE, "sz000001"])
        result = self.scan()
        self.assertEqual((result["triggered_rules"], result["anomalies"]), (0, 0))
        with self.sessions.begin() as db:
            db.get(MonitorRule, rule["id"]).last_triggered_at -= timedelta(minutes=61)
            db.query(MonitorAlert).filter_by(alert_type="ANOMALY", symbol=SYMBOL).one().created_at -= timedelta(minutes=121)
        result = self.scan()
        self.assertEqual((result["triggered_rules"], result["anomalies"]), (1, 1))
        self.assertEqual(self.webhook.call_count, 5)
        with self.sessions() as db:
            self.assertEqual(db.get(MonitorRule, rule["id"]).trigger_count, 2)

    def test_alert_feed_limit_order_utc_and_read_all(self):
        with self.sessions.begin() as db:
            db.add_all(MonitorAlert(symbol=SYMBOL, alert_type="ANOMALY") for _ in range(51))
        alerts = self.client.get(f"{PREFIX}/alerts").json()
        self.assertEqual([row["id"] for row in alerts], list(range(51, 1, -1)))
        self.assertTrue(all(row["created_at"].endswith("Z") and not row["is_read"] for row in alerts))
        self.assertEqual(self.client.get(f"{PREFIX}/status").json()["unread_alerts_count"], 51)
        self.assertEqual(self.client.post(f"{PREFIX}/alerts/read-all").json(), {"ok": True})
        self.assertEqual(self.client.get(f"{PREFIX}/status").json()["unread_alerts_count"], 0)
        self.assertTrue(all(row["is_read"] for row in self.client.get(f"{PREFIX}/alerts").json()))

    def test_chat_creates_rules_cards_and_artifacts_without_executing_trade(self):
        session = self.client.post("/api/team/sessions").json()
        url = f"/api/team/sessions/{session['id']}"
        cases = (
            ("帮我盯着 600206，跌到 42 元自动模拟买 200 股", "PRICE_BELOW", "BUY", "PAPER_AUTO", 200),
            ("@风控官 帮我设置 600206 涨到 48 元提醒卖出", "PRICE_ABOVE", "SELL", "NOTIFY_ONLY", 100),
        )
        with patch.object(orchestrator, "_build_client") as llm:
            for text, kind, side, mode, quantity in cases:
                response = self.client.post(f"{url}/chat", json={"message": text})
                self.assertEqual(response.status_code, 200, response.text)
                events = {}
                for frame in response.text.strip().split("\n\n"):
                    event, data = frame.splitlines()
                    events[event.removeprefix("event: ")] = json.loads(data.removeprefix("data: "))
                result = events["tool_result"]
                self.assertEqual((result["tool"], result["role"], result["error"]),
                                 ("create_monitor_rule", "risk_officer", False))
                self.assertEqual(result["card"]["type"], "monitor_rule")
                self.assertEqual(events["artifact"]["artifact_type"], "monitor_rule")
                data = result["card"]["data"]
                self.assertEqual((data["rule_type"], data["action_side"], data["execution_mode"], data["quantity"]),
                                 (kind, side, mode, quantity))
                self.assertIn("done", events)
        llm.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(MonitorRule).count(), 2)
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual(db.query(TradeProposal).count(), 0)

    def test_chat_planner_cannot_add_unrequested_monitor_rule(self):
        session = self.client.post("/api/team/sessions").json()
        proposed_plan = {"thought": "创建条件单", "tasks": [{
            "agent": "risk_officer", "tool": "create_monitor_rule",
            "args": {"symbol": SYMBOL, "rule_type": "PRICE_BELOW", "threshold": 42, "execution_mode": "PAPER_AUTO"},
        }]}
        with patch.object(orchestrator, "_completion", return_value=json.dumps(proposed_plan)), patch.object(
            monitor_routes.market_data, "get_ashare_master_list", return_value=[],
        ):
            response = self.client.post(f"/api/team/sessions/{session['id']}/chat", json={
                "message": "想了解条件单，假设 600206 跌到 42 元会怎样？",
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('"tool": "create_monitor_rule"', response.text)
        with self.sessions() as db:
            self.assertEqual(db.query(MonitorRule).count(), 0)


if __name__ == "__main__":
    unittest.main()
