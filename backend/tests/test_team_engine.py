from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import deepseek_engine
from app.api import routes
from app.core.database import Base, get_db
from app.data.market_data import market_data
from app.main import app
from app.models.entities import (
    AccountState,
    AppSetting,
    BacktestRun,
    Position,
    RecommendationRecord,
    TeamArtifact,
    TeamMessage,
    TradeOrder,
    TradeProposal,
    WatchlistItem,
)
from app.team import orchestrator, tools


SYMBOL = "600036"
QUOTE = {
    "symbol": SYMBOL,
    "name": "招商银行",
    "industry": "银行",
    "price": 52.2,
    "change_pct": 1.5,
    "pe_ttm": 7.1,
    "pb": 0.9,
    "turnover_rate": 0.4,
}
INDICATORS = {
    "trend": "震荡偏多",
    "macd_signal": "金叉",
    "rsi14": 57.0,
    "support_20d": 47.6,
    "resistance_20d": 53.1,
}
BACKTEST_RESULT = {
    "symbol": SYMBOL,
    "stock_name": QUOTE["name"],
    "strategy_id": "dual_ma",
    "initial_capital": 200_000.0,
    "start_date": "2026-01-05",
    "end_date": "2026-05-29",
    "total_return_pct": 11.5,
    "annual_return_pct": 25.3,
    "benchmark_return_pct": 9.8,
    "max_drawdown_pct": 6.3,
    "sharpe_ratio": 1.2,
    "win_rate_pct": 66.7,
    "profit_loss_ratio": 1.3,
    "total_trades": 6,
    "equity_curve": [{"date": "2026-05-29", "equity": 223_000.0}],
    "trades": [{"date": "2026-01-06", "side": "BUY", "quantity": 100}],
}


class TeamEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session_factory = sessionmaker(bind=engine, autoflush=False)
        with self.session_factory.begin() as db:
            db.add(AccountState(id=1, cash=500_000.0))
            db.add_all([
                AppSetting(key="block_st_stocks", value="true"),
                AppSetting(key="max_single_position_pct", value="0.20"),
                AppSetting(key="max_total_position_pct", value="0.80"),
            ])

        def test_db():
            with self.session_factory() as db:
                yield db

        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.enterContext(patch.object(orchestrator, "_build_client", return_value=None))
        self.enterContext(patch("app.agents.deepseek_engine._build_client", return_value=None))
        self.quote = self.enterContext(patch.object(market_data, "get_stock_info", return_value=QUOTE))
        self.master = self.enterContext(patch.object(market_data, "get_ashare_master_list", return_value=[]))
        self.search = self.enterContext(patch.object(market_data, "search_stocks", return_value=[QUOTE]))
        self.kline = Mock(empty=False)
        self.get_kline = self.enterContext(
            patch.object(market_data, "get_daily_kline", return_value=self.kline)
        )
        self.get_news = self.enterContext(
            patch.object(market_data, "get_stock_news", return_value=[{"title": "业绩公告"}])
        )
        self.enterContext(patch.object(tools, "summarize_latest_indicators", return_value=INDICATORS))
        self.backtest = self.enterContext(patch.object(tools, "run_ashare_backtest", return_value=BACKTEST_RESULT))

    def create_session(self, title: str | None = None) -> dict:
        kwargs = {"json": {"title": title}} if title is not None else {}
        response = self.client.post("/api/team/sessions", **kwargs)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def chat(self, session_id: int, message: str) -> list[tuple[str, dict]]:
        response = self.client.post(f"/api/team/sessions/{session_id}/chat", json={"message": message})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/event-stream", response.headers["content-type"])
        self.assertEqual(response.headers["cache-control"], "no-cache")
        self.assertEqual(response.headers["connection"], "keep-alive")
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        self.assertTrue(response.text.endswith("\n\n"))
        events = []
        for frame in response.text[:-2].split("\n\n"):
            event, data = frame.splitlines()
            self.assertTrue(event.startswith("event: "))
            self.assertTrue(data.startswith("data: "))
            events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
        return events

    def test_stock_snapshot_resolves_name_and_builds_card(self) -> None:
        with self.session_factory() as db:
            result = tools.tool_get_stock_snapshot(db, "招商银行")

        self.assertEqual(set(result), {"summary", "data", "card", "artifact"})
        self.assertEqual(result["card"]["type"], "stock_snapshot")
        self.assertEqual(result["card"]["title"], "招商银行(600036)")
        self.assertEqual(result["card"]["data"], result["data"])
        self.assertEqual(result["artifact"]["ref_id"], SYMBOL)
        for key in ("symbol", "price", "change_pct", "pe_ttm", "pb", "turnover_rate"):
            self.assertEqual(result["data"][key], QUOTE[key])
        for key, value in INDICATORS.items():
            self.assertEqual(result["data"][key], value)
        self.assertEqual(result["data"]["news_titles"], ["业绩公告"])
        self.search.assert_called_once()
        self.get_kline.assert_called_once_with(SYMBOL, days=120)
        self.get_news.assert_called_once_with(SYMBOL, limit=5)

    def test_watchlist_add_is_idempotent_and_list_enriches_quote(self) -> None:
        with self.session_factory() as db:
            tools.tool_manage_watchlist(db, "add", SYMBOL)
            tools.tool_manage_watchlist(db, "add", SYMBOL)
            self.assertEqual(db.query(WatchlistItem).count(), 1)
            self.quote.reset_mock()
            items = tools.tool_manage_watchlist(db)["data"]["items"]
            self.assertEqual(items[0]["symbol"], SYMBOL)
            self.quote.assert_called_once_with(SYMBOL)
            self.assertEqual(items[0]["price"], QUOTE["price"])
            tools.tool_manage_watchlist(db, "remove", SYMBOL)
            self.assertEqual(db.query(WatchlistItem).count(), 0)

    def test_chat_resolves_master_list_stock_name_for_investment_question(self) -> None:
        self.master.return_value = [
            {"symbol": "600000", "name": "有研"},
            {"symbol": "600206", "name": "有研新材"},
        ]
        self.quote.return_value = {**QUOTE, "symbol": "600206", "name": "有研新材"}
        session_id = self.create_session()["id"]
        unrelated_plan = {"tasks": [
            {"agent": "risk_officer", "tool": "get_portfolio_status", "args": {}},
        ]}
        with patch.object(orchestrator, "_completion", side_effect=[json.dumps(unrelated_plan), "", "", ""]):
            events = self.chat(session_id, "有研新材现在值得买吗？")
        call = next(data for event, data in events if event == "tool_call")
        self.assertEqual((call["role"], call["tool"], call["args"]), (
            "tech_analyst", "get_stock_snapshot", {"query_or_symbol": "600206"},
        ))
        self.quote.assert_called_once_with("600206")
        self.master.assert_called_once_with()
        self.search.assert_not_called()

    def test_chat_fast_path_adds_lists_and_removes_watchlist_without_llm(self) -> None:
        session_id = self.create_session()["id"]
        self.quote.return_value = {**QUOTE, "symbol": "600206", "name": "有研新材"}
        with (
            patch.object(orchestrator, "_build_client", return_value=Mock()) as build,
            patch.object(orchestrator, "_completion", return_value="") as complete,
        ):
            for prompt, args in (
                ("把 600206 加入我的自选股", {"action": "add", "symbol": "600206"}),
                ("看看我现在的自选股有哪些", {"action": "list"}),
                ("从自选股移除 600206", {"action": "remove", "symbol": "600206"}),
            ):
                with self.subTest(prompt=prompt):
                    events = self.chat(session_id, prompt)
                    calls = [data for event, data in events if event == "tool_call"]
                    self.assertEqual([(item["role"], item["tool"], item["args"]) for item in calls], [
                        ("tech_analyst", "manage_watchlist", args),
                    ])
                    self.assertEqual(calls[0]["summary"], "处理自选股")
                    result = next(data for event, data in events if event == "tool_result")
                    self.assertFalse(result["error"])
                    manager = events[-2][1]
                    self.assertEqual(manager["sender_role"], "manager")
                    if args["action"] == "list":
                        self.assertEqual([item["symbol"] for item in result["data"]["items"]], ["600206"])
                        self.assertIn("1 只", manager["content"])
        build.assert_not_called()
        complete.assert_not_called()
        self.master.assert_not_called()
        with self.session_factory() as db:
            self.assertEqual(db.query(WatchlistItem).count(), 0)

    def test_chat_fast_path_resolves_whitespace_in_stock_name_for_quote(self) -> None:
        self.master.return_value = [{"symbol": "600206", "name": "有研新材"}]
        session_id = self.create_session()["id"]
        for price, expected in ((52.2, "行情已查到"), (0, "暂未取得有效报价")):
            with self.subTest(price=price), patch.object(orchestrator, "_completion", return_value="") as complete:
                self.quote.return_value = {**QUOTE, "symbol": "600206", "name": "有研新材", "price": price}
                events = self.chat(session_id, "请问有研 新材现在多少钱？")
                call = next(data for event, data in events if event == "tool_call")
                self.assertEqual((call["role"], call["tool"], call["args"]), (
                    "tech_analyst", "get_stock_snapshot", {"query_or_symbol": "600206"},
                ))
                self.assertIn(expected, events[-2][1]["content"])
                complete.assert_not_called()

    def test_chat_keeps_manager_planning_for_quote_and_backtest(self) -> None:
        session_id = self.create_session()["id"]
        with patch.object(orchestrator, "_completion", return_value="") as complete:
            events = self.chat(session_id, f"请问 {SYMBOL} 现在多少钱？再回测双均线策略。")
        self.assertTrue(complete.await_count)
        calls = {data["tool"] for event, data in events if event == "tool_call"}
        self.assertEqual(calls, {"get_stock_snapshot", "run_backtest"})

    def test_chat_requires_an_explicit_watchlist_command(self) -> None:
        session_id = self.create_session()["id"]
        prompts = (
            f"把 {SYMBOL} 加入自选股有什么影响",
            f"把 {SYMBOL} 加入自选股看看",
            f"分析把 {SYMBOL} 加入自选股的风险",
            f"评估将 {SYMBOL} 加入自选股",
            f"假设将 {SYMBOL} 加入自选股",
            f"如果将 {SYMBOL} 加入自选股",
            f"举例将 {SYMBOL} 加入自选股",
            f"比如将 {SYMBOL} 加入自选股",
            f"是否将 {SYMBOL} 加入自选股",
            f"能不能将 {SYMBOL} 加入自选股",
            f"不要将 {SYMBOL} 加入自选股",
            f"把 {SYMBOL} 和 600519 加入自选股",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                plan = self.chat(session_id, prompt)[1][1]
                self.assertEqual(plan["tasks"][0]["args"], {"action": "list"})
        events = self.chat(session_id, f"@行情专家 请把 {SYMBOL} 招商银行加入我的自选股！")
        self.assertEqual(events[1][1]["tasks"][0]["args"], {"action": "add", "symbol": SYMBOL})
        model_plan = {"tasks": [
            {"agent": "tech_analyst", "tool": "manage_watchlist", "args": {"action": "remove", "symbol": SYMBOL}},
        ]}
        with patch.object(orchestrator, "_completion", return_value=json.dumps(model_plan)):
            events = self.chat(session_id, f"从自选股中移除 {SYMBOL} 会有什么影响")
        self.assertEqual(events[1][1]["tasks"][0]["args"], {"action": "list"})
        with self.session_factory() as db:
            self.assertEqual(db.query(WatchlistItem).one().symbol, SYMBOL)
        events = self.chat(session_id, "请从自选股中移除招商银行。")
        self.assertEqual(events[1][1]["tasks"][0]["args"], {"action": "remove", "symbol": SYMBOL})
        with self.session_factory() as db:
            self.assertEqual(db.query(WatchlistItem).count(), 0)

    def test_watchlist_review_uses_trends_and_portfolio_without_generic_stock_calls(self) -> None:
        with self.session_factory.begin() as db:
            db.add(WatchlistItem(symbol=SYMBOL, name=QUOTE["name"]))
        session_id = self.create_session()["id"]
        prompt = "复盘一下我的自选股当前强弱和风险"
        model_plan = {"tasks": [
            {"agent": "screener_agent", "tool": "screen_stocks", "args": {}},
            {"agent": "tech_analyst", "tool": "get_stock_snapshot", "args": {"query_or_symbol": " 自选股 "}},
            {"agent": "strategy_agent", "tool": "run_backtest", "args": {"symbol": "大盘"}},
            {"agent": "risk_officer", "tool": "get_stock_snapshot", "args": {"query_or_symbol": ""}},
        ]}
        with patch.object(tools, "run_quantitative_screener", return_value=[]) as screen:
            fallback_events = self.chat(session_id, prompt)
            with patch.object(orchestrator, "_completion", side_effect=[json.dumps(model_plan), "", "", ""]):
                model_events = self.chat(session_id, prompt)
            for events in (fallback_events, model_events):
                calls = [(data["role"], data["tool"], data["args"]) for event, data in events if event == "tool_call"]
                self.assertEqual(calls, [
                    ("tech_analyst", "manage_watchlist", {"action": "list"}),
                    ("risk_officer", "get_portfolio_status", {}),
                ])
                watchlist, portfolio = [data for event, data in events if event == "tool_result"]
                self.assertFalse(watchlist["error"])
                self.assertFalse(portfolio["error"])
                self.assertEqual(portfolio["data"]["broker_mode"], "人工确认模拟账本")
                item = watchlist["data"]["items"][0]
                self.assertEqual(item["symbol"], SYMBOL)
                self.assertEqual(item["price"], QUOTE["price"])
                self.assertEqual(item["change_pct"], QUOTE["change_pct"])
                for key in ("trend", "rsi14", "support_20d", "resistance_20d"):
                    self.assertEqual(item[key], INDICATORS[key])
                for value in ("招商银行", "52.20", "+1.50%", "震荡偏多", "RSI(14) 57.0", "47.60", "53.10"):
                    self.assertIn(value, watchlist["summary"])
            screen.assert_not_called()
        self.search.assert_not_called()
        self.get_news.assert_not_called()
        self.assertEqual([call.kwargs for call in self.get_kline.call_args_list], [{"days": 60}] * 2)

    def test_watchlist_trend_failure_preserves_other_stocks(self) -> None:
        with self.session_factory.begin() as db:
            db.add_all([
                WatchlistItem(symbol=SYMBOL, name=QUOTE["name"]),
                WatchlistItem(symbol="600519", name="贵州茅台"),
            ])
        self.get_kline.side_effect = [RuntimeError("unavailable"), self.kline]
        with self.session_factory() as db:
            result = tools.tool_manage_watchlist(db)
        first, second = result["data"]["items"]
        self.assertEqual(first["price"], QUOTE["price"])
        self.assertIsNone(first["trend"])
        self.assertEqual(second["trend"], INDICATORS["trend"])

    def test_duplicate_snapshot_reuses_summary_without_a_second_card_or_artifact(self) -> None:
        session_id = self.create_session()["id"]
        plan = {"tasks": [
            {"agent": "tech_analyst", "tool": "get_stock_snapshot", "args": {"query_or_symbol": SYMBOL}},
            {"agent": "risk_officer", "tool": "get_stock_snapshot", "args": {"query_or_symbol": f" {SYMBOL}.SH "}},
        ]}
        with patch.object(orchestrator, "_completion", side_effect=[json.dumps(plan), "", "", ""]) as complete:
            events = self.chat(session_id, f"分析 {SYMBOL} 的技术面和风险")
        self.get_news.assert_called_once_with(SYMBOL, limit=5)
        self.assertEqual(sum(event == "tool_call" for event, _ in events), 1)
        first, second = [data for event, data in events if event == "tool_result"]
        self.assertEqual(first["summary"], second["summary"])
        self.assertEqual(complete.call_args_list[2].args[3]["tool_summary"], first["summary"])
        self.assertIsNotNone(first["card"])
        self.assertIsNone(second["card"])
        self.assertEqual(sum(event == "artifact" for event, _ in events), 1)
        detail = self.client.get(f"/api/team/sessions/{session_id}").json()
        self.assertEqual(len(detail["artifacts"]), 1)
        self.assertEqual(sum(len(message["cards"]) for message in detail["messages"]), 1)

    def test_stock_report_cleans_list_valued_llm_text(self) -> None:
        bull = [" 需求回升 ", "", "2. 量能改善", None]
        bear = ["估值偏高", "2、板块波动"]
        self.assertEqual(deepseek_engine._to_clean_text(bull), "1. 需求回升\n2. 量能改善")
        self.assertEqual(deepseek_engine._to_clean_text(bear), "1. 估值偏高\n2、板块波动")
        with (
            self.session_factory() as db,
            patch.object(deepseek_engine, "_build_client", return_value=Mock()),
            patch.object(deepseek_engine, "_chat", side_effect=[
                json.dumps({"technical_summary": ["量价平稳"]}),
                json.dumps({"bull_thesis": bull, "bear_thesis": bear}),
                json.dumps({"final_verdict": ["留意量能"], "risk_warnings": ["波动风险"]}),
            ]) as complete,
        ):
            report = deepseek_engine.analyze_stock_with_agents(db, SYMBOL, QUOTE["name"], INDICATORS, QUOTE, [])
        self.assertEqual(report["technical_summary"], "1. 量价平稳")
        self.assertEqual(report["bull_thesis"], "1. 需求回升\n2. 量能改善")
        self.assertEqual(report["bear_thesis"], "1. 估值偏高\n2、板块波动")
        self.assertEqual(report["final_verdict"], "1. 留意量能")
        self.assertEqual(report["risk_warnings"], "1. 波动风险")
        self.assertIn(report["bull_thesis"], complete.call_args_list[2].args[3])

    def test_screener_ranks_and_persists_recommendations(self) -> None:
        candidates = [{**QUOTE, "quant_score": 84, "match_reasons": ["低估值"]}]
        with patch.object(tools, "run_quantitative_screener", return_value=candidates) as screen:
            with self.session_factory() as db:
                result = tools.tool_screen_stocks(db, top_n=1)
                record = db.query(RecommendationRecord).one()
                pick = result["card"]["data"]["picks"][0]
                self.assertEqual(result["card"]["type"], "screener_result")
                self.assertEqual((pick["symbol"], pick["ai_score"]), (SYMBOL, 84))
                self.assertEqual((record.symbol, record.ai_score, record.reason), (SYMBOL, 84, "低估值"))
                self.assertEqual(record.strategy_tag, result["data"]["preset_name"])
        screen.assert_called_once_with(preset_id="value_quality", limit=20)

    def test_pending_proposals_record_real_risk_without_executing(self) -> None:
        with self.session_factory() as db:
            db.add(Position(
                symbol=SYMBOL,
                name=QUOTE["name"],
                quantity=200,
                available_quantity=0,
                avg_cost=50.0,
                last_price=52.2,
                last_buy_date=date.today().isoformat(),
            ))
            db.commit()
            buy = tools.tool_propose_trade(db, SYMBOL, "buy", price=0, quantity=199)["card"]["data"]
            sell = tools.tool_propose_trade(db, SYMBOL, "SELL")["card"]["data"]
            portfolio = tools.tool_get_portfolio_status(db)["data"]

            self.assertEqual((buy["status"], buy["risk_level"]), ("PENDING", "PASS"))
            self.assertEqual(buy["suggested_price"], QUOTE["price"])
            self.assertEqual(buy["suggested_quantity"], 100)
            self.assertFalse(sell["risk_passed"])
            self.assertEqual((sell["status"], sell["risk_level"]), ("PENDING", "BLOCK"))
            blocked_rules = [check["rule"] for check in sell["risk_checks"] if check["status"] == "BLOCK"]
            self.assertIn("T+1 可卖股数", blocked_rules)
            self.assertEqual(portfolio["pending_proposals_count"], 2)
            self.assertEqual(portfolio["positions"][0]["available_quantity"], 0)
            self.assertEqual(db.get(TradeProposal, sell["id"]).risk_level, "BLOCK")
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual(db.get(AccountState, 1).cash, 500_000.0)
            self.assertEqual(db.query(Position).one().quantity, 200)

    def test_sell_proposal_unlocks_prior_day_shares_before_risk_check(self) -> None:
        with self.session_factory() as db:
            position = Position(
                symbol=SYMBOL, name=QUOTE["name"], quantity=200, available_quantity=0,
                avg_cost=50.0, last_price=52.2, last_buy_date=(date.today() - timedelta(days=1)).isoformat(),
            )
            db.add(position)
            db.commit()

            proposal = tools.tool_propose_trade(db, SYMBOL, "SELL", quantity=200)["data"]
            check = next(item for item in proposal["risk_checks"] if item["rule"] == "T+1 可卖股数")
            self.assertEqual(check["status"], "PASS")
            self.assertEqual(position.available_quantity, 200)
            self.assertEqual(position.quantity, 200)
            self.assertEqual(db.query(TradeOrder).count(), 0)

    def test_chat_does_not_propose_hypothetical_trades(self) -> None:
        session_id = self.create_session()["id"]
        for qualifier in ("举例", "例子", "假设", "假如", "如果", "比如", "演示", "模拟看看"):
            with self.subTest(qualifier=qualifier):
                plan = self.chat(session_id, f"买入 {SYMBOL} 100股作{qualifier}")[1][1]
                self.assertNotIn("propose_trade", [task["tool"] for task in plan["tasks"]])
        with self.session_factory() as db:
            self.assertEqual(db.query(TradeProposal).count(), 0)

    def test_chat_parses_comma_grouped_trade_quantities(self) -> None:
        session_id = self.create_session()["id"]
        for quantity, shares in (("1,200 股", 1200), ("1,200手", 120_000), ("1,200.5 手", 120_050)):
            with self.subTest(quantity=quantity):
                events = self.chat(session_id, f"卖出 {SYMBOL} {quantity}")
                self.assertEqual(events[1][1]["tasks"][0]["args"]["quantity"], shares)
                result = next(data for event, data in events if event == "tool_result")
                self.assertEqual(result["data"]["suggested_quantity"], shares)

    def test_worker_summaries_include_watchlist_and_holding_details(self) -> None:
        with self.session_factory.begin() as db:
            db.add_all([
                WatchlistItem(symbol=SYMBOL, name=QUOTE["name"]),
                Position(
                    symbol=SYMBOL, name=QUOTE["name"], quantity=200, available_quantity=100,
                    avg_cost=50.0, last_price=52.2, last_buy_date=date.today().isoformat(),
                ),
            ])
        session_id = self.create_session()["id"]
        with patch.object(orchestrator, "_completion", side_effect=["", "自选点评", "持仓点评", "经理总结"]) as complete:
            events = self.chat(session_id, "复盘我的自选股和账户持仓")
        summaries = {
            "manage_watchlist": (
                "600036 招商银行，现价 52.20 元，涨跌幅 +1.50%，技术趋势：震荡偏多，"
                "RSI(14) 57.0，20 日支撑 47.60 元、阻力 53.10 元。"
            ),
            "get_portfolio_status": "600036 招商银行，持仓 200 股，T+1 可卖 100 股，均价 50.000 元，浮盈亏 +440.00 元（+4.40%）。",
        }
        detail = self.client.get(f"/api/team/sessions/{session_id}").json()
        for index, (tool, line) in enumerate(summaries.items(), start=1):
            with self.subTest(tool=tool):
                result = next(data for event, data in events if event == "tool_result" and data["tool"] == tool)
                self.assertEqual(result["summary"].splitlines()[1:], [line])
                self.assertEqual(complete.call_args_list[index].args[3]["tool_summary"], result["summary"])
                self.assertEqual(complete.call_args_list[-1].args[3]["workers"][index - 1]["summary"], result["summary"])
                self.assertEqual(detail["messages"][index]["tool_calls"][0]["summary"], result["summary"])

    def test_chat_proposal_surfaces_hard_block_and_cannot_execute(self) -> None:
        self.quote.return_value = {**QUOTE, "name": "ST测试"}
        session_id = self.create_session()["id"]
        events = self.chat(session_id, f"@风控官 请为 {SYMBOL} 创建买入100股的提案")
        messages = [data for event, data in events if event == "message"]
        card = messages[0]["cards"][0]
        self.assertEqual(card["type"], "trade_proposal")
        proposal = card["data"]
        self.assertEqual((proposal["status"], proposal["risk_level"]), ("PENDING", "BLOCK"))
        self.assertFalse(proposal["risk_passed"])
        response = self.client.post(f"/api/trades/proposals/{proposal['id']}/confirm", json={})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("硬风控拦截", response.json()["detail"])
        with self.session_factory() as db:
            self.assertEqual(db.query(TradeOrder).count(), 0)
            self.assertEqual(db.get(AccountState, 1).cash, 500_000.0)

    def test_proposal_confirmation_preserves_rationale_without_override(self) -> None:
        rationale = "回踩均线后缩量企稳"
        for payload, expected_note in (({}, rationale), ({"note": "  "}, rationale), ({"note": " 自定义备注 "}, "自定义备注")):
            with self.subTest(payload=payload):
                proposal = self.client.post("/api/trades/proposals", json={
                    "symbol": SYMBOL, "side": "BUY", "price": 52.2, "quantity": 100, "rationale": rationale,
                })
                self.assertEqual(proposal.status_code, 200, proposal.text)
                proposal_id = proposal.json()["id"]
                response = self.client.post(f"/api/trades/proposals/{proposal_id}/confirm", json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                overview = self.client.get("/api/trades/overview").json()
                self.assertEqual(overview["orders"][0]["note"], expected_note)
                self.assertEqual(overview["proposals"][0]["status"], "CONFIRMED")
                self.assertEqual(overview["proposals"][0]["rationale"], rationale)

    def test_direct_trade_applies_risk_without_creating_proposals(self) -> None:
        payload = {"symbol": SYMBOL, "side": "BUY", "price": 52.2, "quantity": 100, "rationale": "手动交易理由"}
        self.quote.return_value = {**QUOTE, "name": "ST测试"}
        response = self.client.post("/api/trades/direct", json={**payload, "name": QUOTE["name"]})
        self.assertEqual(response.status_code, 200, response.text)
        blocked = response.json()
        self.assertFalse(blocked["executed"])
        self.assertTrue(any(check["rule"] == "ST/退市风险拦截" and check["status"] == "BLOCK"
                            for check in blocked["risk"]["checks"]))
        self.quote.return_value = QUOTE

        response = self.client.post("/api/trades/direct", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        executed = response.json()
        self.assertTrue(executed["executed"])
        self.assertEqual(executed["account"]["cash"], 494_775.0)
        self.assertEqual(executed["account"]["positions"][0]["available_quantity"], 0)

        response = self.client.post("/api/trades/direct", json={**payload, "side": "SELL"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["executed"])
        self.assertEqual(response.json()["risk"]["checks"][0]["rule"], "T+1 可卖股数")
        overview = self.client.get("/api/trades/overview").json()
        self.assertEqual(overview["proposals"], [])
        self.assertEqual(len(overview["orders"]), 1)
        order = overview["orders"][0]
        self.assertEqual((order["id"], order["proposal_id"], order["note"]),
                         (executed["order_id"], None, payload["rationale"]))

    def test_backtest_api_serializes_params_and_diagnoses_persisted_run_on_demand(self) -> None:
        params = {"fast_window": 5, "slow_window": 20, "stop_loss_pct": 0.08, "take_profit_pct": 0.25}
        with (
            patch.object(routes, "run_ashare_backtest", return_value=BACKTEST_RESULT),
            patch.object(routes, "diagnose_backtest_with_ai", return_value="诊断完成") as diagnose,
        ):
            response = self.client.post("/api/strategies/backtest", json={
                "symbol": SYMBOL, "params": params, "initial_capital": 200_000, "run_ai_diagnosis": False,
            })
            self.assertEqual(response.status_code, 200, response.text)
            run = response.json()
            self.assertEqual(run["params"], params)
            self.assertEqual(run["ai_diagnosis"], "")
            self.assertEqual(run["equity_curve"], BACKTEST_RESULT["equity_curve"])
            diagnose.assert_not_called()

            response = self.client.post(f"/api/strategies/runs/{run['id']}/diagnose")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {"id": run["id"], "ai_diagnosis": "诊断完成"})
            diagnose.assert_called_once()
            self.assertEqual(diagnose.call_args.args[1], {
                key: value for key, value in BACKTEST_RESULT.items() if key != "equity_curve"
            })

        listed_run = self.client.get("/api/strategies/runs").json()["items"][0]
        self.assertEqual(listed_run["params"], params)
        self.assertEqual(listed_run["ai_diagnosis"], "诊断完成")

    def test_backtest_diagnosis_returns_404_for_missing_run(self) -> None:
        with patch.object(routes, "diagnose_backtest_with_ai") as diagnose:
            response = self.client.post("/api/strategies/runs/999/diagnose")
        self.assertEqual(response.status_code, 404, response.text)
        diagnose.assert_not_called()

    def test_recommendation_stats_exclude_picks_before_t1(self) -> None:
        with self.session_factory.begin() as db:
            pick = RecommendationRecord(
                symbol=SYMBOL, name=QUOTE["name"], recommend_date=date.today().isoformat(),
                recommend_price=52.2, ai_score=88, reason="量价配合", current_return_pct=-3,
            )
            db.add(pick)
        data = self.client.get("/api/recommendations").json()
        self.assertEqual(data["stats"]["evaluated_after_t1"], 0)
        self.assertEqual((data["items"][0]["ai_score"], data["items"][0]["reason"]), (88, "量价配合"))

        with self.session_factory.begin() as db:
            db.add(RecommendationRecord(
                symbol=SYMBOL, name=QUOTE["name"], recommend_date=(date.today() - timedelta(days=2)).isoformat(),
                recommend_price=52.2, return_t1=1.0, current_return_pct=2.0,
            ))
        stats = self.client.get("/api/recommendations").json()["stats"]
        self.assertEqual(stats, {"total_count": 2, "evaluated_after_t1": 1, "win_rate_pct": 100.0, "avg_return_pct": 2.0})

    def test_roster_and_session_crud(self) -> None:
        with self.session_factory.begin() as db:
            db.add_all([
                AppSetting(key="llm_api_key", value="unused-test-key"),
                AppSetting(key="llm_fast_model", value="test-fast"),
                AppSetting(key="llm_reasoning_model", value="test-reasoning"),
            ])
        roster_response = self.client.get("/api/team/roster")
        self.assertEqual(roster_response.status_code, 200, roster_response.text)
        roster = roster_response.json()
        self.assertEqual(set(roster["roster"]), {
            "manager", "tech_analyst", "screener_agent", "strategy_agent", "risk_officer",
        })
        self.assertTrue(roster["llm_configured"])
        self.assertEqual(roster["llm_fast_model"], "test-fast")
        self.assertEqual(roster["llm_reasoning_model"], "test-reasoning")
        self.assertNotIn("unused-test-key", roster_response.text)

        first = self.create_session()
        second = self.create_session("独立会话")
        self.assertEqual(first["title"], "新投研会话")
        self.assertEqual(second["title"], "独立会话")
        sessions = self.client.get("/api/team/sessions").json()
        self.assertEqual([session["id"] for session in sessions], [second["id"], first["id"]])
        detail_url = f"/api/team/sessions/{first['id']}"
        self.assertEqual(self.client.get(detail_url).json(), {"session": first, "messages": [], "artifacts": []})

        self.chat(first["id"], f"查看 {SYMBOL} 行情和技术指标")
        self.assertEqual(self.client.delete(detail_url).status_code, 200)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(self.client.post(f"{detail_url}/chat", json={"message": "你好"}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/team/sessions/{second['id']}").json()["messages"], [])
        with self.session_factory() as db:
            self.assertEqual(db.query(TeamMessage).count(), 0)
            self.assertEqual(db.query(TeamArtifact).count(), 0)

    def test_mention_backtest_stream_persists_run_artifact_and_messages(self) -> None:
        session_id = self.create_session()["id"]
        prompt = f"@策略专家 帮我回测 {SYMBOL} 的双均线策略并说明历史收益"
        events = self.chat(session_id, prompt)
        self.assertEqual([event for event, _ in events], [
            "status", "plan", "agent_start", "tool_call", "tool_result", "artifact", "message", "status", "message", "done",
        ])
        planning, plan, start, _, _, artifact, worker, synthesizing, manager, done = [data for _, data in events]
        self.assertEqual(planning["message"], "正在识别投研请求…")
        self.assertEqual(synthesizing["message"], "投研经理正在汇总专家意见并生成最终结论...")
        self.assertEqual([(task["agent"], task["tool"]) for task in plan["tasks"]], [
            ("strategy_agent", "run_backtest"),
        ])
        self.assertEqual(start["role"], "strategy_agent")
        self.assertEqual(worker["sender_role"], "strategy_agent")
        self.assertEqual(manager["sender_role"], "manager")
        self.assertEqual(done["session_id"], session_id)
        self.assertEqual(artifact["artifact_type"], "backtest_run")

        detail = self.client.get(f"/api/team/sessions/{session_id}").json()
        self.assertEqual(detail["session"]["title"], prompt[:24])
        self.assertEqual(detail["messages"][0]["content"], prompt)
        self.assertEqual(detail["messages"][1:], [worker, manager])
        self.assertEqual(detail["artifacts"], [artifact])
        for row in [detail["session"], *detail["messages"], artifact]:
            self.assertTrue(row["created_at"].endswith("Z"))
        self.assertTrue(detail["session"]["updated_at"].endswith("Z"))
        self.assertEqual(worker["cards"][0]["data"]["total_return_pct"], 11.5)
        self.assertEqual(worker["tool_calls"][0]["tool"], "run_backtest")
        with self.session_factory() as db:
            run = db.get(BacktestRun, int(artifact["ref_id"]))
            self.assertEqual(run.initial_capital, 200_000.0)
            self.assertEqual(run.total_return_pct, 11.5)
            self.assertEqual(json.loads(run.params_json)["stop_loss_pct"], 0.08)
        self.get_kline.assert_called_once_with(SYMBOL, days=180)
        self.assertEqual(self.backtest.call_args.kwargs["initial_capital"], 200_000.0)

    def test_backtest_preserves_default_stop_loss_unless_explicitly_overridden(self) -> None:
        with self.session_factory() as db:
            for overrides, stop_loss in (({}, 0.07), ({"stop_loss_pct": 0.0}, 0.0), ({}, 0.07)):
                result = tools.tool_run_backtest(db, SYMBOL, strategy_id="macd_volume", **overrides)
                params = self.backtest.call_args.kwargs["params"]
                self.assertEqual(params, {"vol_ratio_min": 1.2, "stop_loss_pct": stop_loss, "take_profit_pct": 0.18})
                run = db.get(BacktestRun, result["data"]["run_id"])
                self.assertEqual(json.loads(run.params_json), params)

    def test_tool_error_preserves_stream_and_allows_next_worker(self) -> None:
        session_id = self.create_session()["id"]
        self.quote.side_effect = RuntimeError("upstream fixture failure")
        events = self.chat(session_id, f"@行情专家 @风控官 复盘 {SYMBOL}")
        kinds = [kind for kind, _ in events]
        self.assertEqual(kinds[-1], "done")
        self.assertIn("agent_start", kinds)
        self.assertEqual(kinds.count("tool_result"), 2)
        results = {data["tool"]: data for kind, data in events if kind == "tool_result"}
        self.assertTrue(results["get_stock_snapshot"]["error"])
        self.assertEqual(results["get_portfolio_status"]["data"]["cash"], 500_000.0)
        roles = [data["sender_role"] for kind, data in events if kind == "message"]
        self.assertEqual(roles, ["tech_analyst", "risk_officer", "manager"])
        self.assertNotIn("artifact", kinds)

    def test_malformed_manager_plan_falls_back_to_deterministic_intent(self) -> None:
        session_id = self.create_session()["id"]
        with (
            patch.object(orchestrator, "_build_client", return_value=Mock()),
            patch.object(orchestrator, "_chat", return_value="无效计划") as llm_chat,
        ):
            events = self.chat(session_id, f"查看 {SYMBOL} 行情和技术指标")
        self.assertTrue(llm_chat.called)
        self.assertEqual(events[1][0], "plan")
        self.assertEqual(events[1][1]["tasks"][0]["tool"], "get_stock_snapshot")
        self.assertIn("artifact", [name for name, _ in events])
        self.assertEqual(events[-1][0], "done")

    def test_model_plan_cannot_bypass_worker_permissions_or_create_unsolicited_proposal(self) -> None:
        with self.session_factory.begin() as db:
            db.add_all([
                AppSetting(key="llm_fast_model", value="test-fast"),
                AppSetting(key="llm_reasoning_model", value="test-reasoning"),
            ])
        plan = {"thought": "模型计划", "tasks": [
            {"agent": "tech_analyst", "tool": "propose_trade", "args": {"symbol": SYMBOL, "side": "BUY"}},
            {"agent": "risk_officer", "tool": "propose_trade", "args": {"symbol": SYMBOL, "side": "BUY"}},
            {"agent": "tech_analyst", "tool": "get_stock_snapshot", "args": {"query_or_symbol": SYMBOL}},
        ]}
        session_id = self.create_session()["id"]
        with (
            patch.object(orchestrator, "_build_client", return_value=Mock()),
            patch.object(orchestrator, "_chat", side_effect=[
                RuntimeError("reasoning fixture failure"), json.dumps(plan), "专家分析", "经理总结",
            ]) as llm_chat,
        ):
            events = self.chat(session_id, f"{SYMBOL} 现在适合买入吗？")
        self.assertEqual(events[1][1]["thought"], "模型计划")
        self.assertEqual([task["tool"] for task in events[1][1]["tasks"]], ["get_stock_snapshot"])
        self.assertEqual([call.args[1] for call in llm_chat.call_args_list], [
            "test-reasoning", "test-fast", "test-fast", "test-reasoning",
        ])
        with self.session_factory() as db:
            self.assertEqual(db.query(TradeProposal).count(), 0)
            self.assertEqual(db.query(TradeOrder).count(), 0)

    def test_deleting_session_during_stream_leaves_no_orphans(self) -> None:
        session_id = self.create_session()["id"]

        async def delete_during_stream() -> list[str]:
            with self.session_factory() as db:
                events = orchestrator.stream_team_chat(db, session_id, f"查看 {SYMBOL} 行情")
                received = []
                async for event in events:
                    received.append(event["event"])
                    if event["event"] == "tool_call":
                        response = self.client.delete(f"/api/team/sessions/{session_id}")
                        self.assertEqual(response.status_code, 200, response.text)
                return received

        received = asyncio.run(delete_during_stream())
        self.assertIn("tool_call", received)
        self.assertEqual(received[-1], "done")
        with self.session_factory() as db:
            self.assertEqual(db.query(TeamMessage).count(), 0)
            self.assertEqual(db.query(TeamArtifact).count(), 0)


if __name__ == "__main__":
    unittest.main()
