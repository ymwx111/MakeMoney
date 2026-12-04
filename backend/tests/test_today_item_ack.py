from __future__ import annotations

import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.api import guardian_routes
from app.core import database
from app.data import risk_evidence
from app.data.risk_sources import RiskResult
from app.models.entities import AccountHolding, GuardianAccount, MonitorAlert, MonitorRule, RiskEvent, TodayItemState


class TodayItemMigrationTests(unittest.TestCase):
    def test_upgrade_and_downgrade_preserve_prior_schema_and_rules(self):
        engine = database.create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        config = database._alembic_config()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0006_execution_grants")
            connection.exec_driver_sql(
                "INSERT INTO monitor_rules (symbol, name, rule_type, threshold, action_side, quantity, execution_mode, "
                "cooldown_minutes, status, one_shot, note, trigger_count, created_at) "
                "VALUES ('600519', '贵州茅台', 'PRICE_BELOW', 100, 'ALERT', 0, 'NOTIFY_ONLY', "
                "60, 'ACTIVE', 1, '', 0, CURRENT_TIMESTAMP)",
            )
            schema_query = "SELECT name, sql FROM sqlite_schema ORDER BY name"
            before = connection.exec_driver_sql(schema_query).all()

            command.upgrade(config, "0007_today_ack")
            self.assertEqual(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "0007_today_ack")
            self.assertEqual(
                [row[1] for row in connection.exec_driver_sql("PRAGMA table_info(today_item_states)")],
                ["id", "account_id", "item_key", "state", "snooze_until", "updated_at"],
            )
            self.assertEqual(connection.exec_driver_sql("SELECT high_watermark FROM monitor_rules").all(), [(None,)])
            connection.exec_driver_sql(
                "INSERT INTO today_item_states (item_key, state, updated_at) VALUES ('alert:1', 'ACKED', 'now')",
            )

            command.downgrade(config, "0006_execution_grants")
            self.assertEqual(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "0006_execution_grants")
            self.assertEqual(connection.exec_driver_sql(schema_query).all(), before)
            self.assertEqual(connection.exec_driver_sql("SELECT symbol FROM monitor_rules").all(), [("600519",)])
            self.assertEqual(connection.exec_driver_sql("PRAGMA integrity_check").scalar(), "ok")


class TodayItemAckTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 27, 2, tzinfo=UTC)
        test = self

        class TestClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.now.astimezone(tz) if tz is not None else test.now.replace(tzinfo=None)

        self.enterContext(patch.object(guardian_routes, "datetime", TestClock))
        self.enterContext(patch.object(risk_evidence, "datetime", TestClock))
        self.enterContext(patch.object(guardian_routes, "trading_calendar", return_value=(
            "2026-11-26", "2026-11-27", "2026-12-01",
        )))
        self.enterContext(patch.object(guardian_routes, "fetch_tencent_quotes", return_value={}))
        self.token_required = self.enterContext(patch.object(guardian_routes, "session_token_is_required", return_value=False))
        self.enterContext(patch.object(guardian_routes, "get_local_session_token", return_value="test-token"))
        engine = database.create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        database.Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine)

        def get_test_db():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(guardian_routes.guardian_router)
        app.dependency_overrides[database.get_db] = get_test_db
        self.client = self.enterContext(TestClient(app))

    def add_account(self, name="手工记账"):
        with self.sessions.begin() as db:
            account = GuardianAccount(name=name, mode="MANUAL_TRACK")
            db.add(account)
            db.flush()
            db.add(AccountHolding(account_id=account.id, exchange="SH", symbol="600519", quantity=100))
            return account.id

    def add_alert(self):
        with self.sessions.begin() as db:
            alert = MonitorAlert(rule_id=1, symbol="600519", alert_type="RULE_ALERT", message="价格提醒已触发")
            db.add(alert)
            db.flush()
            return alert.id

    def scan(self, account_id, *titles):
        day = self.now.astimezone(risk_evidence.SHANGHAI).date()

        def fetch(domain, *args, **kwargs):
            events = [{"event_date": day, "title": title, "source": "CNINFO", "details": {}} for title in titles]
            return RiskResult("OK", "COMPLETE", day, events=events if domain == "DISCLOSURE" else [])

        with patch.object(risk_evidence, "fetch_domain", side_effect=fetch):
            response = self.client.post("/api/guardian/risk-scan", json={"account_id": account_id})
        self.assertEqual(response.status_code, 200, response.text)

    def today(self, **params):
        response = self.client.get("/api/guardian/today", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def ack(self, item_key, action, *, status=200, headers=None, **params):
        response = self.client.post(
            "/api/guardian/today/items/ack", json={"item_key": item_key, "action": action, **params}, headers=headers,
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_rescans_keep_a_stable_key_and_ack_is_account_scoped(self):
        account_id, other_id = self.add_account(), self.add_account("另一个账户")
        self.scan(account_id, "Ａ股　回购公告")
        first, = self.today(account_id=account_id)["events"]
        self.scan(account_id, "a股 回购公告")
        second, = self.today(account_id=account_id)["events"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["item_key"], second["item_key"])
        with self.sessions() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(RiskEvent)), 2)

        self.ack(first["item_key"], "ACK", account_id=account_id)
        self.scan(account_id, "A股   回购公告")
        dismissed = self.today(account_id=account_id)
        self.assertEqual(dismissed["events"], [])
        self.assertEqual(dismissed["dismissed_count"], 1)
        self.assertEqual(self.today(account_id=other_id)["events"][0]["item_key"], first["item_key"])
        self.ack(first["item_key"], "UNACK", account_id=account_id)
        self.assertEqual(self.today(account_id=account_id)["events"][0]["item_key"], first["item_key"])

    def test_duplicate_rows_in_one_fetch_are_deduplicated(self):
        account_id = self.add_account()
        self.scan(account_id, "发布　回购公告", "发布 回购公告")
        self.assertEqual(len(self.today()["events"]), 1)

    def test_snooze_expires_at_shanghai_close(self):
        account_id = self.add_account()
        self.scan(account_id, "发布回购公告")
        item_key = self.today()["events"][0]["item_key"]
        result = self.ack(item_key, "SNOOZE_CLOSE")
        self.assertEqual(result["snooze_until"], "2026-11-27T15:00:00+08:00")
        self.assertEqual(self.today()["events"], [])
        self.assertEqual(self.today()["dismissed_count"], 1)
        self.now = datetime(2026, 11, 27, 6, 59, 59, tzinfo=UTC)
        self.assertEqual(self.today()["events"], [])
        self.now = datetime(2026, 11, 27, 7, tzinfo=UTC)
        self.assertEqual(self.today()["events"][0]["item_key"], item_key)
        self.assertEqual(self.today()["dismissed_count"], 0)
        self.assertEqual(self.ack(item_key, "SNOOZE_CLOSE")["snooze_until"], "2026-12-01T15:00:00+08:00")

    def test_monitor_ack_updates_read_flag_and_null_scope_is_retry_safe(self):
        alert_id = self.add_alert()
        item_key = self.today()["events"][0]["item_key"]
        self.assertEqual(item_key, f"alert:{alert_id}")
        self.ack(item_key, "SNOOZE_CLOSE")
        self.assertEqual(self.today()["events"], [])
        with self.sessions() as db:
            self.assertFalse(db.get(MonitorAlert, alert_id).is_read)
        self.now = datetime(2026, 11, 27, 7, tzinfo=UTC)
        self.assertEqual(self.today()["events"][0]["item_key"], item_key)

        self.ack(item_key, "ACK")
        self.ack(item_key, "ACK")
        with self.sessions() as db:
            self.assertTrue(db.get(MonitorAlert, alert_id).is_read)
            state, = db.scalars(select(TodayItemState)).all()
            self.assertIsNone(state.account_id)
            self.assertEqual(state.state, "ACKED")
        self.assertEqual(self.today()["events"], [])
        self.assertEqual(self.today()["dismissed_count"], 1)
        self.ack(item_key, "SNOOZE_CLOSE")
        self.assertEqual(self.today()["events"], [])
        self.now = datetime(2026, 12, 1, 7, tzinfo=UTC)
        self.assertEqual(self.today()["events"][0]["item_key"], item_key)
        self.ack(item_key, "ACK")
        self.ack(item_key, "UNACK")
        with self.sessions() as db:
            self.assertFalse(db.get(MonitorAlert, alert_id).is_read)
        self.assertEqual(self.today()["events"][0]["item_key"], item_key)

    def test_ack_requires_valid_token_when_enforced(self):
        item_key = f"alert:{self.add_alert()}"
        self.token_required.return_value = True
        self.ack(item_key, "ACK", status=403)
        self.ack(item_key, "ACK", headers={"X-MakeMoney-Token": "incorrect"}, status=403)
        self.ack(item_key, "ACK", headers={"X-MakeMoney-Token": "test-token"})

    def test_today_excludes_paper_rule_triggers(self):
        with self.sessions.begin() as db:
            rule = MonitorRule(symbol="600519", rule_type="PRICE_BELOW", threshold=100, action_side="BUY",
                               execution_mode="PAPER_AUTO")
            db.add(rule)
            db.flush()
            db.add(MonitorAlert(rule_id=rule.id, symbol="600519", alert_type="RULE_BLOCKED", message="模拟委托未成交"))
        self.assertEqual(self.today()["events"], [])

    def test_unheld_stock_scan_updates_cached_risk_evidence(self):
        path = "/api/guardian/stocks/600519/risk"
        self.token_required.return_value = True
        before = self.client.get(path)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(len(before.json()["items"]), 5)
        self.assertTrue(all(item["fetch_id"] is None for item in before.json()["items"]))
        self.assertEqual(self.client.post(path).status_code, 403)
        day = self.now.astimezone(risk_evidence.SHANGHAI).date()
        with patch.object(risk_evidence, "fetch_domain", return_value=RiskResult("OK", "COMPLETE", day)):
            scanned = self.client.post(path, headers={"X-MakeMoney-Token": "test-token"})
        self.assertEqual(scanned.status_code, 200, scanned.text)
        self.assertEqual(scanned.json(), self.client.get(path).json())
        self.assertTrue(all(item["fetch_id"] is not None for item in scanned.json()["items"]))
