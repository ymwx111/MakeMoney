from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import sessionmaker

from app.agents import deepseek_engine
from app.api import guardian_routes, platform_routes
from app.core.config import settings
from app.core.database import Base, create_database_engine, get_db
from app.core.runtime_guard import get_local_session_token
from app.core.settings_store import get_runtime_settings
from app.main import app
from app.models.entities import AccountHolding, GuardianAccount, HoldingImportBatch, HoldingImportRow
from app.portfolio.ocr_adapter import OCRBox, OCRResult, RapidOCRAdapter, reconstruct_rows_from_boxes
from app.portfolio.statements import parse_statement


FIXTURES = Path(__file__).parent / "fixtures"
CSV = "broker_holdings_ths_utf8bom.csv"
EXCEL = "broker_holdings_sample.xlsx"
TRADES = "broker_trades_gb18030.csv"
PREVIEW_URL = "/api/holding-imports/preview"
SNAPSHOT = '证券代码,证券名称,股票余额,成本价\n="000001",平安银行,"1,500",12.25\n'


class StatementFixtureTests(unittest.TestCase):
    def test_both_holding_fixtures(self):
        fixtures = {
            CSV: [
                ("SZ", "000001", "平安银行", 1200, 1000, "10.85", "11.20", "13440.00"),
                ("SH", "600519", "贵州茅台", 100, 100, "1430.00", "1470.00", "147000.00"),
                ("SZ", "000333", "美的集团", 200, 0, "67.25", "69.00", "13800.00"),
            ],
            EXCEL: [
                ("SZ", "002594", "比亚迪", 200, 100, "275.6", "280.9", "56180"),
                ("SZ", "000333", "美的集团", 100, 100, "64.3", "67.6", "6760"),
                ("SH", "600519", "贵州茅台", 100, 0, "1428", "1436", "143600"),
            ],
        }
        for name, expected in fixtures.items():
            with self.subTest(name=name):
                statement = parse_statement((FIXTURES / name).read_bytes(), name)
                self.assertEqual(statement.kind, "HOLDING")
                self.assertEqual([row.row_number for row in statement.rows], [5, 6, 7])
                actual = []
                for row in statement.rows:
                    self.assertEqual(row.warnings, [])
                    values = row.normalized
                    actual.append((values["exchange"], values["symbol"], values["name"], values["quantity"],
                                   values["sellable"], Decimal(values["avg_cost"]), Decimal(values["current_price"]),
                                   Decimal(values["market_value"])))
                self.assertEqual(actual, [(*row[:5], *(Decimal(value) for value in row[5:])) for row in expected])

    def test_gb18030_settlement_fixture(self):
        statement = parse_statement((FIXTURES / TRADES).read_bytes(), TRADES)
        self.assertEqual(statement.kind, "TRADE")
        self.assertEqual([row.row_number for row in statement.rows], [2, 3, 4])
        self.assertTrue(all(not row.warnings for row in statement.rows))
        actual = [row.normalized for row in statement.rows]
        self.assertEqual(
            [(row["broker_trade_id"], row["trade_date"], row["trade_time"], row["exchange"], row["symbol"],
              row["name"], row["side"], row["quantity"], *(Decimal(row[key]) for key in (
                  "price", "amount", "commission", "stamp_duty", "transfer_fee",
              ))) for row in actual],
            [
                ("DEMO-0001", "2025-04-18", "09:35:10", "SZ", "000001", "平安银行", "BUY", 200,
                 Decimal("11.05"), Decimal("2210.00"), Decimal("5.00"), Decimal("0"), Decimal("0.02")),
                ("DEMO-0002", "2025-04-18", "09:35:10", "SZ", "000001", "平安银行", "BUY", 200,
                 Decimal("11.05"), Decimal("2210.00"), Decimal("5.00"), Decimal("0"), Decimal("0.02")),
                ("DEMO-0003", "2025-04-18", "14:21:06", "SH", "600519", "贵州茅台", "SELL", 100,
                 Decimal("1470.00"), Decimal("147000.00"), Decimal("36.75"), Decimal("73.50"), Decimal("1.47")),
            ],
        )


