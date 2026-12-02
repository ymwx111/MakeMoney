from __future__ import annotations

import codecs
import csv
import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import platform_routes
from app.core.database import Base, get_db
from app.data.market_data import market_data
from app.execution.broker import PaperManualBroker
from app.main import app
from app.models.entities import (
    AccountState,
    AppSetting,
    Position,
    RealHolding,
    TradeOrder,
    TradeProposal,
)


FIXTURES = Path(__file__).parent.resolve() / "fixtures"
HOLDINGS_URL = "/api/real-holdings"
DIRECT_URL = "/api/trades/direct"
RESET_URL = "/api/trades/account/reset"
OVERVIEW_URL = "/api/trades/overview"
SYMBOL = "000001"
NAME = "平安银行"
IMAGE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg=="
)
HOLDINGS_COLUMNS = ["证券代码", "证券名称", "股票余额", "可用余额", "成本价", "当前价", "市值"]
ARTIFACT_FIELDS = {
    "stock_snapshot": (
        "symbol name price change_pct pe_ttm pb turnover_rate trend macd_signal rsi14 "
        "support_20d resistance_20d news_titles"
    ),
    "screener_result": "preset_id preset_name picks",
    "backtest_run": (
        "run_id symbol stock_name strategy_id strategy_name start_date end_date total_return_pct "
        "annual_return_pct benchmark_return_pct max_drawdown_pct sharpe_ratio win_rate_pct total_trades"
    ),
    "trade_proposal": (
        "id symbol name side source suggested_price suggested_quantity stop_loss_price take_profit_price "
        "confidence rationale risk_passed risk_level risk_checks status human_note created_at resolved_at"
    ),
    "monitor_rule": (
        "id symbol name rule_type threshold action_side quantity execution_mode cooldown_minutes "
        "status one_shot note trigger_count last_triggered_at created_at"
    ),
    "market_radar": (
        "updated_at source sentiment_score sentiment_label advancing declining flat limit_up limit_down "
        "top_sectors bottom_sectors"
    ),
}
RADAR = {
    "updated_at": "2026-05-18T02:00:00Z",
    "source": "akshare",
    "sentiment_score": 63,
    "sentiment_label": "偏暖活跃",
    "advancing": 5,
    "declining": 3,
    "flat": 0,
    "limit_up": 1,
    "limit_down": 0,
    "top_sectors": [{"name": "银行", "change_pct": 1.5, "leader": NAME, "leader_pct": 2.0}],
    "bottom_sectors": [{"name": "汽车", "change_pct": -1.0, "leader": "比亚迪", "leader_pct": 0.1}],
}


def open_legacy_fixture():
    path = FIXTURES / "legacy_makemoney_sanitized.db"
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)


class LegacyApiContractTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, autoflush=False)
        with self.sessions.begin() as db:
            db.add(AccountState(id=1, initial_capital=500_000, cash=500_000))
            db.add_all([
                AppSetting(key="llm_api_key", value="p0-fixture-key-1234"),
                AppSetting(key="tushare_token", value="p0-fixture-token-9876"),
                AppSetting(key="llm_fast_model", value="fixture-fast"),
                AppSetting(key="llm_reasoning_model", value="fixture-reasoning"),
                AppSetting(key="max_single_position_pct", value="0.20"),
                AppSetting(key="max_total_position_pct", value="0.80"),
            ])

        def test_db():
            with self.sessions() as db:
                yield db

        # Using the client without entering its context keeps production startup and the scheduler off.
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.enterContext(patch.object(market_data, "get_stock_info", return_value={
            "symbol": SYMBOL, "name": NAME, "price": 19.2, "change_pct": 0.5,
        }))
        self.enterContext(patch.object(market_data, "get_major_indices", return_value=[]))
        self.enterContext(patch.object(market_data, "get_market_radar", return_value=RADAR))
        self.enterContext(patch.object(platform_routes, "fetch_tencent_quotes", return_value={}))
        self.build_client = self.enterContext(patch.object(platform_routes, "_build_client", return_value=None))

    def request(self, method, url, status=200, **kwargs):
        response = self.client.request(method, url, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_legacy_read_routes_and_response_envelopes(self):
        self.assertEqual(self.request("GET", "/health"), {"status": "ok", "service": "makemoney-backend"})
        dict_routes = {
            "/api/dashboard": (
                "market_session llm_configured llm_provider llm_fast_model llm_reasoning_model "
                "indices account watchlist pending_proposals scheduler_logs"
            ),
            "/api/watchlist": "items",
            "/api/screener/presets": "presets",
            "/api/strategies/templates": "templates",
            OVERVIEW_URL: "account proposals orders",
            "/api/settings": (
                "llm_provider llm_base_url llm_api_key llm_fast_model llm_reasoning_model primary_data_source "
                "tushare_token max_single_position_pct max_total_position_pct max_daily_drawdown_pct "
                "min_cash_reserve_pct block_st_stocks webhook_url webhook_type monitor_enabled briefing_enabled "
                "qmt_enabled qmt_gateway_url llm_api_key_masked llm_configured tushare_token_masked"
            ),
            "/api/monitor/status": "is_trading_time active_rules_count unread_alerts_count interval_seconds",
        }
        for path, fields in dict_routes.items():
            with self.subTest(path=path):
                body = self.request("GET", path)
                self.assertIsInstance(body, dict)
                self.assertLessEqual(set(fields.split()), body.keys())

        for path in (HOLDINGS_URL, "/api/briefings", "/api/strategies/deployed", "/api/journal"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path), [])
        self.assertEqual(self.request("GET", "/api/market/radar"), RADAR)

    def test_legacy_write_routes_and_settings_secret_masking(self):
        for path, status, payload, field, expected in (
            ("/api/watchlist", 200, {"symbol": SYMBOL}, "symbol", SYMBOL),
            (HOLDINGS_URL, 201, {"symbol": SYMBOL, "quantity": 100, "avg_cost": 19.2}, "broker_name", "主券商"),
            ("/api/strategies/deployed", 201, {"symbol": SYMBOL, "strategy_id": "dual_ma"},
             "execution_mode", "NOTIFY_ONLY"),
            ("/api/journal", 201, {"title": "样例复盘", "content": "记录虚构交易。"}, "source", "USER"),
        ):
            with self.subTest(path=path):
                created = self.request("POST", path, status, json=payload)
                self.assertEqual(created[field], expected)
                result = self.request("GET", path)
                rows = result["items"] if path == "/api/watchlist" else result
                self.assertEqual([row["id"] for row in rows], [created["id"]])

        updated = self.request("PUT", "/api/settings", json={"llm_fast_model": "fixture-fast-updated"})
        self.assertTrue(updated["ok"])
        settings = self.request("GET", "/api/settings")
        self.assertEqual(settings["llm_fast_model"], "fixture-fast-updated")
        self.assertIs(settings["llm_configured"], True)
        self.assertEqual(settings["llm_api_key"], "***1234")
        self.assertEqual(settings["llm_api_key_masked"], "***1234")
        self.assertEqual(settings["tushare_token"], "***9876")
        self.assertEqual(settings["tushare_token_masked"], "***9876")

    def test_legacy_text_import_previews_and_upserts_by_broker(self):
        url = HOLDINGS_URL + "/import-text"
        text = '证券代码,证券名称,可用余额,股票余额,成本价\n000001,平安银行,300,"1,200",12.75'
        parsed = {"symbol": SYMBOL, "name": NAME, "quantity": 1200, "avg_cost": 12.75, "broker_name": "主券商"}
        self.assertEqual(
            self.request("POST", url, json={"text": text, "auto_save": False}),
            {"parsed": [parsed], "saved_count": 0},
        )
        self.assertEqual(self.request("GET", HOLDINGS_URL), [])
        self.assertEqual(self.request("POST", url, json={"text": text}), {"parsed": [parsed], "saved_count": 1})
        with self.sessions.begin() as db:
            row = db.query(RealHolding).one()
            holding_id = row.id
            row.stop_loss_price = 10.0
            row.notes = "保留样例备注"
        changed = "000001 平安银行 1300 12.9"
        self.request("POST", url, json={"text": changed})
        self.request("POST", url, json={"text": text, "broker_name": "样例券商乙"})

        holdings = {row["broker_name"]: row for row in self.request("GET", HOLDINGS_URL)}
        self.assertEqual(len(holdings), 2)
        self.assertEqual(
            {key: holdings["主券商"][key] for key in ("id", "quantity", "avg_cost", "stop_loss_price", "notes")},
            {"id": holding_id, "quantity": 1300, "avg_cost": 12.9, "stop_loss_price": 10.0, "notes": "保留样例备注"},
        )
        self.assertEqual(holdings["样例券商乙"]["quantity"], 1200)
        self.assertEqual(self.request("GET", OVERVIEW_URL)["orders"], [])
        self.build_client.assert_not_called()

    def test_legacy_text_import_requires_text_and_supports_model_fallback(self):
        url = HOLDINGS_URL + "/import-text"
        invalid = self.request("POST", url, 422, json={"broker_name": "样例券商甲"})
        self.assertEqual(invalid["detail"][0]["loc"], ["body", "text"])
        text = "没有可直接解析的持仓列"
        self.assertEqual(self.request("POST", url, json={"text": text}), {"parsed": [], "saved_count": 0})
        self.build_client.return_value = Mock()
        data = {"symbol": SYMBOL, "name": NAME, "quantity": 200, "avg_cost": 12.75}
        with patch.object(platform_routes, "_chat", return_value=json.dumps([data])) as chat:
            result = self.request("POST", url, json={"text": text, "broker_name": "样例券商甲"})
        self.assertEqual(result, {"parsed": [{**data, "broker_name": "样例券商甲"}], "saved_count": 1})
        self.assertEqual(chat.call_args.args[-1], text)
        self.assertEqual(chat.call_args.args[1], "fixture-fast")

    def test_legacy_image_import_previews_and_saves_with_vision_model(self):
        url = HOLDINGS_URL + "/import-image"
        data = {"symbol": "002594", "name": "比亚迪", "quantity": 100, "avg_cost": 210.5}
        vision = Mock()
        self.build_client.return_value = vision
        create = vision.chat.completions.create
        create.return_value = Mock(choices=[Mock(message=Mock(content=json.dumps([data])))])
        payload = {"image_base64": IMAGE}

        self.assertEqual(
            self.request("POST", url, json={**payload, "auto_save": False}),
            {"parsed": [{**data, "broker_name": "主券商"}], "saved_count": 0},
        )
        self.assertEqual(self.request("GET", HOLDINGS_URL), [])
        payload["broker_name"] = "样例券商甲"
        self.assertEqual(
            self.request("POST", url, json=payload),
            {"parsed": [{**data, "broker_name": "样例券商甲"}], "saved_count": 1},
        )
        self.assertEqual(self.request("GET", HOLDINGS_URL)[0]["symbol"], "002594")
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["model"], "fixture-fast")
        self.assertIn({"type": "image_url", "image_url": {"url": IMAGE}}, kwargs["messages"][1]["content"])
        create.side_effect = RuntimeError("synthetic vision provider error")
        detail = self.request("POST", url, 422, json=payload)["detail"]
        self.assertIn("支持视觉", detail)
        self.assertEqual(len(self.request("GET", HOLDINGS_URL)), 1)

    def test_legacy_image_import_validates_request_and_requires_vision_model(self):
        url = HOLDINGS_URL + "/import-image"
        body = self.request("POST", url, 422, json={"text": IMAGE})
        self.assertEqual(body["detail"][0]["loc"], ["body", "image_base64"])
        for image, detail in (
            ("https://example.invalid/image.png", "请提供 PNG、JPEG、WebP 或 GIF 的 base64 图片数据 URL"),
            ("data:image/png;base64,!!!!", "图片 base64 编码无效"),
        ):
            with self.subTest(image=image):
                self.assertEqual(self.request("POST", url, 422, json={"image_base64": image}), {"detail": detail})
        self.build_client.assert_not_called()
        body = self.request("POST", url, 422, json={"image_base64": IMAGE})
        self.assertIn("支持视觉", body["detail"])
        self.assertEqual(self.request("GET", HOLDINGS_URL), [])

    def test_legacy_direct_order_fills_charge_fees_and_enforce_t_plus_one(self):
        order = {"symbol": SYMBOL, "quantity": 1000, "price": 19.2, "side": "BUY", "rationale": "样例买入"}
        sell = {**order, "side": "SELL", "price": 21.0, "rationale": "样例卖出"}
        with patch("app.execution.broker.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 5, 18, 10)
            bought = self.request("POST", DIRECT_URL, json=order)
            self.assertIs(bought["executed"], True)
            self.assertEqual(bought["account"]["cash"], 480795.0)
            position = bought["account"]["positions"][0]
            self.assertEqual(
                (position["quantity"], position["available_quantity"], position["avg_cost"]),
                (1000, 0, 19.205),
            )

            # Exercise the broker's own availability guard beyond the shared risk check.
            with (
                self.sessions() as db,
                patch("app.execution.broker.evaluate_trade_risk", return_value={"risk_passed": True}),
                self.assertRaisesRegex(ValueError, r"T\+1"),
            ):
                PaperManualBroker().execute_order(db, SYMBOL, NAME, "SELL", 1000, 21.0)

            blocked = self.request("POST", DIRECT_URL, json=sell)
            self.assertIs(blocked["executed"], False)
            self.assertIn(
                ("T+1 可卖股数", "BLOCK"),
                [(check["rule"], check["status"]) for check in blocked["risk"]["checks"]],
            )
            overview = self.request("GET", OVERVIEW_URL)
            self.assertEqual(len(overview["orders"]), 1)
            self.assertEqual(overview["account"]["cash"], 480795.0)

            clock.now.return_value = datetime(2026, 5, 19, 10)
            self.assertEqual(self.request("GET", OVERVIEW_URL)["account"]["positions"][0]["available_quantity"], 1000)
            sold = self.request("POST", DIRECT_URL, json=sell)
            self.assertIs(sold["executed"], True)
            self.assertEqual(sold["account"]["cash"], 501779.25)
            self.assertEqual(sold["account"]["realized_pnl"], 1779.25)
            self.assertEqual(sold["account"]["positions"], [])
            overview = self.request("GET", OVERVIEW_URL)

        fills = (
            {"id": sold["order_id"], "side": "SELL", "fill_price": 21.0, "amount": 21000.0,
             "commission": 5.25, "stamp_duty": 10.5, "trade_date": "2026-05-19", "note": "样例卖出"},
            {"id": bought["order_id"], "side": "BUY", "fill_price": 19.2, "amount": 19200.0,
             "commission": 5.0, "stamp_duty": 0.0, "trade_date": "2026-05-18", "note": "样例买入"},
        )
        for order, fill in zip(overview["orders"], fills, strict=True):
            expected = dict(
                fill, symbol=SYMBOL, quantity=1000, broker_mode="PAPER_MANUAL", proposal_id=None,
            )
            self.assertEqual({key: order[key] for key in expected}, expected)
        self.assertEqual(overview["proposals"], [])

    def test_legacy_reset_clears_paper_ledger_and_preserves_other_records(self):
        with self.sessions.begin() as db:
            account = db.get(AccountState, 1)
            account.cash = 497_995
            account.realized_pnl = 20
            db.add_all([
                Position(symbol=SYMBOL, name=NAME, quantity=100, available_quantity=100, avg_cost=20.05),
                TradeOrder(symbol=SYMBOL, name=NAME, side="BUY", quantity=100, fill_price=20, amount=2000,
                           commission=5, trade_date="2026-05-18"),
                TradeProposal(symbol=SYMBOL, name=NAME, side="BUY", status="PENDING"),
                RealHolding(symbol=SYMBOL, name=NAME, quantity=300, avg_cost=12.8, broker_name="样例券商甲"),
            ])

        reset = self.request("POST", RESET_URL, json={"initial_capital": 125000.0})
        self.assertIs(reset["ok"], True)
        self.assertEqual(
            {key: reset["account"][key] for key in (
                "broker_mode", "initial_capital", "cash", "total_equity", "realized_pnl", "positions",
            )},
            {"broker_mode": "PAPER_MANUAL", "initial_capital": 125000.0, "cash": 125000.0,
             "total_equity": 125000.0, "realized_pnl": 0.0, "positions": []},
        )
        overview = self.request("GET", OVERVIEW_URL)
        self.assertEqual(overview["account"], reset["account"])
        self.assertEqual(overview["orders"], [])
        self.assertEqual([row["status"] for row in overview["proposals"]], ["PENDING"])
        self.assertEqual(self.request("GET", HOLDINGS_URL)[0]["quantity"], 300)
        with self.sessions.begin() as db:
            self.assertEqual(db.query(Position).count(), 0)
            self.assertEqual(db.query(TradeOrder).count(), 0)
            db.delete(db.get(AccountState, 1))
        default = self.request("POST", RESET_URL, json={})
        self.assertIs(default["ok"], True)
        self.assertEqual(default["account"]["initial_capital"], 500_000.0)
        self.assertEqual(default["account"]["cash"], 500_000.0)

    def test_legacy_team_roster_keeps_five_roles_and_models(self):
        body = self.request("GET", "/api/team/roster")
        self.assertEqual(body["llm_fast_model"], "fixture-fast")
        self.assertEqual(body["llm_reasoning_model"], "fixture-reasoning")
        self.assertIs(body["llm_configured"], True)
        self.assertEqual(
            {role: (member["name"], member["tier"]) for role, member in body["roster"].items()},
            {
                "manager": ("投研经理 · CIO", "reasoning"),
                "tech_analyst": ("行情与技术专家", "fast"),
                "screener_agent": ("选股与排雷专家", "fast"),
                "strategy_agent": ("策略与回测专家", "fast"),
                "risk_officer": ("多空与风控官", "fast"),
            },
        )
        for member in body["roster"].values():
            self.assertIsInstance(member["aliases"], list)
            self.assertIsInstance(member["tools"], list)

    def test_legacy_team_session_returns_all_persisted_artifact_schemas(self):
        engine = create_engine("sqlite://", creator=open_legacy_fixture)
        self.addCleanup(engine.dispose)
        fixture_sessions = sessionmaker(bind=engine)

        def fixture_db():
            with fixture_sessions() as db:
                yield db

        with closing(open_legacy_fixture()) as db:
            saved = db.execute(
                "SELECT id, session_id, artifact_type, title, ref_id, payload_json "
                "FROM team_artifacts WHERE session_id = 1 ORDER BY id"
            ).fetchall()
        with patch.dict(app.dependency_overrides, {get_db: fixture_db}):
            detail = self.request("GET", "/api/team/sessions/1")
        self.assertEqual(set(detail), {"session", "messages", "artifacts"})
        self.assertEqual(detail["session"]["id"], 1)
        self.assertTrue(detail["messages"])
        artifacts = detail["artifacts"]
        self.assertCountEqual([artifact["artifact_type"] for artifact in artifacts], ARTIFACT_FIELDS.keys())
        for artifact, (row_id, session_id, kind, title, ref_id, payload_json) in zip(artifacts, saved, strict=True):
            with self.subTest(artifact=kind):
                payload = json.loads(payload_json)
                self.assertEqual(set(payload), set(ARTIFACT_FIELDS[kind].split()))
                self.assertEqual(
                    set(artifact), {"id", "session_id", "artifact_type", "title", "ref_id", "payload", "created_at"},
                )
                self.assertEqual(
                    (artifact["id"], artifact["session_id"], artifact["artifact_type"], artifact["title"],
                     artifact["ref_id"], artifact["payload"]),
                    (row_id, session_id, kind, title, ref_id, payload),
                )
                self.assertTrue(artifact["created_at"].endswith("Z"))
        by_type = {artifact["artifact_type"]: artifact["payload"] for artifact in artifacts}
        self.assertTrue(by_type["stock_snapshot"]["news_titles"])
        self.assertIsInstance(by_type["stock_snapshot"]["news_titles"][0], str)
        self.assert_payload_rows(by_type["screener_result"]["picks"], "symbol name price ai_score reason risk_note")
        self.assert_payload_rows(by_type["trade_proposal"]["risk_checks"], "rule status detail")
        for field in ("top_sectors", "bottom_sectors"):
            self.assert_payload_rows(by_type["market_radar"][field], "name change_pct leader leader_pct")

    def assert_payload_rows(self, rows, fields):
        self.assertIsInstance(rows, list)
        self.assertTrue(rows)
        for row in rows:
            self.assertIsInstance(row, dict)
            self.assertEqual(set(row), set(fields.split()))


class LegacyFixtureTests(unittest.TestCase):
    def test_sanitized_sqlite_snapshot_has_pre_migration_tables_and_seed_data(self):
        with closing(open_legacy_fixture()) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertFalse(any(name.startswith("alembic") for name in tables))
            for table in (
                "app_settings", "watchlist", "account_state", "positions", "trade_orders", "real_holdings",
                "monitor_rules", "team_sessions", "team_messages", "team_artifacts", "trade_journal_memories",
            ):
                with self.subTest(table=table):
                    self.assertIn(table, tables)
                    self.assertGreater(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            settings = dict(db.execute("SELECT key, value FROM app_settings"))
            for key in ("llm_api_key", "tushare_token", "webhook_url"):
                self.assertEqual(settings[key], "")
            holdings = db.execute(
                "SELECT broker_name, quantity, avg_cost, stop_loss_price, notes FROM real_holdings"
            ).fetchall()
            self.assertEqual(len(holdings), 3)
            self.assertEqual({row[0] for row in holdings}, {"样例券商甲", "样例券商乙"})
            for _, quantity, cost, stop, notes in holdings:
                self.assertGreater(quantity, 0)
                self.assertGreater(cost, 0)
                self.assertGreater(stop, 0)
                self.assertTrue(notes.strip())

    def test_tonghuashun_holdings_csv_preserves_bom_banner_formula_and_grouped_quantity(self):
        path = FIXTURES / "broker_holdings_ths_utf8bom.csv"
        self.assertTrue(path.read_bytes().startswith(codecs.BOM_UTF8))
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file))
        self.assertTrue(all(row and row[0] for row in rows[:3]))
        self.assertIn("持仓", rows[0][0])
        self.assertEqual(rows[3], HOLDINGS_COLUMNS)
        records = rows[4:]
        self.assertEqual(len(records), 3)
        self.assertEqual((records[0][0], records[0][2]), ('="000001"', "1,200"))
        for row in records:
            with self.subTest(symbol=row[0]):
                self.assertEqual(len(row), len(HOLDINGS_COLUMNS))
                self.assertGreater(int(row[2].replace(",", "")), 0)
                self.assertGreater(Decimal(row[4].replace(",", "")), 0)

    def test_gb18030_statement_preserves_distinct_trade_ids_and_fee_columns(self):
        path = FIXTURES / "broker_trades_gb18030.csv"
        with self.assertRaises(UnicodeDecodeError):
            path.read_bytes().decode("utf-8")
        with path.open(encoding="gb18030", newline="") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, [
                "成交日期", "成交时间", "证券代码", "证券名称", "买卖方向", "成交价格",
                "成交数量", "成交金额", "佣金", "印花税", "过户费", "成交编号",
            ])
            rows = list(reader)
        self.assertEqual(len(rows), 3)
        trade_ids = [row.pop("成交编号") for row in rows]
        self.assertEqual(trade_ids, ["DEMO-0001", "DEMO-0002", "DEMO-0003"])
        self.assertEqual(rows[0], rows[1])
        self.assertTrue(all(Decimal(row["佣金"]) > 0 and Decimal(row["过户费"]) > 0 for row in rows))
        self.assertEqual(Decimal(rows[0]["印花税"]), 0)
        self.assertGreater(Decimal(rows[2]["印花税"]), 0)

    def test_xlsx_holdings_preserves_banners_text_stock_codes_and_numeric_cells(self):
        path = FIXTURES / "broker_holdings_sample.xlsx"
        with closing(load_workbook(path, read_only=True)) as workbook:
            rows = list(workbook.active.values)
        self.assertTrue(all(row[0] for row in rows[:3]))
        self.assertIn("持仓", rows[0][0])
        self.assertEqual(list(rows[3]), HOLDINGS_COLUMNS)
        self.assertEqual([row[0] for row in rows[4:]], ["002594", "000333", "600519"])
        for symbol, _, quantity, available, cost, price, value in rows[4:]:
            with self.subTest(symbol=symbol):
                self.assertIs(type(quantity), int)
                self.assertIs(type(available), int)
                self.assertIn(type(cost), (int, float))
                self.assertIn(type(price), (int, float))
                self.assertIn(type(value), (int, float))
                self.assertGreater(quantity, 0)
                self.assertGreater(cost, 0)
                self.assertLessEqual(0, available)
                self.assertLessEqual(available, quantity)
                self.assertAlmostEqual(value, price * quantity, places=2)


if __name__ == "__main__":
    unittest.main()
