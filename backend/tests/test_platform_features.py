from __future__ import annotations

import json
import unittest
from datetime import datetime
from threading import Event
from unittest.mock import AsyncMock, Mock, patch

import akshare
import pandas as pd
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import platform_routes
from app.core.database import Base, get_db
from app.core.settings_store import get_runtime_settings, update_runtime_settings
from app.data import market_data as market_module
from app.main import app
from app.models.entities import (
    AccountState, MonitorAlert, Position, RealHolding, TradeOrder, TradeProposal, WatchlistItem,
)
from app.scheduler import jobs
from app.team import orchestrator, tools

SYMBOL = "600206"
QUOTE = {"name": "有研新材", "price": 42.0, "change_pct": -4.0}
SECTOR = {"name": "半导体", "change_pct": 2.5, "leader": "中芯国际", "leader_pct": 4.2}
RADAR = {
    "updated_at": "2025-06-06T07:00:00Z", "source": "tencent_core_fallback",
    "sentiment_score": 75, "sentiment_label": "偏暖活跃", "advancing": 3, "declining": 1,
    "flat": 0, "limit_up": 1, "limit_down": 0, "top_sectors": [SECTOR], "bottom_sectors": [SECTOR],
}
HOLDINGS_URL = "/api/real-holdings"
STRATEGIES_URL = "/api/strategies/deployed"


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.service = market_module.MarketDataService()
        self.read = self.enterContext(patch.object(market_module, "_read_cache", return_value=None))
        self.write = self.enterContext(patch.object(market_module, "_write_cache"))

    def test_akshare_breadth_and_both_rankings(self):
        sectors = pd.DataFrame([
            {"板块名称": f"板块{i}", "涨跌幅": i, "领涨股票": f"股票{i}", "领涨股票-涨跌幅": i + 1}
            for i in range(-5, 5)
        ])
        spots = pd.DataFrame([
            {"代码": "600519", "名称": "贵州茅台", "涨跌幅": 10.0, "最新价": 110, "昨收": 100},
            {"代码": "300750", "名称": "宁德时代", "涨跌幅": -20.0, "最新价": 80, "昨收": 100},
            {"代码": "600036", "名称": "招商银行", "涨跌幅": 0.0, "最新价": 40, "昨收": 40},
        ])
        with patch.object(akshare, "stock_board_industry_name_em", return_value=sectors), \
                patch.object(akshare, "stock_zh_a_spot_em", return_value=spots), \
                patch.object(market_module, "fetch_tencent_quotes") as tencent:
            radar = self.service.get_market_radar()
        tencent.assert_not_called()
        self.assertEqual(radar["source"], "akshare")
        self.assertEqual([radar[key] for key in ("advancing", "declining", "flat", "limit_up", "limit_down")], [1] * 5)
        self.assertEqual([sector["change_pct"] for sector in radar["top_sectors"]], list(range(4, -4, -1)))
        self.assertEqual([sector["change_pct"] for sector in radar["bottom_sectors"]], list(range(-5, 3)))
        self.assertEqual(radar["sentiment_label"], "中性平衡")

    def test_blocked_eastmoney_uses_one_tencent_batch_and_caches(self):
        quotes = {
            "sh600519": {"name": "贵州茅台", "change_pct": 6.0, "price": 106},
            "sz000858": {"name": "五粮液", "change_pct": -2.0, "price": 98},
            "sz300750": {"name": "宁德时代", "change_pct": 20.0, "price": 120},
            "sh000001": {"name": "上证指数", "change_pct": 2.0, "price": 3300},
        }
        with patch.object(akshare, "stock_board_industry_name_em", side_effect=OSError("blocked")) as primary, \
                patch.object(market_module, "fetch_tencent_quotes", return_value=quotes) as tencent:
            radar = self.service.get_market_radar()
            self.read.return_value = radar
            self.assertEqual(self.service.get_market_radar(), radar)
        self.assertEqual(radar["source"], "tencent_core_fallback")
        self.assertTrue(radar["updated_at"].endswith("Z"))
        self.assertEqual((radar["advancing"], radar["declining"], radar["limit_up"]), (2, 1, 1))
        self.assertEqual(radar["bottom_sectors"][0], {
            "name": "白酒", "change_pct": 2.0, "leader": "贵州茅台", "leader_pct": 6.0,
        })
        primary.assert_called_once()
        tencent.assert_called_once()
        codes = tencent.call_args.args[0]
        self.assertEqual(len(codes), 34)
        self.assertIn("sh000001", codes)
        self.read.assert_called_with("market_radar", ttl_seconds=300)
        self.write.assert_called_once_with("market_radar", radar)

    def test_both_providers_unavailable_returns_nonempty_status(self):
        with patch.object(akshare, "stock_board_industry_name_em", return_value=pd.DataFrame()), \
                patch.object(market_module, "fetch_tencent_quotes", return_value={}):
            radar = self.service.get_market_radar()
        self.assertEqual(radar["sentiment_score"], 50)
        self.assertEqual(radar["top_sectors"][0]["name"], "行情暂不可用")
        self.assertTrue(radar["bottom_sectors"])

    def test_slow_primary_falls_back_and_promotes_completed_snapshot(self):
        release = Event()
        primary = {**RADAR, "source": "akshare"}

        def delayed_primary():
            release.wait(2)
            return primary

        with patch.object(market_module, "_akshare_radar", side_effect=delayed_primary) as ak, \
                patch.object(market_module, "_RADAR_PRIMARY_WAIT_SECONDS", 0), \
                patch.object(market_module, "_tencent_radar", return_value=RADAR) as tencent:
            try:
                self.assertEqual(self.service.get_market_radar(), RADAR)
            finally:
                release.set()
            self.service._radar_refresh.result(timeout=2)
            self.read.return_value = RADAR
            self.assertEqual(self.service.get_market_radar(), primary)
        ak.assert_called_once()
        tencent.assert_called_once()

    def test_daily_bars_use_current_akshare_api_and_separate_post_close_cache(self):
        now = datetime(2026, 6, 5, 15, 0, tzinfo=jobs.SHANGHAI)
        raw = pd.DataFrame([{
            "日期": "2026-06-05", "开盘": 10, "最高": 12, "最低": 9, "收盘": 11,
            "成交量": 200, "成交额": 2200, "涨跌幅": 3, "换手率": 1,
        }])
        with patch.object(market_module, "datetime", wraps=datetime) as clock, \
                patch.object(akshare, "stock_zh_a_hist_em", return_value=raw, create=True) as history:
            clock.now.return_value = now.replace(hour=14)
            self.service.get_daily_kline(SYMBOL, days=120)
            intraday_cache = self.read.call_args.args[0]
            clock.now.return_value = now
            bars = self.service.get_daily_kline(SYMBOL, days=120)
        self.assertEqual(self.read.call_args.args[0], intraday_cache + "_closed")
        history.assert_called_with(symbol=SYMBOL, period="daily", start_date="20251125", end_date="20260605", adjust="qfq")
        self.assertEqual(bars.iloc[-1]["close"], 11)


