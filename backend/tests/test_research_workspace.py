from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.team_routes import team_router
from app.core.database import Base, create_database_engine, get_db
from app.models.entities import GuardianAccount, MonitorRule
from app.team.research_plan import plan_research


def parse_frames(response):
    return [(event.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
            for frame in response.text.strip().split("\n\n")
            for event, data in [frame.split("\n", 1)]]


def frozen_data(symbol="600519"):
    from app.data.daily_snapshot import snapshot_id

    start = date(2024, 1, 1)
    bars = []
    while len(bars) < 105:
        if start.weekday() < 5:
            index = len(bars)
            close = 20 + index / 10
            bars.append({"date": start.isoformat(), "open": close - 0.04, "high": close + 0.01,
                         "low": close - 0.1, "close": close, "volume": 4000 if index % 9 == 0 else 1000})
        start += timedelta(days=1)
    result = {"symbol": symbol, "bars": bars, "source": "固定测试行情", "volume_unit": "股", "adjustment": "qfq",
              "as_of": "2024-05-25T15:00:00+08:00", "requested_end": bars[-1]["date"],
              "fetched_start": bars[0]["date"], "fetched_end": bars[-1]["date"], "missing_dates": [],
              "invalid_dates": [], "calendar_start": bars[0]["date"], "calendar_end": bars[-1]["date"],
              "calendar_source": "固定测试日历"}
    result["snapshot_id"] = snapshot_id(result)
    return result


class ResearchWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_database_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        app = FastAPI()
        app.include_router(team_router)

        def db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = db
        self.client = TestClient(app)
        self.sid = self.client.post("/api/team/sessions", json={}).json()["id"]
        self.base = f"/api/team/sessions/{self.sid}"

    def tearDown(self):
        self.client.close()
        self.engine.dispose()

    def send(self, text, **extras):
        req = self.client.post(f"{self.base}/chat", json={"message": text, "workspace": True, **extras})
        self.assertEqual(req.status_code, 200, req.text)
        frames = parse_frames(req)
        self.assertEqual(frames[-1][0], "done")
        return frames

    def artifact(self, text, **extras):
        return next(data for name, data in self.send(text, **extras) if name == "artifact")

    def test_date_hold_window_and_cost_fields_remain_independent(self):
        plan = plan_research("2024-01-01 到 2024-12-31，茅台 5 日线上穿 20 日线买入，只用 20% 仓位，初始资金 10 万，持有 10 个交易日")
        self.assertEqual(plan["action"], "strategy_draft")
        spec = plan["spec"]
        self.assertEqual((spec["start_date"], spec["end_date"]), ("2024-01-01", "2024-12-31"))
        self.assertEqual(spec["hold_days"], 10)
        self.assertEqual(spec["position_pct"], 20)
        self.assertEqual(spec["initial_capital"], 100000)
        self.assertEqual(spec["conditions"], [{"kind": "ma_cross_up", "fast": 5, "slow": 20}])
        chart = plan_research("看贵州茅台 2024 年 1 月 1 日到 6 月 30 日的日K，加20日均线")
        self.assertEqual(chart["spec"]["end_date"], "2024-06-30")

    def test_direct_lookup_sets_scope_without_reusing_another_stocks_chart(self):
        first = frozen_data()
        second = frozen_data("000001")
        with patch("app.quant.daily_research.load_snapshot", side_effect=[first, second]) as fetch:
            self.artifact("茅台 2024-03-01 到 2024-03-05 的日K")
            data = self.artifact("它这段走势怎么样", focus_symbol="000001", focus_days=20,
                                 focus_range={"start_date": "2024-04-01", "end_date": "2024-04-19"})["payload"]
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(data["spec"]["symbol"], "000001")
        self.assertEqual((data["metadata"]["actual_start"], data["metadata"]["actual_end"]),
                         ("2024-04-01", "2024-04-19"))
        compare = plan_research("和五粮液比一比", focus_symbol="000001", focus_range={"recent_bars": 20})
        self.assertEqual((compare["symbols"], compare["range"]), (["000001", "000858"], {"recent_bars": 20}))
        override = plan_research("看五粮液最近5天的走势", focus_symbol="000001", focus_range={"recent_bars": 20})
        self.assertEqual((override["spec"]["symbol"], override["spec"]["recent_bars"]), ("000858", 5))
        shorter = plan_research("这只股票最近20个交易日走势怎么样？", focus_symbol="000001",
                                focus_range={"start_date": "2024-01-01", "end_date": "2024-06-30"})
        self.assertEqual(shorter["spec"]["recent_bars"], 20)
        self.assertNotIn("start_date", shorter["spec"])
        self.assertEqual(plan_research("今天市场有哪些变化？", focus_symbol="000001")["action"], "market")

    def test_direct_lookup_profile_keeps_facts_and_unknowns(self):
        profile = {"name": "测试银行", "exchange": "深交所", "board": "主板", "industry": "银行",
                   "listing_date": None, "profile_source": "测试目录"}
        with patch("app.data.stock_lookup.stock_profile", return_value=profile) as fetch:
            data = self.artifact("它属于哪个行业？", focus_symbol="000001")["payload"]
        fetch.assert_called_once_with("000001")
        self.assertEqual(data["example"][0]["所属行业"], "银行")
        self.assertEqual(data["missing"], ["上市日期"])
        invalid = self.client.post(f"{self.base}/chat", json={"workspace": True, "message": "看走势",
                                   "focus_symbol": "000001", "focus_range": {"start_date": "2025-01-01",
                                   "end_date": "2024-01-01"}})
        self.assertEqual(invalid.status_code, 422)

    def test_direct_chart_returns_public_daily_data_without_creating_a_chat_turn(self):
        from app.api.stock_chart import stock_chart_router

        self.client.app.include_router(stock_chart_router)
        with patch("app.quant.daily_research.load_snapshot", return_value=frozen_data()):
            response = self.client.get("/api/stocks/600519/chart?days=20")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(len(data["bars"]), 20)
        self.assertIsNotNone(data["bars"][0]["ma20"])
        self.assertEqual(data["metadata"]["source"], "固定测试行情")
        self.assertEqual(data["bars"][-1]["date"], data["metadata"]["actual_end"])
        self.assertEqual(self.client.get(self.base).json()["messages"], [])
        self.assertEqual(self.client.get("/api/stocks/600519/chart?days=0").status_code, 422)

    def test_chart_to_signal_to_simulation_to_comparison_uses_same_snapshot(self):
        fixture = frozen_data()
        with patch("app.quant.daily_research.load_snapshot", return_value=fixture) as fetch:
            chart = self.artifact("茅台 2024-03-01 到 2024-05-20 的日K，叠加20日均线",
                                  client_request_id="chart-1")
            payload = chart["payload"]
            self.assertEqual(payload["kind"], "kline", payload)
            self.assertNotIn("snapshot", payload)
            self.assertIsNotNone(payload["bars"][0]["ma20"])
            self.assertEqual(self.artifact("刷新", client_request_id="chart-1")["id"], chart["id"])
            event = self.artifact("收盘突破此前20日最高价，且成交量超过此前5日均量1.5倍之后会怎样？",
                                  artifact_id=chart["id"])
            self.assertEqual(event["payload"]["kind"], "event_study", event)
            self.assertGreater(event["payload"]["event_study"]["signal_count"], 0)
            draft = self.artifact("次日开盘买，持有五个交易日，第五天收盘卖，仓位30%，本金10万", artifact_id=event["id"])
            self.assertEqual(draft["payload"]["kind"], "strategy_draft", draft)
            run = self.artifact("运行这条策略", artifact_id=draft["id"], run_spec=draft["payload"]["spec"])
            self.assertEqual(run["payload"]["kind"], "strategy", run)
            self.assertGreater(run["payload"]["backtest"]["metrics"]["closed_trades"], 0)
            variant = self.artifact("把量能门槛改成 5 倍", artifact_id=run["id"])
            revised = self.artifact("运行策略", artifact_id=variant["id"], run_spec=variant["payload"]["spec"])
            delta = revised["payload"]["comparison"]
            self.assertTrue(delta["removed_signals"], delta)
            self.assertEqual(delta["before_run_id"], run["payload"]["run_id"])
            self.assertEqual(fetch.call_count, 1)
        saved = self.client.get(self.base).json()["artifacts"]
        self.assertEqual(saved[0]["payload"]["metadata"]["snapshot_id"], revised["payload"]["metadata"]["snapshot_id"])
        self.assertFalse(any("comparison_base" in item["payload"] for item in saved))

    def test_reminder_draft_correction_and_confirmation_are_atomic(self):
        old = self.artifact("茅台比昨收跌3%时提醒我")
        new = self.artifact("改成2%", artifact_id=old["id"])
        with Session(self.engine) as db:
            self.assertEqual(db.query(MonitorRule).count(), 0)
        self.assertEqual(self.client.post(f"{self.base}/research/{old['id']}/confirm").status_code, 409)
        path = f"{self.base}/research/{new['id']}/confirm"
        first = self.client.post(path)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), self.client.post(path).json())
        with Session(self.engine) as db:
            row = db.query(MonitorRule).one()
            self.assertEqual(row.threshold, -2)
            self.assertEqual(row.execution_mode, "NOTIFY_ONLY")

    def test_inaccessible_artifact_does_not_leak_across_sessions(self):
        artifact = self.artifact("什么是回撤")
        self.sid = self.client.post("/api/team/sessions", json={}).json()["id"]
        self.base = f"/api/team/sessions/{self.sid}"
        response = self.artifact("看看细节", artifact_id=artifact["id"])
        self.assertEqual(response["payload"]["kind"], "missing")
        self.assertIn("不可用", response["payload"]["summary"])

    def test_unknown_rules_do_not_default_to_a_template(self):
        response = self.artifact("运行未知模板", run_spec={"mode": "strategy", "symbol": "600519",
                                                        "conditions": [{"kind": "made_up"}]})
        self.assertEqual(response["payload"]["kind"], "missing")
        self.assertNotIn("backtest", response["payload"])

    def test_unsupported_inputs_are_not_silently_rewritten(self):
        cases = [
            "回测贵州茅台和五粮液 2024 年：5日线上穿20日线买，持有7个交易日",
            "回测宁德时代 2024 年：5日线上穿20日线且股息率超过3%，次日开盘买入，持有7个交易日",
            "回测平安银行 2024 年：5日线上穿20日线，第三天开盘买入，持有7个交易日",
            "用五粮液的周K回测 2024 年：5日线上穿20日线买入，持有7个交易日",
            "比亚迪 5日线上穿20日线买入，收盘价跌破10日均线或者30日均线就卖出",
            "宁德时代5分钟跌3%提醒我",
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.artifact(case)["payload"]["kind"], "missing")
        self.assertEqual(self.artifact("平安银行涨10%时先不要提醒我，只想知道怎么设置")["payload"]["kind"], "explanation")
        recent = plan_research("截至 2024-06-30 往前六十根茅台的日K，叠加30日均线")
        self.assertEqual(recent["spec"]["recent_bars"], 60)

    def test_chart_selection_is_a_validated_slice_of_the_frozen_chart(self):
        with patch("app.quant.daily_research.load_snapshot", return_value=frozen_data()) as fetch:
            base = self.artifact("茅台 2024-03-01 到 2024-05-20 日K")
            selection = {"start_date": "2024-04-01", "end_date": "2024-04-25", "symbol": "600519"}
            sliced = self.artifact("只看这段K线", artifact_id=base["id"], chart_context=selection)
            self.assertEqual(sliced["payload"]["metadata"]["snapshot_id"], base["payload"]["metadata"]["snapshot_id"])
            self.assertEqual(sliced["payload"]["metadata"]["actual_start"], "2024-04-01")
            invalid = self.artifact("只看这段K线", artifact_id=base["id"], chart_context={**selection, "start_date": "2023-01-01"})
            self.assertEqual(invalid["payload"]["kind"], "missing")
            self.assertEqual(fetch.call_count, 1)

    def test_distinct_reminders_and_cancelled_reminders(self):
        first = self.artifact("茅台比昨收跌3%时提醒我")
        second = self.artifact("五粮液涨5%时提醒我")
        self.artifact("取消这条", artifact_id=second["id"])
        confirmed = self.client.post(f"{self.base}/research/{first['id']}/confirm")
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        cancelled = self.client.post(f"{self.base}/research/{second['id']}/confirm")
        self.assertEqual(cancelled.status_code, 409, cancelled.text)

    def test_idempotent_replay_does_not_return_another_accounts_draft(self):
        with Session(self.engine) as db:
            db.add_all([GuardianAccount(id=1, mode="MANUAL_TRACK", name="账户甲"),
                        GuardianAccount(id=2, mode="MANUAL_TRACK", name="账户乙")])
            db.commit()
        original = self.artifact("把茅台100股记入持仓，成本123元", account_id=1, client_request_id="holding-1")
        self.assertEqual(original["payload"]["kind"], "holding")
        frames = self.send("我的持仓", account_id=2, client_request_id="holding-1")
        self.assertNotIn("artifact", {name for name, _ in frames})
        self.assertNotIn("message", {name for name, _ in frames})

    def test_report_period_filters_using_publication_date_as_separate_field(self):
        from app.data.risk_sources import RiskResult

        def record(period, published):
            return {"details": {"report_period": period, "publish_date": published, "metrics": {"TOTALOPERATEREVE": 123}},
                    "source": "test", "source_url": "https://example.com/"}

        source = RiskResult("OK", events=[
            record("2023-12-31", "2024-04-01"),
            record("2024-03-31", "2024-05-01"),
            record("2024-12-31", "2025-04-01"),
        ])
        with patch("app.team.research._public_domain", return_value=source) as fetch:
            payload = self.artifact("茅台2024年的财报营收净利润")["payload"]
        self.assertEqual([row["报告期"] for row in payload["example"]], ["2024-03-31", "2024-12-31"])
        self.assertEqual(payload["example"][-1]["披露日期"], "2025-04-01")
        self.assertGreater(fetch.call_args.args[2]["end_date"], "2024-12-31")

    def test_event_observation_defaults_are_not_reused_as_agreed_trading_parameters(self):
        prior = {"spec": {"mode": "event", "symbol": "600519", "recent_bars": 120, "position_pct": 100,
                          "initial_capital": 100000, "hold_days": 5, "exit_at": "close",
                          "conditions": [{"kind": "breakout", "window": 20}]}}
        plan = plan_research("次日开盘买，持有五个交易日", prior=prior)
        self.assertEqual(plan["action"], "strategy_draft")
        self.assertEqual(plan["spec"]["hold_days"], 5)
        self.assertNotIn("position_pct", plan["spec"])
        self.assertNotIn("initial_capital", plan["spec"])


if __name__ == "__main__":
    unittest.main()