def screenshot_boxes():
    return [
        OCRBox("成本价", 150, 1, 185, 12), OCRBox("证券代码", 1, 0, 42, 10),
        OCRBox("持仓数量", 80, 2, 125, 14), OCRBox("600519", 2, 45, 38, 59),
        OCRBox("12.25", 157, 24, 187, 34), OCRBox("1,500", 93, 23, 125, 35),
        OCRBox("000001", 2, 20, 38, 34), OCRBox("100", 95, 49, 122, 60),
    ]


class OCRTests(unittest.TestCase):
    def test_columns_clustering_and_missing_cell(self):
        self.assertEqual(reconstruct_rows_from_boxes(screenshot_boxes()), [
            ["证券代码", "持仓数量", "成本价"], ["000001", "1,500", "12.25"], ["600519", "100", ""],
        ])

    def test_missing_engine_is_unavailable(self):
        with patch.dict(sys.modules, {"rapidocr_onnxruntime": None}):
            result = RapidOCRAdapter().recognize(b"mock screenshot")
        self.assertEqual(result.status, "UNAVAILABLE")
        self.assertEqual(result.boxes, [])


class HoldingImportApiTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "imports.db"
        engine = create_database_engine(f"sqlite:///{path.as_posix()}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, autoflush=False)
        with self.sessions.begin() as db:
            account = GuardianAccount(name="测试券商", mode="MANUAL_TRACK")
            db.add(account)
            db.flush()
            self.account_id = account.id
        self.holdings = f"/api/guardian/accounts/{self.account_id}/holdings"
        self.manual_trades = f"/api/guardian/accounts/{self.account_id}/manual-trades"

        def test_db():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: test_db}))
        self.enterContext(patch.object(settings, "app_env", "development"))
        self.enterContext(patch.object(settings, "enforce_session_token", False))
        self.quotes = self.enterContext(patch.object(guardian_routes, "fetch_tencent_quotes", return_value={}))
        self.client = TestClient(app, base_url="http://localhost")
        self.addCleanup(self.client.close)

    def request(self, method, path, status=200, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def revision(self):
        with self.sessions() as db:
            return db.get(GuardianAccount, self.account_id).revision

    def add_holding(self, symbol="000001", **values):
        return self.request("POST", self.holdings, 201, json={"symbol": symbol, "quantity": 100, **values})

    def preview(self, text=SNAPSHOT, **values):
        return self.request("POST", PREVIEW_URL, json={"account_id": self.account_id, "text": text, **values})

    def upload(self, name, **values):
        return self.request("POST", PREVIEW_URL, data={"account_id": self.account_id, **values},
                            files={"file": (name, (FIXTURES / name).read_bytes())})

    def confirm(self, preview, status=200, **kwargs):
        return self.request("POST", f"/api/holding-imports/{preview['batch_id']}/confirm", status, **kwargs)

    def test_manual_crud_revision_and_one_quote_call(self):
        first = self.add_holding(cost="10.25", stop_loss_price="8.125", notes="初始")
        self.assertEqual((first["symbol"], first["avg_cost"], first["revision"]), ("000001", "10.2500", 1))
        updated = self.add_holding("000001.SZ", quantity=150, base_revision=1)
        self.assertEqual((updated["id"], updated["revision"], updated["notes"]), (first["id"], 2, "初始"))
        row_url = f"{self.holdings}/{first['id']}"
        edit = {"quantity": 200, "avg_cost": "11.125", "stop_loss_price": None, "take_profit_price": "18.50",
                "notes": "已更新", "base_revision": 2}
        row = self.request("PATCH", row_url, json=edit)
        self.assertEqual((row["quantity"], row["avg_cost"], row["stop_loss_price"], row["take_profit_price"],
                          row["notes"], row["revision"]), (200, "11.1250", None, "18.5000", "已更新", 3))
        self.request("PATCH", row_url, 409, json=edit)
        self.add_holding("600519")
        self.quotes.return_value = {"sz000001": {"price": 12.0, "change_pct": 1.5}}
        rows = self.request("GET", self.holdings)
        self.quotes.assert_called_once_with(["sh600519", "sz000001"])
        self.assertEqual([(row["current_price"], row["market_value"]) for row in rows], [(None, None), (12.0, 2400.0)])
        self.request("DELETE", row_url, 409, params={"base_revision": 3})
        removed = self.request("DELETE", row_url, params={"base_revision": 4})
        self.assertEqual((removed["revision"], self.revision()), (5, 5))
        self.request("DELETE", row_url, 404)
        self.assertEqual(self.revision(), 5)

    def test_bulk_manual_edit_is_atomic_and_advances_once(self):
        request = {"base_revision": 0, "holdings": [
            {"symbol": "000001", "quantity": 100, "stop_loss_price": "10.5"},
            {"symbol": "600519", "quantity": 200, "take_profit_price": "2000"},
        ]}
        result = self.request("POST", self.holdings, 201, json=request)
        self.assertEqual((result["revision"], len(result["holdings"]), self.revision()), (1, 2, 1))
        request["base_revision"] = 1
        request["holdings"][1]["symbol"] = "SZ.000001"
        self.request("POST", self.holdings, 422, json=request)
        self.assertEqual(self.revision(), 1)

    def test_quantity_edits_clear_sellable_counts_that_no_longer_fit(self):
        row = self.add_holding(sellable=90)
        row_url = f"{self.holdings}/{row['id']}"
        self.request("PATCH", row_url, 422, json={"quantity": 80, "sellable": 90})
        self.assertEqual(self.revision(), 1)
        edited = self.request("PATCH", row_url, json={"quantity": 80})
        self.assertIsNone(edited["sellable"])
        self.request("PATCH", row_url, json={"sellable": 70})

        self.add_holding("600519")
        batch = self.preview("证券代码  持仓数量\n000001  50")
        self.assertEqual(batch["coverage"], "FULL")
        self.confirm(batch)
        with self.sessions() as db:
            holding = db.get(AccountHolding, row["id"])
            self.assertEqual((holding.quantity, holding.sellable), (50, None))
            self.assertEqual(db.get(GuardianAccount, self.account_id).coverage, "PARTIAL")

    def test_excel_upload_previews_and_confirms(self):
        batch = self.upload(EXCEL)
        self.assertEqual((batch["kind"], batch["source_kind"], batch["base_revision"]), ("HOLDING", "EXCEL", 0))
        self.assertEqual(self.request("GET", self.holdings), [])
        self.assertEqual(self.confirm(batch)["applied"], 3)
        self.assertEqual({row["symbol"] for row in self.request("GET", self.holdings)}, {"002594", "000333", "600519"})

    def test_snapshot_preserves_risk_data_and_confirms_once(self):
        self.add_holding(stop_loss_price="8.5", take_profit_price="19", notes="保留")
        batch = self.upload(CSV)
        self.assertEqual(batch["base_revision"], 1)
        self.assertEqual(batch["file_hash"], hashlib.sha256((FIXTURES / CSV).read_bytes()).hexdigest())
        self.assertEqual([row["action"] for row in batch["rows"]], ["UPDATE", "ADD", "ADD"])
        self.assertEqual(self.revision(), 1)
        first = self.confirm(batch)
        self.assertEqual((first["applied"], first["revision"]), (3, 2))
        self.assertEqual(first, self.confirm(batch))
        self.assertEqual(self.revision(), 2)
        row = next(row for row in self.request("GET", self.holdings) if row["symbol"] == "000001")
        self.assertEqual((row["quantity"], row["stop_loss_price"], row["take_profit_price"], row["notes"]),
                         (1200, "8.5000", "19.0000", "保留"))
        self.assertEqual([row["action"] for row in self.upload(CSV)["rows"]], ["UNCHANGED"] * 3)

    def test_revision_conflict_leaves_preview_unapplied(self):
        batch = self.preview()
        self.add_holding("600519")
        self.assertIn("revision", self.confirm(batch, status=409)["detail"])
        with self.sessions() as db:
            self.assertEqual(db.get(HoldingImportBatch, batch["batch_id"]).status, "PREVIEWED")
            self.assertEqual(list(db.scalars(select(AccountHolding.symbol))), ["600519"])
        self.assertEqual(self.revision(), 1)

    def test_concurrent_confirmation_returns_one_stored_result(self):
        batch = self.upload(TRADES)
        barrier = Barrier(2, timeout=10)

        def confirm():
            barrier.wait()
            return self.confirm(batch)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(confirm) for _ in range(2)]
            first, second = (future.result(timeout=15) for future in futures)
        self.assertEqual(first, second)
        self.assertEqual((first["trade_records_inserted"], self.revision()), (3, 1))

    def test_trade_identity_includes_date_exchange_account_and_broker_id(self):
        batch = self.upload(TRADES)
        self.assertEqual(batch["kind"], "TRADE")
        self.assertEqual(self.confirm(batch)["trade_records_inserted"], 3)
        trades = {row["broker_trade_id"]: row for row in self.request("GET", self.manual_trades)}
        self.assertEqual(set(trades), {"DEMO-0001", "DEMO-0002", "DEMO-0003"})
        identity = ("symbol", "trade_date", "price", "quantity")
        self.assertEqual([trades["DEMO-0001"][key] for key in identity], [trades["DEMO-0002"][key] for key in identity])
        self.assertEqual(Decimal(trades["DEMO-0003"]["stamp_duty"]), Decimal("73.50"))
        duplicate = self.upload(TRADES)
        self.assertEqual([row["action"] for row in duplicate["rows"]], ["DUPLICATE_SKIP"] * 3)
        self.assertEqual(self.confirm(duplicate)["trade_records_inserted"], 0)
        original = (FIXTURES / TRADES).read_text(encoding="gb18030").splitlines()
        by_day = original[1].replace("2025-04-18", "2025-04-21")
        by_exchange = original[1].replace("000001,平安银行", "600519,贵州茅台")
        expanded = self.preview("\n".join([original[0], by_day, by_exchange]))
        self.assertEqual(self.confirm(expanded)["trade_records_inserted"], 2)
        with self.sessions.begin() as db:
            other = GuardianAccount(name="另一券商", mode="MANUAL_TRACK")
            db.add(other)
            db.flush()
            other_id = other.id
        other_batch = self.preview("\n".join(original[:2]), account_id=other_id)
        self.assertEqual(self.confirm(other_batch)["trade_records_inserted"], 1)
        self.assertEqual(self.request("GET", self.holdings), [])

    def test_partial_ocr_snapshot_keeps_missing_and_creates_no_trade(self):
        existing = self.add_holding("000001", stop_loss_price="8.5", notes="保留")
        self.add_holding("002594")
        adapter = Mock()
        adapter.recognize.return_value = OCRResult(status="OK", boxes=screenshot_boxes())
        with patch.dict(app.dependency_overrides, {guardian_routes.get_ocr_adapter: lambda: adapter}):
            batch = self.request("POST", PREVIEW_URL, data={"account_id": self.account_id, "coverage": "FULL"},
                                 files={"file": ("capture.png", b"mock screenshot", "image/png")})
        adapter.recognize.assert_called_once_with(b"mock screenshot")
        self.assertEqual((batch["coverage"], batch["source_kind"]), ("PARTIAL", "SCREENSHOT_OCR"))
        self.assertEqual([row["action"] for row in batch["rows"]], ["UPDATE", "ADD", "KEEP_MISSING"])
        self.assertEqual(self.confirm(batch)["trade_records_inserted"], 0)
        holdings = {row["symbol"]: row for row in self.request("GET", self.holdings)}
        self.assertEqual(set(holdings), {"000001", "002594", "600519"})
        self.assertEqual((holdings["000001"]["id"], holdings["000001"]["quantity"], holdings["000001"]["notes"]),
                         (existing["id"], 1500, "保留"))
        self.assertEqual(self.request("GET", self.manual_trades), [])

    def test_import_resolutions_are_stored_and_cannot_apply_missing_rows(self):
        self.add_holding("600519")
        batch = self.preview()
        apply_row, missing_row = batch["rows"]
        self.confirm(batch, 422, json={"resolutions": {str(missing_row["id"]): "APPLY"}})
        summary = self.confirm(batch, json={"resolutions": {str(apply_row["id"]): "SKIP"}})
        self.assertEqual(summary["applied"], 0)
        with self.sessions() as db:
            self.assertEqual(db.get(HoldingImportRow, apply_row["id"]).resolution, "SKIP")
        self.assertEqual(len(self.request("GET", self.holdings)), 1)

    def test_qmt_holdings_are_authoritative_for_every_mutation(self):
        holding = self.add_holding()
        for mode in ("QMT_SIM", "QMT_LIVE"):
            with self.subTest(mode=mode), self.sessions.begin() as db:
                db.get(GuardianAccount, self.account_id).mode = mode
            self.request("POST", self.holdings, 409, json={"symbol": "000001", "quantity": 200})
            row_url = f"{self.holdings}/{holding['id']}"
            self.request("PATCH", row_url, 409, json={"stop_loss_price": "8"})
            self.request("DELETE", row_url, 409)
            adapter = Mock()
            adapter.recognize.return_value = OCRResult(status="OK", boxes=screenshot_boxes())
            with patch.dict(app.dependency_overrides, {guardian_routes.get_ocr_adapter: lambda: adapter}):
                screenshot = self.request("POST", PREVIEW_URL, json={"account_id": self.account_id, "image_base64": "aA=="})
            for batch in (self.upload(CSV), self.upload(TRADES), screenshot):
                self.assertIn("broker-authoritative", self.confirm(batch, 409)["detail"])
            with self.sessions() as db:
                self.assertEqual(db.get(AccountHolding, holding["id"]).quantity, 100)
            self.assertEqual(self.revision(), 1)

    def test_ocr_unavailable_route_returns_status_without_creating_preview(self):
        with patch.dict(sys.modules, {"rapidocr_onnxruntime": None}):
            response = self.request("POST", PREVIEW_URL, 422,
                                    json={"account_id": self.account_id, "image_base64": "aA=="})
        self.assertEqual(response["detail"]["status"], "UNAVAILABLE")
        with self.sessions() as db:
            self.assertIsNone(db.scalar(select(HoldingImportBatch.id)))

    def test_import_writes_require_the_local_session_token_when_enabled(self):
        with patch.object(settings, "enforce_session_token", True):
            payload = {"account_id": self.account_id, "text": SNAPSHOT}
            self.request("POST", PREVIEW_URL, 403, json=payload)
            headers = {"X-MakeMoney-Token": get_local_session_token()}
            batch = self.request("POST", PREVIEW_URL, json=payload, headers=headers)
            self.confirm(batch, 403)
            self.confirm(batch, headers=headers)

    def test_text_models_receive_no_images_and_vision_model_still_works(self):
        image = {"image_base64": "data:image/png;base64,iVBORw0KGgo=", "auto_save": False}
        url = "/api/real-holdings/import-image"
        with self.sessions() as db:
            config = get_runtime_settings(db)
        config["llm_api_key"] = "test-key"
        with patch.object(platform_routes, "get_runtime_settings", return_value=config), \
                patch.object(deepseek_engine, "OpenAI") as openai:
            for model in ("deepseek-chat", "deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro"):
                with self.subTest(model=model):
                    config["llm_fast_model"] = model
                    self.assertFalse(deepseek_engine.model_supports_vision(model))
                    self.assertIn("CSV", self.request("POST", url, 422, json=image)["detail"])
            openai.assert_not_called()
            openai.return_value.chat.completions.create.assert_not_called()
            for model in ("gpt-4o", "gpt-4.1", "gemini-2.5-pro", "qwen-vl-plus", "claude-3-sonnet",
                          "custom-vl-v1", "custom-vision"):
                self.assertTrue(deepseek_engine.model_supports_vision(model), model)
            config["llm_fast_model"] = "gpt-4o"
            create = openai.return_value.chat.completions.create
            create.return_value = Mock(choices=[Mock(message=Mock(
                content='[{"symbol":"000001","name":"平安银行","quantity":100,"avg_cost":10}]',
            ))])
            self.assertEqual(self.request("POST", url, json=image)["parsed"][0]["symbol"], "000001")
            create.assert_called_once()


class ImportsMigrationTest(unittest.TestCase):
    def test_0003_upgrades_0002_and_preserves_holdings(self):
        engine = create_database_engine("sqlite://")
        self.addCleanup(engine.dispose)
        config = Config(str(FIXTURES.parents[1] / "alembic.ini"))
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "0002_guardian_accounts")
            conn.exec_driver_sql("INSERT INTO guardian_accounts (id, name, mode) VALUES (1, 'broker', 'MANUAL_TRACK')")
            conn.exec_driver_sql("INSERT INTO account_holdings (account_id, exchange, symbol) VALUES (1, 'SZ', '000001')")
            command.upgrade(config, "0003_imports")
            self.assertEqual(conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(), "0003_imports")
            self.assertEqual(conn.exec_driver_sql("SELECT symbol FROM account_holdings").scalar(), "000001")
            self.assertTrue({"holding_import_batches", "holding_import_rows", "manual_trade_records"}
                            .issubset(inspect(conn).get_table_names()))


if __name__ == "__main__":
    unittest.main()
