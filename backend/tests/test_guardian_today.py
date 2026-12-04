from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import guardian_routes
from app.core.database import Base, create_database_engine, get_db
from app.data import risk_evidence
from app.data.risk_sources import RISK_DOMAINS, RiskResult
from app.models.entities import AccountHolding, BrokerOrder, ExecutionHaltState, GuardianAccount, MonitorAlert
from app.scheduler import jobs


class GuardianTodayTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 27, 2, 0, tzinfo=UTC)
        test = self

        class TestClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.now.astimezone(tz) if tz is not None else test.now.replace(tzinfo=None)

        self.enterContext(patch.object(guardian_routes, "datetime", TestClock))
        self.enterContext(patch.object(risk_evidence, "datetime", TestClock))
        self.enterContext(patch.object(guardian_routes, "trading_calendar", return_value=(
            "2026-11-25", "2026-11-26", "2026-11-27", "2026-12-01",
        )))
        self.enterContext(patch.object(jobs, "get_monitor_heartbeat", return_value=self.now.isoformat()))
        self.quotes = self.enterContext(patch.object(guardian_routes, "fetch_tencent_quotes", return_value={}))
        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)

        def get_test_db():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(guardian_routes.guardian_router)
        app.dependency_overrides[get_db] = get_test_db
        self.client = self.enterContext(TestClient(app))

    def today(self, **params):
        response = self.client.get("/api/guardian/today", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def account(self, db, *, cash=None):
        row = GuardianAccount(name="我的实盘", mode="MANUAL_TRACK", cash=cash)
        db.add(row)
        db.flush()
        return row.id

    def holding(self, db, account_id, *, symbol="600519", exchange="SH", quantity=100, avg_cost="90.00"):
        db.add(AccountHolding(account_id=account_id, exchange=exchange, symbol=symbol, quantity=quantity, avg_cost=avg_cost))

    def test_empty_account_keeps_unknown_totals_null(self):
        payload = self.today()
        self.assertIsNone(payload["account"])
        self.assertEqual(payload["holdings"], [])
        self.assertEqual(payload["events"], [])
        self.assertEqual(payload["coverage_gaps"]["total_unscanned"], 0)
        self.assertEqual(payload["coverage_gaps"]["total_failed"], 0)
        self.assertEqual(payload["summary"], {
            "holdings_count": 0, "total_market_value": None, "total_cost": None, "total_pnl": None,
            "total_pnl_pct": None, "today_pnl": None, "cash": None, "total_assets": None, "quote_as_of": None,
        })
        self.quotes.assert_not_called()
        with self.sessions.begin() as db:
            account_id = self.account(db, cash="250.00")
        existing = self.today(account_id=account_id)
        self.assertEqual(existing["account"]["id"], account_id)
        self.assertEqual(existing["summary"]["cash"], 250)
        self.assertIsNone(existing["summary"]["today_pnl"])
        self.assertEqual(self.client.get("/api/guardian/today?account_id=999").status_code, 404)

    def test_unscanned_domains_do_not_count_as_failed_fetches_or_events(self):
        with self.sessions.begin() as db:
            self.holding(db, self.account(db))
        payload = self.today()
        risks = payload["holdings"][0]["risk"]
        self.assertEqual(len(risks), len(RISK_DOMAINS))
        self.assertTrue(all(row["fetch_id"] is None and row["is_unscanned"] and not row["has_events"] for row in risks))
        self.assertEqual(payload["events"], [])
        self.assertEqual(payload["coverage_gaps"], {
            "unscanned_symbols": ["600519"], "failed_domains": [], "stale_domains": [], "partial_domains": [],
            "total_unscanned": 1, "total_failed": 0, "unscanned_count": len(RISK_DOMAINS), "fetch_error_count": 0,
        })

    def test_real_risk_events_and_unread_triggers_are_separate_from_coverage_gaps(self):
        day = self.now.astimezone(risk_evidence.SHANGHAI).date()
        with self.sessions.begin() as db:
            account_id = self.account(db)
            self.holding(db, account_id)
            rows = [
                ("DISCLOSURE", RiskResult("OK", "COMPLETE", day, events=[{
                    "event_date": day, "title": "发布回购公告", "source": "CNINFO",
                    "source_url": "https://www.cninfo.com.cn/fixture", "details": {},
                }]), self.now),
                ("REDUCTION", RiskResult("RATE_LIMITED"), self.now),
                ("UNLOCK", RiskResult("ERROR"), self.now),
                ("FINANCIAL", RiskResult("OK", "COMPLETE", day), self.now - timedelta(days=2)),
                ("FUND_FLOW", RiskResult("PARTIAL", "PARTIAL"), self.now),
            ]
            for domain, result, fetched_at in rows:
                window_day = day - timedelta(days=1) if domain == "FUND_FLOW" else day
                start, end = risk_evidence.risk_window(domain, window_day)
                risk_evidence.persist_risk_result(
                    db, exchange="SH", symbol="600519", domain=domain, window_start=start, window_end=end,
                    result=result, fetched_at=fetched_at,
                )
            db.add_all([
                MonitorAlert(rule_id=1, symbol="600519", alert_type="RULE_PROPOSAL", message="价格提醒已触发"),
                MonitorAlert(rule_id=2, symbol="600519", alert_type="RULE_PROPOSAL", message="已读提醒", is_read=True),
                MonitorAlert(symbol="600519", alert_type="ARMED_CONDITION", message="缺少有效实时行情"),
            ])
        payload = self.today()
        self.assertEqual({(event["type"], event["title"]) for event in payload["events"]}, {
            ("RISK_EVENT", "发布回购公告"), ("MONITOR_ALERT", "价格提醒已触发"),
        })
        self.assertEqual([risk["domain"] for risk in payload["holdings"][0]["risk"] if risk["has_events"]], ["DISCLOSURE"])
        gaps = payload["coverage_gaps"]
        self.assertEqual(gaps["total_unscanned"], 0)
        self.assertEqual(gaps["total_failed"], 2)
        self.assertEqual(gaps["fetch_error_count"], 2)
        self.assertEqual({risk["status"] for risk in gaps["failed_domains"]}, {"ERROR", "RATE_LIMITED"})
        self.assertEqual([risk["domain"] for risk in gaps["stale_domains"]], ["FINANCIAL"])
        self.assertEqual([risk["domain"] for risk in gaps["partial_domains"]], ["FUND_FLOW"])

    def test_portfolio_totals_use_position_cost_and_same_day_quotes(self):
        with self.sessions.begin() as db:
            account_id = self.account(db, cash="5000.00")
            self.holding(db, account_id)
            self.holding(db, account_id, symbol="000001", exchange="SZ", quantity=200, avg_cost="11.00")
        self.quotes.return_value = {
            "sh600519": {"price": 100, "previous_close": 98, "as_of": "2026-11-27T09:58:00+08:00"},
            "sz000001": {"price": 10, "previous_close": 10.5, "as_of": "2026-11-27T10:00:00+08:00"},
        }
        payload = self.today()
        self.assertEqual(payload["summary"], {
            "holdings_count": 2, "total_market_value": 12000, "total_cost": 11200, "total_pnl": 800,
            "total_pnl_pct": 7.14, "today_pnl": 100, "cash": 5000, "total_assets": 17000,
            "quote_as_of": "2026-11-27T09:58:00+08:00",
        })
        self.assertEqual([row["pnl"] for row in payload["holdings"]], [1000, -200])
        self.assertEqual([row["today_pnl"] for row in payload["holdings"]], [200, -100])
        self.quotes.assert_called_once_with(["sh600519", "sz000001"], timeout=2.0, preserve_missing=True)

    def test_missing_inputs_and_previous_day_quotes_do_not_fabricate_pnl(self):
        with self.sessions.begin() as db:
            account_id = self.account(db)
            self.holding(db, account_id, avg_cost=None)
            self.holding(db, account_id, symbol="000001", exchange="SZ", quantity=200)
        self.quotes.return_value = {"sh600519": {
            "price": 100, "previous_close": 95, "as_of": "2026-11-26T15:00:00+08:00",
        }}
        payload = self.today()
        self.assertEqual(payload["holdings"][0]["market_value"], 10000)
        self.assertIsNone(payload["holdings"][0]["today_pnl"])
        self.assertEqual(payload["summary"]["holdings_count"], 2)
        self.assertTrue(all(value is None for key, value in payload["summary"].items() if key != "holdings_count"))

    def test_shanghai_session_phases_cover_auction_lunch_close_and_holidays(self):
        for stamp, expected in (
            ("2026-11-27T01:20:00+00:00", "PRE_MARKET"), ("2026-11-27T02:00:00+00:00", "INTRADAY"),
            ("2026-11-27T04:00:00+00:00", "CLOSED"), ("2026-11-27T05:00:00+00:00", "INTRADAY"),
            ("2026-11-27T07:00:00+00:00", "POST_CLOSE"), ("2026-11-28T02:00:00+00:00", "CLOSED"),
            ("2026-11-30T02:00:00+00:00", "CLOSED"),
        ):
            with self.subTest(stamp=stamp):
                self.now = datetime.fromisoformat(stamp)
                self.assertEqual(self.today()["session_phase"], expected)

    def test_execution_alert_includes_a_halt_on_another_account(self):
        with self.sessions.begin() as db:
            selected_id = self.account(db)
            live = GuardianAccount(name="券商账户", mode="QMT_LIVE")
            db.add(live)
            db.flush()
            db.add(ExecutionHaltState(account_id=live.id, reason="等待核对", triggered_by="local"))
            db.add(BrokerOrder(
                account_id=live.id, broker_trading_day="2026-11-27", exchange="SH", symbol="600519",
                side="SELL", quantity=100, price="100", remaining_quantity=100, status="UNKNOWN", source="QMT",
            ))
        payload = self.today(account_id=selected_id)
        self.assertEqual(payload["execution_alert"], {
            "is_halted": True, "unresolved_unknown_count": 1, "halt_reason": "等待核对",
        })

    def test_overview_schema_and_raw_risk_status_remain_compatible(self):
        with self.sessions.begin() as db:
            account_id = self.account(db)
            self.holding(db, account_id)
        self.today(account_id=account_id)
        response = self.client.get("/api/guardian/overview", params={"account_id": account_id})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(set(payload), {
            "account", "holdings", "latest_briefing", "pending_import_batches_count", "monitor_host", "data_health",
        })
        self.assertEqual(payload["data_health"], {
            "quotes": {"ERROR": 1}, "risk": {"ERROR": len(RISK_DOMAINS)}, "risk_coverage_gaps": len(RISK_DOMAINS),
        })
        risk = payload["holdings"][0]["risk"][0]
        self.assertEqual(risk["status"], "ERROR")
        self.assertNotIn("is_unscanned", risk)
        self.assertNotIn("has_events", risk)
        self.quotes.assert_called_with(["sh600519"], timeout=2.0)
