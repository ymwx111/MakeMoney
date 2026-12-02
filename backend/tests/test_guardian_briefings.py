from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, create_database_engine
from app.core.settings_store import update_runtime_settings
from app.data import risk_evidence
from app.data.risk_sources import RISK_DOMAINS, RiskResult
from app.models.entities import (
    AccountHolding, DailyBriefing, GuardianAccount, NotificationOutbox, RealHolding, RiskEvent, RiskFetchRecord,
)
from app.scheduler import jobs, notifications


PUBLIC_URL = "https://static.cninfo.com.cn/finalpage/2026-11-27/1234567890.PDF"
WEBHOOK_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/test"
SCAN_TIME = datetime(2026, 11, 27, 0, 45, tzinfo=UTC)
TRADE_DATE = "2026-11-27"


class GuardianOutboxTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "outbox.db"
        self.engine = create_database_engine(f"sqlite:///{path.as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, autoflush=False)

    def enqueue(self, db, event_key="event", channel="feishu", now=SCAN_TIME, **kwargs):
        return notifications.enqueue_notification(
            db, event_key=event_key, account_id=None, trade_date=TRADE_DATE, channel=channel,
            title=kwargs.pop("title", "守护简报"), facts=kwargs.pop("facts", ["风险覆盖缺口"]),
            source_urls=kwargs.pop("source_urls", [PUBLIC_URL]), now=now, **kwargs,
        )

    def deliver(self, channel, now=SCAN_TIME):
        with self.sessions() as db:
            return notifications.deliver_notifications(db, channel=channel, url=WEBHOOK_URL, now=now)

    def status(self, event_key="event"):
        with self.sessions() as db:
            row = db.scalars(select(NotificationOutbox).filter_by(event_key=event_key)).one()
            return row.delivery_state, row.attempts, row.last_error

    def test_channel_specific_business_codes_and_success(self):
        for channel, code_key in (("feishu", "code"), ("wecom", "errcode")):
            with self.subTest(channel=channel):
                with self.sessions.begin() as db:
                    self.enqueue(db, channel, channel=channel)
                with patch.object(notifications.httpx, "post", side_effect=[
                    httpx.Response(200, json={code_key: 12}), httpx.Response(200, json={code_key: 0}),
                ]) as post:
                    self.assertEqual(self.deliver(channel), 1)
                    self.assertEqual(self.status(channel), ("RETRY", 1, f"业务拒绝 {code_key}=12"))
                    self.assertEqual(self.deliver(channel, SCAN_TIME + timedelta(seconds=29)), 0)
                    self.assertEqual(self.deliver(channel, SCAN_TIME + timedelta(seconds=30)), 1)
                    self.assertEqual(self.status(channel), ("SENT", 2, None))
                    self.assertEqual(self.deliver(channel, SCAN_TIME + timedelta(minutes=20)), 0)
                    self.assertEqual(post.call_count, 2)

    def test_timeouts_have_bounded_durable_retries(self):
        for channel in ("feishu", "wecom"):
            with self.subTest(channel=channel):
                with self.sessions.begin() as db:
                    self.enqueue(db, channel, channel=channel)
                with patch.object(notifications.httpx, "post", side_effect=httpx.ReadTimeout("timeout")) as post:
                    for seconds, state, attempts in [(0, "RETRY", 1), (30, "RETRY", 2), (90, "FAILED", 3)]:
                        self.assertEqual(self.deliver(channel, SCAN_TIME + timedelta(seconds=seconds)), 1)
                        self.assertEqual(self.status(channel), (state, attempts, "请求超时"))
                    self.assertEqual(self.deliver(channel, SCAN_TIME + timedelta(hours=1)), 0)
                    self.assertEqual(post.call_count, 3)

    def test_http_errors_and_non_integer_codes_are_not_delivery_success(self):
        cases = [
            (httpx.Response(403, json={"code": 0}), "HTTP 403"),
            (httpx.Response(200, json={"errcode": 0}), "响应缺少数字业务码 code"),
            (httpx.Response(200, json={"code": "0"}), "响应缺少数字业务码 code"),
            (httpx.Response(200, json={"code": False}), "响应缺少数字业务码 code"),
            (httpx.Response(200, text="<html>proxy error page</html>"), "通知载荷或响应格式无效"),
        ]
        for index, (response, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                now = SCAN_TIME + timedelta(seconds=index)
                key = str(index)
                with self.sessions.begin() as db:
                    self.enqueue(db, key, now=now)
                with patch.object(notifications.httpx, "post", return_value=response):
                    self.assertEqual(self.deliver("feishu", now), 1)
                self.assertEqual(self.status(key), ("RETRY", 1, expected))

    def test_public_evidence_links_and_local_todo_only(self):
        local_urls = ["http://localhost:8000/guardian", "http://127.0.0.1/guardian",
                      "http://%31%32%37.0.0.1/test", "http://LOCALHOST./test", "http://[::1]/test"]
        for channel, key, value in (("feishu", "msg_type", "interactive"), ("wecom", "msgtype", "markdown")):
            with self.subTest(channel=channel):
                with self.sessions.begin() as db:
                    row = self.enqueue(db, channel, channel=channel, title="公告 http://localhost/test",
                                       facts=local_urls, source_urls=[*local_urls, PUBLIC_URL, PUBLIC_URL])
                    self.assertEqual(row.payload[key], value)
                    payload = json.dumps(row.payload, ensure_ascii=False)
                    for token in ("localhost", "127.0.0.1", "%31%32%37", "[::1]"):
                        self.assertNotIn(token, payload.lower())
                    self.assertEqual(payload.count(PUBLIC_URL), 1)
                    self.assertIn(row.todo_code, payload)
                    self.assertRegex(row.todo_code, r"^MM-20261127-\d{3}$")

    def test_dedup_quota_and_rollback_are_transactional(self):
        with self.sessions() as db:
            original = self.enqueue(db, daily_quota=1)
            self.assertEqual(original.todo_code, "MM-20261127-001")
            db.rollback()
        with self.sessions.begin() as db:
            first = self.enqueue(db, daily_quota=1)
            self.assertEqual(first.todo_code, "MM-20261127-001")
            duplicate = self.enqueue(db, channel="wecom", daily_quota=1)
            self.assertEqual(duplicate.id, first.id)
            self.assertEqual(duplicate.channel, "feishu")
            self.assertIsNone(self.enqueue(db, "over-quota", daily_quota=1))
            midnight = datetime(2026, 11, 27, 16, tzinfo=UTC)
            tomorrow = self.enqueue(db, "tomorrow", now=midnight, daily_quota=1)
            self.assertEqual(tomorrow.todo_code, "MM-20261128-001")
        with self.sessions() as db:
            self.assertEqual(len(list(db.scalars(select(NotificationOutbox)))), 2)

    def test_concurrent_enqueue_shares_quota_and_todo_sequence(self):
        barrier = Barrier(6)

        def enqueue(index):
            barrier.wait(timeout=5)
            with self.sessions.begin() as db:
                row = self.enqueue(db, f"event:{index}", daily_quota=3)
                return row.todo_code if row else None

        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = sorted(code for code in pool.map(enqueue, range(6)) if code)
        self.assertEqual(codes, ["MM-20261127-001", "MM-20261127-002", "MM-20261127-003"])

    def test_interrupted_send_requires_manual_reconciliation(self):
        with self.sessions.begin() as db:
            row = self.enqueue(db)
            row.delivery_state = "SENDING"
            row.attempts = 1
        with patch.object(notifications.httpx, "post") as post:
            self.assertEqual(self.deliver("feishu", SCAN_TIME + timedelta(minutes=6)), 0)
            post.assert_not_called()
        self.assertEqual(self.status(), ("FAILED", 1, "上次投递结果未知，请人工核对"))


class GuardianBriefingTests(unittest.TestCase):
    def setUp(self):
        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([
                GuardianAccount(id=1, mode="MANUAL_TRACK", name="保密券商甲", broker_account_ref="SECRET-123456"),
                GuardianAccount(id=2, mode="QMT_SIM", name="保密券商乙"),
                GuardianAccount(id=3, mode="PAPER", name="模拟盘"),
            ])
            db.flush()
            db.add_all([
                AccountHolding(account_id=1, exchange="SH", symbol="600519", name="贵州茅台", quantity=200, avg_cost="1800.00"),
                AccountHolding(account_id=2, exchange="SZ", symbol="000001", name="平安银行", quantity=100, avg_cost="11.00"),
                AccountHolding(account_id=3, exchange="SH", symbol="601318", name="中国平安", quantity=100),
                RealHolding(symbol="600206", name="无关旧持仓", quantity=500, avg_cost=45),
            ])
        with self.sessions() as db:
            update_runtime_settings(db, {"webhook_url": WEBHOOK_URL, "webhook_type": "feishu"})
        self.enterContext(patch.object(jobs, "fetch_tencent_quotes", return_value={}))
        self.enterContext(patch.object(jobs.market_data, "get_major_indices", return_value=[]))
        self.enterContext(patch.object(jobs.market_data, "get_market_radar", return_value={}))

    def test_briefing_persists_coverage_and_enqueues_once_per_account_date_and_kind(self):
        from app.models.entities import TradeJournalMemory
        from app.portfolio.context import attach_journal_scope

        states = ["OK", "PARTIAL", "RATE_LIMITED", "ERROR", "UNSUPPORTED"]
        now = datetime.now(jobs.SHANGHAI)
        with self.sessions.begin() as db:
            for account_id, symbol, title in ((1, "600519", "甲账户纪律"), (2, "000001", "乙账户纪律"),
                                              (1, "000001", "其他标的纪律")):
                memory = TradeJournalMemory(symbol=symbol, title=title, content="私密笔记")
                db.add(memory)
                attach_journal_scope(db, memory, account_id)
            for exchange, symbol, coverage in (("SH", "600519", states), ("SZ", "000001", [*states[:-1], "STALE"])):
                for domain, state in zip(RISK_DOMAINS, coverage, strict=True):
                    start, end = risk_evidence.risk_window(domain, now.date())
                    result = RiskResult(state, as_of=now.date())
                    if state == "OK":
                        result.completeness = "COMPLETE"
                        result.events = [self.disclosure(now.date(), PUBLIC_URL)]
                    risk_evidence.persist_risk_result(
                        db, exchange=exchange, symbol=symbol, domain=domain, window_start=start, window_end=end,
                        result=result, fetched_at=now,
                    )

        with patch.object(notifications.httpx, "post", return_value=httpx.Response(200, json={"code": 0})) as post, \
                self.sessions() as db:
            morning = jobs.generate_daily_briefing(db, "MORNING", account_id=1)
            evening = jobs.generate_daily_briefing(db, "EVENING", account_id=1)
            other = jobs.generate_daily_briefing(db, "MORNING", account_id=2)
            for briefing in (morning, evening, other):
                self.assertIn("持仓风险与证据覆盖", briefing.content)
                self.assertIn(PUBLIC_URL, briefing.content)
                for state in states[:-1]:
                    self.assertIn(state, briefing.content)
                for key in jobs._RISK_LABELS:
                    self.assertIn(key, briefing.content)
                self.assertNotIn("本窗口未检出", briefing.content)
            self.assertNotIn("000001", morning.content)
            self.assertNotIn("600206", morning.content)
            self.assertNotIn("601318", morning.content)
            self.assertIn("UNSUPPORTED", morning.content)
            self.assertIn("STALE", other.content)
            self.assertIn("甲账户纪律", morning.content)
            self.assertIn("乙账户纪律", other.content)
            self.assertNotIn("乙账户纪律", morning.content)
            self.assertNotIn("其他标的纪律", morning.content)
            self.assertEqual(json.loads(morning.summary_json)["account_id"], 1)
            self.assertEqual(json.loads(other.summary_json)["account_id"], 2)
            post.assert_not_called()
            self.assertEqual(notifications.deliver_notifications(db, channel="feishu", url=WEBHOOK_URL), 3)
            rerun = jobs.generate_daily_briefing(db, "MORNING", account_id=1)
            self.assertEqual(rerun.id, morning.id)
            self.assertEqual(notifications.deliver_notifications(db, channel="feishu", url=WEBHOOK_URL), 0)
            self.assertEqual(post.call_count, 3)
            self.assertEqual(len(list(db.scalars(select(DailyBriefing)))), 3)
            for call in post.call_args_list:
                card = json.dumps(call.kwargs["json"], ensure_ascii=False)
                self.assertIn("守护账户 ***", card)
                self.assertIn(PUBLIC_URL, card)
                self.assertNotIn("保密券商", card)
                self.assertNotIn("SECRET-123456", card)
                self.assertNotIn("账户纪律", card)
                self.assertNotIn("私密笔记", card)

    @staticmethod
    def disclosure(day, url, *, risk=True):
        return {
            "title": "风险提示公告" if risk else "例行公告", "event_date": day, "source": "cninfo",
            "source_url": url, "details": {"risk_signal": risk, "published_at": f"{day}T08:02:00+08:00"},
        }

    def test_scheduled_refresh_enqueues_only_new_material_disclosure_for_each_holder(self):
        with self.sessions.begin() as db:
            db.add(AccountHolding(account_id=2, exchange="SH", symbol="600519", name="贵州茅台", quantity=100))

        initial_urls = iter([PUBLIC_URL, "https://data.eastmoney.com/notices/detail/600519/1234567890.html"])

        def fetch(domain, symbol, exchange, start, end, **kwargs):
            events = [
                self.disclosure(date.fromisoformat(TRADE_DATE), next(initial_urls)),
                self.disclosure(date.fromisoformat(TRADE_DATE), PUBLIC_URL.replace("1234567890", "routine"), risk=False),
                self.disclosure(date.fromisoformat(TRADE_DATE) - timedelta(days=1), PUBLIC_URL.replace("1234567890", "prior")),
            ] if symbol == "600519" else []
            return RiskResult("OK", "COMPLETE", end, events)

        with patch.object(risk_evidence, "fetch_domain", side_effect=fetch) as source, self.sessions() as db:
            jobs._refresh_guardian_risk(db, domains=("DISCLOSURE",), now=SCAN_TIME)
            jobs._refresh_guardian_risk(db, domains=("DISCLOSURE",), now=SCAN_TIME + timedelta(minutes=6))
            self.assertEqual(source.call_count, 4)
            notifications_by_account = list(db.scalars(select(NotificationOutbox).order_by(NotificationOutbox.account_id)))
            self.assertEqual([row.account_id for row in notifications_by_account], [1, 2])
            for row, shares in zip(notifications_by_account, (200, 100), strict=True):
                evidence = db.get(RiskEvent, row.event_id)
                self.assertEqual(evidence.source_url, PUBLIC_URL)
                card = json.dumps(row.payload, ensure_ascii=False)
                self.assertIn("风险提示公告", card)
                self.assertIn(f"持仓影响范围 · {shares} 股", card)
                self.assertIn("08:02:00+08:00", card)
                self.assertIn(PUBLIC_URL, card)

    def test_event_and_action_roll_back_together_on_enqueue_failure(self):
        event = self.disclosure(date.fromisoformat(TRADE_DATE), PUBLIC_URL)
        result = RiskResult("OK", "COMPLETE", date.fromisoformat(TRADE_DATE), [event])
        with patch.object(risk_evidence, "fetch_domain", return_value=result), \
                patch.object(jobs, "enqueue_notification", side_effect=RuntimeError("write failed")), \
                self.sessions() as db:
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                jobs._refresh_guardian_risk(db, domains=("DISCLOSURE",), now=SCAN_TIME)
        with self.sessions() as db:
            for model in (RiskFetchRecord, RiskEvent, NotificationOutbox):
                self.assertEqual(list(db.scalars(select(model))), [])

    def test_missing_risk_records_are_explicit_when_generating_without_upstream(self):
        with self.sessions() as db:
            row = jobs.generate_daily_briefing(db, "MORNING", account_id=1)
            summary = json.loads(row.summary_json)
            self.assertEqual(len(summary["real_holdings"][0]["risk"]), 5)
            self.assertNotIn("本窗口未检出", row.content)
            self.assertIn("0/1", row.content)

    def test_briefing_without_an_account_remains_a_legacy_compatibility_path(self):
        with self.sessions.begin() as db:
            for account in db.scalars(select(GuardianAccount).where(GuardianAccount.mode != "PAPER")):
                account.mode = "PAPER"
        with patch.object(jobs, "send_webhook_notification") as webhook, self.sessions() as db:
            row = jobs.generate_daily_briefing(db, "MORNING")
            self.assertNotIn("account_id", json.loads(row.summary_json))
            self.assertIn("600206", row.content)
            webhook.assert_called_once_with(db, row.title, row.content)

    def test_legacy_webhook_checks_responses_and_rejects_local_links(self):
        with self.sessions() as db, patch.object(notifications.httpx, "post") as post:
            post.return_value = httpx.Response(200, json={"code": 1})
            self.assertFalse(jobs.send_webhook_notification(db, "简报", "待核查"))
            post.return_value = httpx.Response(200, json={"code": 0})
            self.assertTrue(jobs.send_webhook_notification(db, "简报", "待核查"))
            self.assertEqual(post.call_args.kwargs["json"]["msg_type"], "text")
            post.reset_mock()
            self.assertFalse(jobs.send_webhook_notification(db, "简报", "[查看](http://localhost:8000/)"))
            post.assert_not_called()
            update_runtime_settings(db, {"webhook_type": "generic"})
            post.return_value = httpx.Response(204)
            self.assertTrue(jobs.send_webhook_notification(db, "简报", "待核查"))
            self.assertEqual(post.call_args.kwargs["json"], {"title": "简报", "content": "待核查"})


class GuardianOverviewTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from app.core.database import get_db
        from app.main import app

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
                GuardianAccount(id=1, mode="MANUAL_TRACK", name="本地账户"),
                GuardianAccount(id=2, mode="MANUAL_TRACK", name="另一账户"),
                GuardianAccount(id=3, mode="PAPER", name="模拟账户"),
            ])
            db.flush()
            db.add_all([
                AccountHolding(account_id=1, exchange="SH", symbol="600519", quantity=200),
                AccountHolding(account_id=1, exchange="SZ", symbol="000001", quantity=100),
                AccountHolding(account_id=2, exchange="SH", symbol="601318", quantity=300),
            ])

    def _batch(self, account_id, status, batch_id):
        from app.models.entities import HoldingImportBatch

        return HoldingImportBatch(
            id=batch_id, account_id=account_id, status=status, base_revision=0, source_kind="TEXT",
            file_hash=str(batch_id), kind="TRADE", coverage="PARTIAL", captured_at=SCAN_TIME.isoformat(), warnings=[],
        )

    def test_overview_preserves_local_holdings_with_bad_upstreams(self):
        from app.api import guardian_routes
        from app.data import risk_evidence
        from app.data.risk_sources import RiskResult

        now = datetime.now(UTC)
        start, end = risk_evidence.risk_window("DISCLOSURE", now.astimezone(risk_evidence.SHANGHAI).date())
        with self.sessions.begin() as db:
            db.add_all([
                self._batch(1, "PREVIEWED", 1), self._batch(1, "CONFIRMED", 2), self._batch(2, "PREVIEWED", 3),
                DailyBriefing(kind="MORNING", trade_date=TRADE_DATE, title="选中账户早报", content="摘要",
                              summary_json='{"account_id": 1}'),
                DailyBriefing(kind="MORNING", trade_date=TRADE_DATE, title="其他账户早报", content="摘要",
                              summary_json='{"account_id": 2}'),
            ])
            risk_evidence.persist_risk_result(
                db, exchange="SH", symbol="600519", domain="DISCLOSURE", window_start=start, window_end=end,
                result=RiskResult("OK", "COMPLETE", end), fetched_at=now - timedelta(hours=2),
            )
        with patch.object(guardian_routes, "fetch_tencent_quotes", side_effect=httpx.ReadTimeout("quotes")), \
                patch.object(jobs, "get_monitor_heartbeat", return_value=now.isoformat()):
            response = self.client.get("/api/guardian/overview", params={"account_id": 1})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["account"]["id"], 1)
        self.assertEqual(result["pending_import_batches_count"], 1)
        self.assertEqual(result["latest_briefing"]["title"], "选中账户早报")
        self.assertEqual(result["monitor_host"]["status"], "OK")
        self.assertEqual(result["data_health"], {
            "quotes": {"ERROR": 2}, "risk": {"STALE": 1, "ERROR": 9}, "risk_coverage_gaps": 10,
        })
        self.assertEqual([row["symbol"] for row in result["holdings"]], ["600519", "000001"])
        self.assertIsNone(result["holdings"][0]["current_price"])
        self.assertNotIn("本窗口未检出", response.text)
        self.assertEqual(self.client.get("/api/guardian/overview?account_id=3").status_code, 404)

    def test_scan_persists_every_domain_for_only_the_selected_holdings(self):
        from app.data import risk_evidence
        from app.data.risk_sources import RISK_DOMAINS, RiskResult
        from app.models.entities import RiskFetchRecord

        with patch.object(risk_evidence, "fetch_domain", return_value=RiskResult("ERROR", detail="timeout")) as fetch:
            response = self.client.post("/api/guardian/risk-scan", json={"account_id": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(fetch.call_count, 10)
        result = response.json()
        self.assertEqual(result["account_id"], 1)
        self.assertEqual({(entry["symbol"], entry["domain"]) for entry in result["scans"]}, {
            (symbol, domain) for symbol in ("600519", "000001") for domain in RISK_DOMAINS
        })
        self.assertTrue(all(entry["status"] == "ERROR" and entry["fetch_id"] for entry in result["scans"]))
        self.assertNotIn("本窗口未检出", response.text)
        with self.sessions() as db:
            self.assertEqual(len(db.scalars(select(RiskFetchRecord)).all()), 10)

    def test_journal_review_uses_only_selected_account_symbol_fills_and_memories(self):
        from app.api import platform_routes
        from app.models.entities import ManualTradeRecord

        with self.sessions.begin() as db:
            db.add_all([self._batch(1, "CONFIRMED", 1), self._batch(2, "CONFIRMED", 2)])
            db.flush()
            for account, symbol, exchange, price in ((1, "600519", "SH", "1000"),
                                                       (2, "600519", "SH", "9999"),
                                                       (1, "000001", "SZ", "8888")):
                db.add(ManualTradeRecord(
                    account_id=account, batch_id=account, symbol=symbol, exchange=exchange,
                    trade_date=TRADE_DATE, broker_trade_id=price, side="BUY", quantity=100, price=price,
                ))
        for account, symbol, title in ((1, "600519", "selected"), (2, "600519", "other-account"),
                                       (1, "000001", "other-symbol"), (None, "600519", "legacy")):
            created = self.client.post("/api/journal", json={
                "account_id": account, "symbol": symbol, "title": title, "content": "样例",
            })
            self.assertEqual(created.status_code, 201, created.text)
        with patch.object(platform_routes, "_build_client", return_value=object()), \
                patch.object(platform_routes, "_chat", return_value="近期暂无显著异常，证据 ID 999999。") as chat:
            response = self.client.post("/api/journal/ai-review", json={"account_id": 1, "symbol": "600519"})
        self.assertEqual(response.status_code, 200, response.text)
        prompt = json.loads(chat.call_args.args[-1])
        self.assertEqual([row["price"] for row in prompt["orders"]], ["1000"])
        self.assertEqual([row["title"] for row in prompt["memories"]], ["selected"])
        self.assertEqual(prompt["guardian"]["account"]["id"], 1)
        self.assertEqual(len(prompt["guardian"]["risk"]), 5)
        result = response.json()
        self.assertEqual(result["model_used"], "rule-engine")
        self.assertIn("1 笔已入账成交", result["review"])
        outside_scope = self.client.get("/api/journal", params={"account_id": 2, "symbol": "600519"})
        self.assertEqual([entry["title"] for entry in outside_scope.json()], ["other-account"])
        within_scope = self.client.get("/api/journal", params={"account_id": 1, "symbol": "600519"})
        self.assertEqual([entry["id"] for entry in within_scope.json()][0], result["memory"]["id"])


class RiskEvidenceMigrationTests(unittest.TestCase):
    def test_revision_0004_preserves_existing_accounts_and_unscoped_journal(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import inspect

        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        with engine.begin() as db:
            config.attributes["connection"] = db
            command.upgrade(config, "0002_guardian_accounts")
            db.exec_driver_sql("INSERT INTO guardian_accounts (id, name, mode) VALUES (42, 'held', 'MANUAL_TRACK')")
            db.exec_driver_sql("INSERT INTO account_holdings (account_id, exchange, symbol) VALUES (42, 'SH', '600519')")
            command.upgrade(config, "0003_imports")
            self.assertEqual(db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "0003_imports")
            self.assertEqual(db.exec_driver_sql("SELECT symbol FROM account_holdings").scalar(), "600519")
            self.assertTrue({"holding_import_batches", "holding_import_rows", "manual_trade_records"}
                            .issubset(inspect(db).get_table_names()))
            db.exec_driver_sql(
                "INSERT INTO trade_journal_memories (category, title, content, symbol, source, created_at) "
                "VALUES ('DISCIPLINE', 'prior', 'content', '600519', 'USER', CURRENT_TIMESTAMP)"
            )
            command.upgrade(config, "0004_risk_evidence")
            self.assertEqual(db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "0004_risk_evidence")
            self.assertTrue({"risk_fetch_records", "risk_events", "notification_outbox", "guardian_journal_scopes"}
                            .issubset(inspect(db).get_table_names()))
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM guardian_journal_scopes").scalar(), 0)
            self.assertEqual(db.exec_driver_sql("SELECT title FROM trade_journal_memories").scalar(), "prior")
            command.downgrade(config, "0003_imports")
            self.assertNotIn("notification_outbox", inspect(db).get_table_names())
            self.assertEqual(db.exec_driver_sql("SELECT symbol FROM account_holdings").scalar(), "600519")


class GuardianResearchTests(unittest.TestCase):
    def setUp(self):
        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)

    def test_team_ignores_model_account_overrides_and_scopes_memory_to_instrument(self):
        import asyncio
        from unittest.mock import AsyncMock

        from app.data.risk_evidence import SHANGHAI, persist_risk_result, risk_window
        from app.data.risk_sources import RiskResult
        from app.models.entities import Position, TeamSession, TradeJournalMemory
        from app.portfolio.context import attach_journal_scope
        from app.team import orchestrator

        now = datetime.now(UTC)
        day = now.astimezone(SHANGHAI).date()
        start, end = risk_window("DISCLOSURE", day)
        with self.sessions.begin() as db:
            db.add_all([
                GuardianAccount(id=1, mode="MANUAL_TRACK", name="守护甲"),
                GuardianAccount(id=2, mode="MANUAL_TRACK", name="守护乙"),
                TeamSession(id=1), Position(symbol="601318", quantity=100),
            ])
            db.flush()
            db.add(AccountHolding(account_id=1, exchange="SH", symbol="600519", name="贵州茅台", quantity=200))
            for account_id, symbol, title in (
                (1, "600519", "同账同标的日记"), (2, "600519", "其他账户日记"),
                (1, "000001", "其他标的日记"), (None, "600519", "模拟交易日记"),
            ):
                memory = TradeJournalMemory(symbol=symbol, title=title, content=title)
                db.add(memory)
                if account_id is not None:
                    attach_journal_scope(db, memory, account_id)
            fetch = persist_risk_result(
                db, exchange="SH", symbol="600519", domain="DISCLOSURE",
                window_start=start, window_end=end, fetched_at=now, result=RiskResult(
                    "OK", "COMPLETE", day,
                    [{"event_date": day, "title": "风险提示", "source": "CNINFO", "source_url": PUBLIC_URL, "details": {}}],
                ),
            )
            refs = list(fetch.evidence_refs)

        async def chat():
            with self.sessions() as db:
                return [event async for event in orchestrator.stream_team_chat(db, 1, "@风控官 复盘持仓 600519")]

        malicious_plan = {"tasks": [{"agent": "risk_officer", "tool": "get_portfolio_status",
                                     "args": {"account_id": 2, "symbol": "000001", "paper": True}}]}
        with patch.object(orchestrator, "_completion", new_callable=AsyncMock,
                          side_effect=[json.dumps(malicious_plan), "查阅证据", "继续跟踪"] ) as completion:
            events = asyncio.run(chat())
        result, = [event["data"]["data"] for event in events if event["event"] == "tool_result"]
        self.assertEqual(result["account"]["id"], 1)
        holding, = result["holdings"]
        self.assertEqual(holding["symbol"], "600519")
        self.assertEqual(result["evidence_refs"], refs)
        self.assertTrue(refs)
        self.assertEqual(completion.await_count, 3)
        for call in completion.await_args_list:
            self.assertEqual(call.args[3]["guardian_context"]["evidence_refs"], refs)
            self.assertEqual([row["title"] for row in call.args[3]["journal_memories"]], ["同账同标的日记"])

    def test_empty_failed_and_rate_limited_news_remain_coverage_gaps_with_and_without_a_model(self):
        import akshare
        import pandas as pd

        from app.agents import deepseek_engine
        from app.data import market_data as market_module

        gaps = {"risk": [{"domain": "DISCLOSURE", "status": "RATE_LIMITED", "completeness": "UNKNOWN",
                          "fetch_id": 3, "events": [], "verdict": "本窗口未检出"}], "evidence_refs": []}
        cfg = {"llm_fast_model": "fixture", "llm_reasoning_model": "fixture"}
        unsupported_model_claims = [
            json.dumps({"sentiment_summary": "近期暂无显著异常公告", "fundamental_summary": "证据 ID 999 显示财务良好"}),
            json.dumps({"bull_thesis": "市场没有明显利空"}),
            json.dumps({"final_verdict": "本窗口未检出", "risk_warnings": "无风险"}),
        ]
        for failure in (None, TimeoutError("timeout"), RuntimeError("429 Too Many Requests")):
            with self.subTest(failure=failure), \
                    patch.object(market_module, "_read_cache", return_value=None), \
                    patch.object(akshare, "stock_news_em", return_value=pd.DataFrame(), side_effect=failure), \
                    patch.object(deepseek_engine, "get_runtime_settings", return_value=cfg), \
                    self.sessions() as db:
                news = market_module.market_data.get_stock_news("600519")
                self.assertEqual(news, [])
                for client in (None, object()):
                    with patch.object(deepseek_engine, "_build_client", return_value=client), \
                            patch.object(deepseek_engine, "_chat", side_effect=unsupported_model_claims):
                        report = deepseek_engine.analyze_stock_with_agents(
                            db, "600519", "贵州茅台", {"close": 1700}, {}, news, evidence_context=gaps,
                        )
                    self.assertIn("新闻覆盖存在缺口", report["sentiment_summary"])
                    self.assertIn("覆盖缺口（RATE_LIMITED / UNKNOWN）", report["risk_warnings"])
                    for unsafe in ("暂无显著异常", "没有明显利空", "本窗口未检出", "无风险", "证据 ID 999"):
                        self.assertNotIn(unsafe, json.dumps(report, ensure_ascii=False))
