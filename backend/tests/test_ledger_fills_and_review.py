from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api import guardian_routes, platform_routes
from app.core.database import Base, create_database_engine, get_db
from app.main import app
from app.models.entities import BrokerTrade, GuardianAccount, HoldingImportBatch, ManualTradeRecord


SYMBOL = "600519"
TODAY = "2026-12-03"
NOW = datetime(2026, 12, 2, 16, 5, tzinfo=UTC)


class LedgerFillsAndReviewTests(unittest.TestCase):
    def setUp(self):
        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)

        def get_test_db():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: get_test_db}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        with self.sessions.begin() as db:
            db.add_all([
                GuardianAccount(id=1, mode="QMT_SIM", name="复盘账户"),
                GuardianAccount(id=2, mode="QMT_SIM", name="其他账户"),
            ])
            db.flush()
            db.add_all([
                HoldingImportBatch(
                    id=account_id, account_id=account_id, base_revision=0, source_kind="CSV",
                    file_hash=str(account_id), kind="TRADE", coverage="PARTIAL",
                    captured_at=NOW.isoformat(), status="CONFIRMED", warnings=[],
                )
                for account_id in (1, 2)
            ])

    @staticmethod
    def manual(trade_id, day=TODAY, *, account_id=1, exchange="SH", symbol=SYMBOL):
        return ManualTradeRecord(
            account_id=account_id, batch_id=account_id, trade_date=day, trade_time="10:15:00",
            exchange=exchange, symbol=symbol, broker_trade_id=trade_id,
            side="BUY", quantity=100, price="10.50",
        )

    @staticmethod
    def broker(trade_id, day=TODAY, *, account_id=1, exchange="SH", symbol=SYMBOL, source="PLATFORM"):
        return BrokerTrade(
            account_id=account_id, broker_trading_day=day, exchange=exchange, symbol=symbol,
            broker_trade_id=trade_id, broker_order_id=f"order-{trade_id}", side="SELL" if source == "EXTERNAL" else "BUY",
            quantity=100, price="10.50", source=source,
        )

    def fills(self, **params):
        response = self.client.get("/api/guardian/accounts/1/fills", params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_merges_only_exact_same_account_matches_and_labels_each_source(self):
        with self.sessions.begin() as db:
            db.add_all([
                self.manual("dual"),
                self.broker("dual"),
                self.manual("other-symbol"),
                self.broker("other-symbol", symbol="600036"),
                self.manual("other-exchange"),
                self.broker("other-exchange", exchange="SZ"),
                self.manual("other-day"),
                self.broker("other-day", "2026-12-02"),
                self.broker("phone", source="EXTERNAL"),
                self.manual("scoped"),
                self.broker("scoped", account_id=2),
                self.manual("other-account", account_id=2),
            ])
        rows = self.fills()
        self.assertTrue(all(row["account_id"] == 1 for row in rows))
        self.assertEqual(len({row["id"] for row in rows}), len(rows))
        self.assertCountEqual(
            [(row["broker_trade_id"], row["source_kind"], row["source_label"]) for row in rows],
            [
                ("dual", "DUAL_VERIFIED", "双源已核验"),
                ("other-symbol", "MANUAL", "交割单导入"),
                ("other-symbol", "BROKER", "券商成交"),
                ("other-exchange", "MANUAL", "交割单导入"),
                ("other-exchange", "BROKER", "券商成交"),
                ("other-day", "MANUAL", "交割单导入"),
                ("other-day", "BROKER", "券商成交"),
                ("phone", "EXTERNAL", "手机端外部成交"),
                ("scoped", "MANUAL", "交割单导入"),
            ],
        )
        phone, = (row for row in rows if row["broker_trade_id"] == "phone")
        self.assertEqual(
            (phone["trade_date"], phone["symbol"], phone["side"], phone["quantity"], phone["price"]),
            (TODAY, SYMBOL, "SELL", 100, "10.50"),
        )
        self.assertEqual(self.client.get("/api/guardian/accounts/999/fills").status_code, 404)
        self.assertEqual(
            self.client.get("/api/guardian/accounts/1/fills", params={"period": "month"}).status_code, 422,
        )

    def test_periods_use_shanghai_today_and_seven_inclusive_calendar_days(self):
        with self.sessions.begin() as db:
            db.add_all([
                self.manual("today-manual"),
                self.broker("today-broker"),
                self.manual("week-first-manual", "2026-11-27"),
                self.broker("week-first-broker", "2026-11-27"),
                self.manual("older-manual", "2026-11-26"),
                self.broker("older-broker", "2026-11-26"),
                self.manual("future-manual", "2026-12-04"),
                self.broker("future-broker", "2026-12-04"),
                self.manual("other-symbol-manual", exchange="SZ", symbol="000001"),
                self.broker("other-symbol-broker", exchange="SZ", symbol="000001"),
            ])
        today = {"today-manual", "today-broker"}
        week = today | {"week-first-manual", "week-first-broker"}
        all_dates = week | {"older-manual", "older-broker", "future-manual", "future-broker"}
        with patch.object(guardian_routes, "datetime", wraps=datetime) as clock:
            clock.now.side_effect = lambda tz=None: NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)
            for period, expected in (("today", today), ("week", week), ("all", all_dates)):
                with self.subTest(period=period):
                    rows = self.fills(period=period, symbol=SYMBOL)
                    self.assertCountEqual([row["broker_trade_id"] for row in rows], expected)
                    dates = [row["trade_date"] for row in rows]
                    self.assertEqual(dates, sorted(dates, reverse=True))

    def test_review_counts_and_sends_only_selected_account_fills_to_model(self):
        with self.sessions.begin() as db:
            db.add_all([
                self.manual("statement"),
                self.manual("dual", "2026-12-02"),
                self.broker("dual", "2026-12-02"),
                self.broker("phone", source="EXTERNAL"),
                self.manual("selected-other-symbol-manual", exchange="SZ", symbol="000001"),
                self.broker("selected-other-symbol-broker", exchange="SZ", symbol="000001"),
                self.manual("other-account-manual", account_id=2),
                self.broker("other-account-broker", account_id=2),
            ])
        expected = {"statement", "dual", "phone"}
        unfiltered = expected | {"selected-other-symbol-manual", "selected-other-symbol-broker"}
        for scope, trade_ids in (({"symbol": SYMBOL}, expected), ({}, unfiltered)):
            with self.subTest(scope=scope), \
                    patch.object(platform_routes, "_build_client", return_value=object()), \
                    patch.object(platform_routes, "_chat", return_value="") as chat:
                response = self.client.post(
                    "/api/journal/ai-review", json={"account_id": 1, "auto_save": False, **scope},
                )
                self.assertEqual(response.status_code, 200, response.text)
                chat.assert_called_once()
                context = json.loads(chat.call_args.args[-1])
                self.assertEqual(context["guardian"]["account"]["id"], 1)
                self.assertCountEqual([row["broker_trade_id"] for row in context["orders"]], trade_ids)
                result = response.json()
                self.assertEqual(result["model_used"], "rule-engine")
                self.assertIn(
                    f"最近有 {len(trade_ids)} 笔已入账成交，买入 {len(trade_ids) - 1} 笔，卖出 1 笔。",
                    result["review"],
                )