class PlatformFeatureTests(unittest.TestCase):
    def setUp(self):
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
        self.name = self.enterContext(patch.object(market_module.market_data, "get_stock_info", return_value=QUOTE))
        self.holding_quotes = self.enterContext(patch.object(platform_routes, "fetch_tencent_quotes", return_value={}))
        self.enterContext(patch.object(jobs, "_build_client", return_value=None))
        self.llm = self.enterContext(patch.object(platform_routes, "_build_client", return_value=None))

    def request(self, method, url, status=200, **kwargs):
        response = self.client.request(method, url, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_real_holding_crud_is_read_only_tracking(self):
        holding = self.request("POST", HOLDINGS_URL, 201, json={
            "symbol": "SH.600206", "quantity": 75, "avg_cost": 42.5, "stop_loss_price": 40,
        })
        self.assertEqual((holding["symbol"], holding["name"], holding["broker_name"]), (SYMBOL, "有研新材", "主券商"))
        self.assertTrue(holding["created_at"].endswith("Z"))
        url = f"{HOLDINGS_URL}/{holding['id']}"
        updated = self.request("PATCH", url, json={"notes": "观察", "stop_loss_price": None})
        self.assertEqual((updated["quantity"], updated["notes"], updated["stop_loss_price"]), (75, "观察", None))
        self.assertTrue(updated["updated_at"].endswith("Z"))
        self.request("PATCH", url, 422, json={"avg_cost": 0})
        self.request("POST", HOLDINGS_URL, 409, json={"symbol": SYMBOL, "quantity": 100, "avg_cost": 42})
        self.holding_quotes.return_value = {"sh600206": QUOTE}
        self.assertEqual(self.request("GET", HOLDINGS_URL), [{
            **updated,
            "current_price": 42.0,
            "current_change_pct": -4.0,
            "market_value": 3150.0,
            "unrealized_pnl": -37.5,
            "unrealized_pnl_pct": -1.18,
            "stop_loss_hit": False,
        }])
        self.holding_quotes.assert_called_once_with(["sh600206"])
        with self.sessions() as db:
            self.assertEqual(db.get(AccountState, 1).cash, 500_000)
            self.assertIsNone(db.scalar(select(TradeOrder.id)))
            self.assertIsNone(db.scalar(select(Position.id)))
        self.request("DELETE", url)
        self.request("DELETE", url, 404)
        self.assertEqual(self.request("GET", HOLDINGS_URL), [])

    def test_text_preview_upsert_and_csv_column_mapping(self):
        text = "600206 有研新材 500 42.50\n300750, 200, 215.3\n000001|平安银行|100|12.6\n000002 万科A 1,500 4.25\n无效行"
        url = HOLDINGS_URL + "/import-text"
        preview = self.request("POST", url, json={"text": text, "auto_save": False})
        self.assertEqual(preview["saved_count"], 0)
        self.assertEqual([row["quantity"] for row in preview["parsed"]], [500, 200, 100, 1500])
        self.name.assert_called_once_with("300750")
        self.llm.assert_not_called()
        self.assertEqual(self.request("GET", HOLDINGS_URL), [])
        self.assertEqual(self.request("POST", url, json={"text": text})["saved_count"], 4)
        holding = next(row for row in self.request("GET", HOLDINGS_URL) if row["symbol"] == SYMBOL)
        self.request("PATCH", f"{HOLDINGS_URL}/{holding['id']}", json={"stop_loss_price": 39})
        exported = '证券代码,证券名称,可用数量,持仓数量,最新价,成本价\n600206,有研新材,100,"1,200",41.25,42.80'
        self.assertEqual(self.request("POST", url, json={"text": exported})["saved_count"], 1)
        holdings = self.request("GET", HOLDINGS_URL)
        self.assertEqual(len(holdings), 4)
        updated = next(row for row in holdings if row["id"] == holding["id"])
        self.assertEqual((updated["quantity"], updated["avg_cost"], updated["stop_loss_price"]), (1200, 42.8, 39))

    def test_text_llm_fallback_and_vision_capability_error(self):
        url = HOLDINGS_URL + "/import-text"
        self.assertEqual(self.request("POST", url, json={"text": "无可导入内容"})["parsed"], [])
        image_url = HOLDINGS_URL + "/import-image"
        image = {"image_base64": "data:image/png;base64,iVBORw0KGgo=", "auto_save": False}
        error = self.request("POST", image_url, 422, json=image)
        self.assertIn("支持视觉", error["detail"])
        self.request("POST", image_url, 422, json={"image_base64": "https://example.invalid/image.png"})

        self.llm.return_value = client = Mock()
        raw = '```json\n[{"symbol":"600206","quantity":300,"avg_cost":42.1,"name":"有研新材"}]\n```'
        with patch.object(platform_routes, "_chat", return_value=raw) as chat:
            result = self.request("POST", url, json={"text": "券商报表中的有研新材"})
        self.assertEqual(result["saved_count"], 1)
        self.assertEqual(chat.call_args.args[-1], "券商报表中的有研新材")
        response = Mock()
        response.choices = [Mock(message=Mock(content=raw))]
        client.chat.completions.create.return_value = response
        result = self.request("POST", image_url, json=image)
        self.assertEqual(result["saved_count"], 0)
        parts = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertEqual(parts[1]["image_url"]["url"], image["image_base64"])
        client.chat.completions.create.side_effect = RuntimeError("image input unsupported")
        self.assertIn("支持视觉", self.request("POST", image_url, 422, json=image)["detail"])

    def test_morning_and_evening_briefings_aggregate_persist_and_push(self):
        with self.sessions.begin() as db:
            db.add_all([
                WatchlistItem(symbol=SYMBOL, name="有研新材"),
                RealHolding(symbol=SYMBOL, name="有研新材", quantity=500, avg_cost=45, stop_loss_price=41),
                TradeProposal(symbol=SYMBOL, name="有研新材", side="BUY", status="PENDING"),
                TradeProposal(symbol=SYMBOL, name="有研新材", side="SELL", status="CONFIRMED"),
            ])
        with self.sessions() as db:
            update_runtime_settings(db, {"webhook_url": "https://example.invalid/webhook"})
        index = {"symbol": "000001", "name": "上证指数", "price": 3300, "change_pct": 1.1}
        with patch.object(market_module.market_data, "get_major_indices", return_value=[index]), \
                patch.object(market_module.market_data, "get_market_radar", return_value=RADAR), \
                patch.object(jobs, "fetch_tencent_quotes", return_value={"sh600206": QUOTE}) as quotes, \
                patch.object(jobs, "send_webhook_notification") as webhook:
            morning = self.request("POST", "/api/briefings/generate", 201, json={"kind": "MORNING"})
            evening = self.request("POST", "/api/briefings/generate", 201, json={"kind": "EVENING"})
        self.assertEqual(quotes.call_count, 2)
        quotes.assert_called_with(["sh600206"])
        self.assertEqual(webhook.call_count, 2)
        self.assertEqual(webhook.call_args.args[1:], (evening["title"], evening["content"]))
        for row, period in ((morning, "盘前早报"), (evening, "盘后晚报")):
            self.assertIn(period, row["title"])
            self.assertIn("接近止损", row["content"])
            self.assertIn("上证指数", row["content"])
            self.assertTrue(row["created_at"].endswith("Z"))
            summary = row["summary"]
            self.assertEqual(summary["unrealized_pnl"], -1500.0)
            self.assertEqual(summary["pending_proposals"][0]["side"], "BUY")
            self.assertEqual(len(summary["pending_proposals"]), 1)
        self.assertEqual(self.request("GET", "/api/briefings"), [evening, morning])
        self.assertEqual(self.request("GET", "/api/briefings?kind=MORNING"), [morning])

    def test_settings_persist_monitor_briefing_and_qmt_fields(self):
        settings_url = "/api/settings"
        changes = {
            "monitor_enabled": False,
            "briefing_enabled": False,
            "qmt_enabled": True,
            "qmt_gateway_url": "https://example.invalid/qmt",
        }
        self.assertTrue(self.request("PUT", settings_url, json=changes)["ok"])
        saved = self.request("GET", settings_url)
        self.assertEqual({key: saved[key] for key in changes}, changes)

    def test_scheduler_crons_toggle_wrappers_and_reserved_defaults(self):
        with self.sessions() as db:
            cfg = get_runtime_settings(db)
            self.assertEqual([cfg[k] for k in ("monitor_enabled", "briefing_enabled", "qmt_enabled", "qmt_gateway_url")],
                             [True, True, False, ""])
            update_runtime_settings(db, {"monitor_enabled": False, "briefing_enabled": False})
        with patch.object(jobs, "scheduler") as scheduler:
            scheduler.running = False
            jobs.start_scheduler()
        crons = {tuple(call.kwargs.get("args", ())): call.kwargs for call in scheduler.add_job.call_args_list}
        for kind, hour, minute in (("MORNING", 8, 45), ("EVENING", 15, 40)):
            cron = crons[(kind,)]
            self.assertEqual((cron["trigger"], cron["day_of_week"], cron["hour"], cron["minute"]),
                             ("cron", "mon-fri", hour, minute))
        with patch.object(jobs, "SessionLocal", self.sessions), \
                patch.object(jobs, "generate_daily_briefing") as briefing, \
                patch("app.scheduler.monitor.scan_monitor_rules") as monitor:
            jobs._briefing_job_wrapper("MORNING")
            jobs._monitor_job_wrapper()
            briefing.assert_not_called()
            monitor.assert_not_called()
            with self.sessions() as db:
                update_runtime_settings(db, {"monitor_enabled": True, "briefing_enabled": True})
            jobs._briefing_job_wrapper("EVENING")
            jobs._monitor_job_wrapper()
            self.assertEqual(briefing.call_args.args[1], "EVENING")
            monitor.assert_called_once()

    def create_strategy(self, **changes):
        return self.request("POST", STRATEGIES_URL, 201, json={
            "symbol": SYMBOL, "strategy_id": "dual_ma", "allocated_capital": 4800,
            "params": {"fast_window": 2, "slow_window": 4}, **changes,
        })

    def test_strategy_crud_and_invalid_settings(self):
        strategy = self.create_strategy()
        self.assertTrue(strategy["created_at"].endswith("Z"))
        self.assertEqual(strategy["last_signal"], "NONE")
        url = f"{STRATEGIES_URL}/{strategy['id']}"
        self.request("PATCH", url, 422, json={"params": {"fast_window": 0}})
        self.request("PATCH", url, 422, json={"execution_mode": "REAL_AUTO"})
        paused = self.request("PATCH", url, json={"status": "PAUSED", "allocated_capital": 15000})
        self.assertEqual((paused["status"], paused["allocated_capital"], paused["params"]),
                         ("PAUSED", 15000, strategy["params"]))
        self.assertEqual(self.request("POST", STRATEGIES_URL + "/scan-all")["checked_strategies"], 0)
        self.assertEqual(self.request("GET", STRATEGIES_URL), [paused])
        self.request("DELETE", url)
        self.request("PATCH", url, 404, json={})

    def test_strategy_scanner_emits_proposal_and_paper_fill_once_per_completed_bar(self):
        self.create_strategy()
        self.create_strategy(execution_mode="PAPER_AUTO")
        bars = pd.DataFrame({
            "date": ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05"],
            "close": [10.0, 10.0, 10.0, 12.0, 5.0], "pct_chg": [0, 0, 0, 0, 0],
        })
        with patch.object(jobs, "datetime", wraps=datetime) as clock, \
                patch.object(market_module.market_data, "get_daily_kline", return_value=bars) as kline:
            clock.now.side_effect = lambda tz: datetime(2026, 6, 5, 12, tzinfo=jobs.SHANGHAI).astimezone(tz)
            stats = self.request("POST", STRATEGIES_URL + "/scan-all")
            kline.assert_called_once_with(SYMBOL, days=120, end_date="2026-06-04")
            duplicate = self.request("POST", STRATEGIES_URL + "/scan-all")
        self.assertEqual((stats["checked_strategies"], stats["proposals_created"], stats["orders_executed"]), (2, 1, 1))
        self.assertTrue(all(row["bar_date"] == "2026-06-04" for row in stats["results"]))
        self.assertEqual([row["outcome"] for row in duplicate["results"]], ["DUPLICATE", "DUPLICATE"])
        self.assertTrue(all(row["last_checked_at"].endswith("Z") for row in self.request("GET", STRATEGIES_URL)))
        with self.sessions() as db:
            proposal, = db.scalars(select(TradeProposal)).all()
            order, = db.scalars(select(TradeOrder)).all()
            alerts = db.scalars(select(MonitorAlert.alert_type).order_by(MonitorAlert.id)).all()
            self.assertEqual((proposal.source, proposal.status, proposal.suggested_quantity), ("STRATEGY", "PENDING", 400))
            self.assertEqual((order.side, order.quantity, order.fill_price), ("BUY", 400, 12.0))
            self.assertEqual(alerts, ["RULE_PROPOSAL", "RULE_EXECUTED"])

    def test_strategy_paper_auto_block_becomes_pending_proposal(self):
        self.create_strategy(execution_mode="PAPER_AUTO", stock_name="ST测试")
        bars = pd.DataFrame({"date": ["2025-06-02", "2025-06-03", "2025-06-04"], "close": [10, 10, 12]})
        with patch.object(market_module.market_data, "get_daily_kline", return_value=bars):
            scan = self.request("POST", STRATEGIES_URL + "/scan-all")
        self.assertEqual((scan["proposals_created"], scan["orders_executed"]), (1, 0))
        with self.sessions() as db:
            proposal = db.scalar(select(TradeProposal))
            self.assertEqual((proposal.status, proposal.risk_passed, proposal.risk_level), ("PENDING", False, "BLOCK"))
            self.assertIsNone(db.scalar(select(TradeOrder.id)))

    def test_paper_fill_rolls_back_when_scan_commit_fails(self):
        self.create_strategy(execution_mode="PAPER_AUTO")
        bars = pd.DataFrame({"date": ["2025-06-02", "2025-06-03", "2025-06-04"], "close": [10, 10, 12]})
        with self.sessions() as db, patch.object(market_module.market_data, "get_daily_kline", return_value=bars), \
                patch.object(db, "commit", side_effect=RuntimeError("cannot commit scan")):
            with self.assertRaisesRegex(RuntimeError, "cannot commit scan"):
                jobs.scan_deployed_strategies(db)
        with self.sessions() as db:
            self.assertEqual(db.get(AccountState, 1).cash, 500_000)
            self.assertIsNone(db.scalar(select(TradeOrder.id)))
            self.assertIsNone(db.scalar(select(MonitorAlert.id)))

    def test_macd_bollinger_and_rsi_signal_rules(self):
        cases = (
            ("macd_volume", {"macd_dif": 0, "macd_dea": 1}, {"macd_dif": 2, "macd_dea": 1, "vol_ratio5": 1.2}, "BUY"),
            ("macd_volume", {"macd_dif": 2, "macd_dea": 1}, {"macd_dif": 0, "macd_dea": 1, "vol_ratio5": 1.0}, "SELL"),
            ("boll_reversion", {}, {"close": 10.1, "boll_lower": 10, "boll_upper": 14, "rsi14": 35}, "BUY"),
            ("boll_reversion", {}, {"close": 12, "boll_lower": 10, "boll_upper": 14, "rsi14": 70}, "SELL"),
            ("rsi_trend", {}, {"close": 11, "ma60": 10, "rsi14": 42}, "BUY"),
            ("rsi_trend", {}, {"close": 9, "ma60": 10, "rsi14": 50}, "SELL"),
        )
        for strategy_id, prev, latest, expected in cases:
            with self.subTest(strategy=strategy_id, signal=expected):
                indicators = pd.DataFrame([prev, {"close": 10, "rsi14": 50, **latest}])
                with patch.object(jobs, "compute_indicators", return_value=indicators):
                    signal, _ = jobs._latest_strategy_signal(indicators, strategy_id, {})
                self.assertEqual(signal, expected)

    def test_journal_crud_and_ai_review_with_and_without_model(self):
        note = self.request("POST", "/api/journal", 201, json={
            "category": "MISTAKE", "title": "不追高", "content": "写清计划", "symbol": SYMBOL,
        })
        self.assertTrue(note["created_at"].endswith("Z"))
        self.request("POST", "/api/journal", 422, json={"title": "x", "content": "", "category": "MISTAKE"})
        preview = self.request("POST", "/api/journal/ai-review", json={"auto_save": False})
        self.assertEqual(preview["model_used"], "rule-engine")
        self.assertIn("不追高", preview["review"])
        self.assertIsNone(preview["memory"])
        self.llm.return_value = Mock()
        with patch.object(platform_routes, "_chat", return_value="## 复盘\n记录入场依据") as chat:
            review = self.request("POST", "/api/journal/ai-review", json={"symbol": SYMBOL, "text": "偏离计划"})
        self.assertIn("偏离计划", chat.call_args.args[-1])
        self.assertEqual(review["memory"]["source"], "AI_REVIEW")
        self.assertEqual(review["memory"]["content"], review["review"])
        self.assertEqual(self.request("GET", "/api/journal"), [review["memory"], note])
        self.request("DELETE", f"/api/journal/{note['id']}")
        self.request("DELETE", f"/api/journal/{note['id']}", 404)

    def test_radar_route_and_both_team_roles(self):
        with patch.object(market_module.market_data, "get_market_radar", return_value=RADAR), \
                patch.object(market_module.market_data, "get_ashare_master_list", return_value=[]), \
                patch.object(orchestrator, "_build_client", return_value=None):
            self.assertEqual(self.request("GET", "/api/market/radar"), RADAR)
            with self.sessions() as db:
                result = tools.tool_get_market_radar(db)
                self.assertEqual(result["data"], RADAR)
                self.assertEqual(result["artifact"]["artifact_type"], "market_radar")
            for mention, role in (("行情与技术专家", "tech_analyst"), ("选股专家", "screener_agent")):
                created = self.request("POST", "/api/team/sessions", 201)
                response = self.client.post(f"/api/team/sessions/{created['id']}/chat", json={
                    "message": f"@{mention} 查看市场情绪和板块龙头",
                })
                self.assertEqual(response.status_code, 200, response.text)
                events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                radar_call, = [ev for ev in events if ev.get("tool") == "get_market_radar" and "args" in ev]
                self.assertEqual(radar_call["role"], role)

    def test_latest_five_journal_memories_reach_manager_and_risk_officer(self):
        for i in range(6):
            self.request("POST", "/api/journal", 201, json={"title": f"纪律{i}", "content": f"规则{i}"})
        session = self.request("POST", "/api/team/sessions", 201)
        with patch.object(market_module.market_data, "get_ashare_master_list", return_value=[]), \
                patch.object(orchestrator, "_build_client", return_value=None), \
                patch.object(orchestrator, "_completion", new_callable=AsyncMock, return_value="") as completion:
            response = self.client.post(f"/api/team/sessions/{session['id']}/chat", json={
                "message": "查看我的模拟持仓和风险",
            })
        self.assertEqual(response.status_code, 200, response.text)
        prompts = [(call.args[2], call.args[3]) for call in completion.await_args_list]
        manager_prompts = [prompt for system, prompt in prompts if "投研经理" in system]
        risk_prompts = [prompt for system, prompt in prompts if system.startswith("你是多空与风控官")]
        self.assertEqual((len(manager_prompts), len(risk_prompts)), (2, 1))
        for prompt in manager_prompts + risk_prompts:
            self.assertEqual([row["title"] for row in prompt["journal_memories"]], [f"纪律{i}" for i in range(5, 0, -1)])
