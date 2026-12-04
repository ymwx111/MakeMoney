from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app.api import monitor_routes
from app.core.database import bootstrap_database, create_database_engine, get_db
from app.main import app
from app.models.entities import ArmedConditionalOrder, GuardianAccount, MonitorRule, TradeOrder, TradeProposal, WatchlistItem
from app.scheduler import monitor


class MonitorReminderTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        url = URL.create("sqlite", database=str(directory / "monitor.db"))
        bootstrap_database(url)
        engine = create_database_engine(url)
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)

        def test_db():
            with self.sessions() as db:
                yield db

        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.enterContext(patch.object(monitor_routes.market_data, "get_stock_info", return_value={"name": "浦发银行"}))
        self.enterContext(patch.object(monitor, "send_webhook_notification"))
        self.quotes = self.enterContext(patch.object(monitor, "fetch_tencent_quotes", return_value={}))

    def test_trailing_reminder_uses_persisted_peak_and_only_sends_notification(self):
        request = {
            "symbol": "600000", "rule_type": "TRAILING_TAKE_PROFIT", "threshold": 10,
            "action_side": "ALERT", "execution_mode": "NOTIFY_ONLY", "quantity": 0,
        }
        for changes in ({"threshold": 0}, {"threshold": 100}, {"action_side": "SELL"}, {"execution_mode": "PAPER_AUTO"}):
            with self.subTest(changes=changes):
                invalid = self.client.post("/api/monitor/rules", json={**request, **changes})
                self.assertEqual(invalid.status_code, 422, invalid.text)
        response = self.client.post("/api/monitor/rules", json=request)
        self.assertEqual(response.status_code, 201, response.text)
        rule_id = response.json()["id"]
        rule_url = f"/api/monitor/rules/{rule_id}"
        self.assertEqual(self.client.patch(rule_url, json={"execution_mode": "PAPER_AUTO"}).status_code, 422)

        for price, triggers in ((100, 0), (120, 0), (110, 0), (108, 1), (105, 0)):
            with self.subTest(price=price):
                self.quotes.return_value = {"sh600000": {"price": price}}
                scan = self.client.post("/api/monitor/scan-now?reminders_only=true")
                self.assertEqual(scan.json()["triggered_rules"], triggers)
        with self.sessions() as db:
            rule = db.get(MonitorRule, rule_id)
            self.assertEqual((rule.high_watermark, rule.status), (120, "TRIGGERED"))
            self.assertEqual(db.scalar(select(func.count()).select_from(TradeProposal)), 0)
            self.assertEqual(db.scalar(select(func.count()).select_from(TradeOrder)), 0)
        alerts = self.client.get("/api/monitor/alerts").json()
        self.assertEqual([(alert["rule_id"], alert["trigger_price"]) for alert in alerts], [(rule_id, 108)])
        resumed = self.client.patch(rule_url, json={"status": "ACTIVE"})
        self.assertIsNone(resumed.json()["high_watermark"])
        self.assertEqual(self.client.post("/api/monitor/scan-now?reminders_only=true").json()["triggered_rules"], 0)
        with self.sessions() as db:
            self.assertEqual(db.get(MonitorRule, rule_id).high_watermark, 105)

    def test_reminder_scan_excludes_paper_and_armed_execution_but_checks_watchlist(self):
        now = datetime.now(UTC).replace(tzinfo=None)
        with self.sessions.begin() as db:
            account = GuardianAccount(name="券商仿真", mode="QMT_SIM")
            db.add(account)
            db.flush()
            db.add_all([
                MonitorRule(symbol="600000", rule_type="PRICE_BELOW", threshold=15, action_side="ALERT"),
                MonitorRule(symbol="600000", rule_type="PRICE_BELOW", threshold=15, action_side="BUY", execution_mode="PAPER_AUTO"),
                WatchlistItem(symbol="000001", name="平安银行"),
                ArmedConditionalOrder(account_id=account.id, symbol="600000", rule_kind="HARD_STOP_LOSS",
                                      quantity_cap=100, grant_hash="test", armed_by="test", expires_at=now + timedelta(days=1)),
            ])
        self.quotes.return_value = {"sh600000": {"price": 10}, "sz000001": {"price": 20, "change_pct": -4}}
        with (patch.object(monitor, "last_scan_at", now),
              patch.object(monitor, "is_ashare_trading_time", return_value=True),
              patch.object(monitor, "evaluate_armed_conditions") as armed):
            response = self.client.post("/api/monitor/scan-now?reminders_only=true")
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual((result["checked_rules"], result["triggered_rules"], result["anomalies"]), (1, 1, 1))
            self.assertEqual(monitor.last_scan_at, now)
            armed.assert_not_called()
        with self.sessions() as db:
            paper = db.scalar(select(MonitorRule).filter_by(action_side="BUY"))
            self.assertEqual(paper.status, "ACTIVE")
            self.assertEqual(db.scalar(select(func.count()).select_from(TradeOrder)), 0)
