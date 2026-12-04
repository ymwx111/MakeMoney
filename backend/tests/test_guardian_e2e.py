from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import akshare
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import main
from app.api import guardian_routes
from app.core import database, runtime_guard
from app.core.config import settings
from app.core.settings_store import MANAGED_KEYS
from app.data import risk_evidence, risk_sources
from app.data.risk_sources import RiskResult
from app.execution import live_risk, order_service, reconcile
from app.execution.bridge_client import QmtBridgeClient
from app.execution.reconcile import BrokerReconciler
from app.models.entities import (
    AccountHolding, BrokerTrade, DailyBriefing, GuardianAccount, NotificationOutbox, RiskFetchRecord,
)
from app.scheduler import jobs, monitor, notifications


ROOT = Path(__file__).resolve().parents[2]
HOLDINGS_CSV = Path(__file__).with_name("fixtures") / "broker_holdings_ths_utf8bom.csv"
HOLDINGS = {
    ("SZ", "000001"): (1200, 1000, Decimal("10.85")),
    ("SH", "600519"): (100, 100, Decimal("1430")),
    ("SZ", "000333"): (200, 0, Decimal("67.25")),
}
TOKEN_HEADER = "X-MakeMoney-Token"
BROKER_REF = "guardian-p7-simulator"
SYMBOL = "000001"
WEBHOOK_URL = "https://webhook.example.com/guardian"
PUBLIC_SOURCE = "https://www.cninfo.com.cn/guardian-fixture"


class GuardianEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory(prefix="guardian-e2e-")))
        self.url = URL.create("sqlite", database=str(self.directory / "guardian.db"))
        self.now = datetime(2025, 1, 2, 2, 0, tzinfo=UTC)
        test = self

        class TestClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return test.now.replace(tzinfo=None) if tz is None else test.now.astimezone(tz)

        for module in (guardian_routes, jobs, live_risk, monitor, notifications, reconcile, risk_evidence, risk_sources):
            self.enterContext(patch.object(module, "datetime", TestClock))
        self.enterContext(patch.object(settings, "app_env", "production"))
        self.enterContext(patch.object(settings, "database_url", self.url.render_as_string()))
        self.enterContext(patch.object(settings, "database_backup_dir", self.directory / "backups"))
        self.enterContext(patch.object(runtime_guard, "DATA_DIR", self.directory))
        self.enterContext(patch.object(monitor, "last_scan_at", None))
        self.enterContext(patch.object(jobs, "_monitor_heartbeat", None))
        self.enterContext(patch.dict(MANAGED_KEYS, {"webhook_url": (str, "")}))

    @contextmanager
    def running_app(self):
        engine = database.create_database_engine(self.url)
        self.sessions = sessionmaker(engine, autoflush=False)
        with ExitStack() as stack:
            stack.callback(engine.dispose)
            for module in (database, jobs, main):
                stack.enter_context(patch.object(module, "SessionLocal", self.sessions))
            # Run real migration and startup recovery. Drive scheduler work from the test clock.
            stack.enter_context(patch.object(main, "start_scheduler"))
            client = stack.enter_context(TestClient(main.app, base_url="http://127.0.0.1", client=("127.0.0.1", 32100)))
            bootstrap = self.request(client, "GET", "/api/runtime/bootstrap")
            self.assertTrue(bootstrap["instance_locked"])
            self.assertTrue(bootstrap["session_token"])
            client.headers[TOKEN_HEADER] = bootstrap["session_token"]
            yield client

    def request(self, client, method, url, status=200, **kwargs):
        response = client.request(method, url, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def import_holdings(self, client):
        account_id = self.request(client, "POST", "/api/guardian/accounts", 201, json={"name": "CSV holdings"})["id"]
        preview = self.request(
            client, "POST", "/api/holding-imports/preview", data={"account_id": account_id},
            files={"file": (HOLDINGS_CSV.name, HOLDINGS_CSV.read_bytes(), "text/csv")},
        )
        self.assertEqual(preview["status"], "PREVIEWED")
        confirmed = self.request(client, "POST", f"/api/holding-imports/{preview['batch_id']}/confirm")
        self.assertEqual((confirmed["status"], confirmed["applied"]), ("CONFIRMED", len(HOLDINGS)))
        return account_id

    def overview(self, client, account_id):
        return self.request(client, "GET", "/api/guardian/overview", params={"account_id": account_id})

    @staticmethod
    def holding_values(rows):
        return {
            (row["exchange"], row["symbol"]): (row["quantity"], row["sellable"], Decimal(row["avg_cost"]))
            for row in rows
        }

    def test_offline_startup_retains_imported_holdings_with_degraded_evidence(self):
        unavailable_sources = (
            "stock_zh_a_disclosure_report_cninfo", "stock_individual_notice_report", "stock_ggcg_em",
            "stock_restricted_release_queue_em", "stock_restricted_release_queue_sina",
            "stock_financial_analysis_indicator_em", "stock_financial_abstract",
        )
        with ExitStack() as stack:
            quotes = stack.enter_context(patch.object(guardian_routes, "fetch_tencent_quotes", side_effect=RuntimeError("offline")))
            for name in unavailable_sources:
                stack.enter_context(patch.object(akshare, name, side_effect=RuntimeError("offline")))
            limited = httpx.HTTPStatusError(
                "rate limited", request=httpx.Request("GET", PUBLIC_SOURCE), response=httpx.Response(429),
            )
            fund_flow = stack.enter_context(patch.object(akshare, "stock_fund_flow_individual_hist_em", side_effect=limited))
            client = stack.enter_context(self.running_app())
            with self.sessions() as db:
                self.assertEqual(db.scalar(text("SELECT version_num FROM alembic_version")), database.get_head_revision())
            account_id = self.import_holdings(client)
            self.request(client, "POST", "/api/guardian/risk-scan", json={"account_id": account_id})
            overview = self.overview(client, account_id)

        quotes.assert_called_once()
        fund_flow.assert_called_once()
        self.assertEqual(overview["account"]["id"], account_id)
        self.assertEqual(overview["pending_import_batches_count"], 0)
        self.assertEqual(self.holding_values(overview["holdings"]), HOLDINGS)
        # The first Eastmoney 429 backs off that source for the remaining instruments.
        self.assertEqual(overview["data_health"], {
            "quotes": {"ERROR": 3}, "risk": {"ERROR": 6, "RATE_LIMITED": 9}, "risk_coverage_gaps": 15,
        })
        for row in overview["holdings"]:
            self.assertEqual(row["quote"], {"price": None, "change_pct": None, "status": "ERROR", "as_of": None})
            self.assertEqual(len(row["risk"]), 5)
            for evidence in row["risk"]:
                self.assertEqual(evidence["completeness"], "UNKNOWN")
                self.assertIn("覆盖缺口", evidence["verdict"])

    def test_risk_scan_flows_into_overview_briefing_and_one_webhook(self):
        states = {"DISCLOSURE": "OK", "REDUCTION": "PARTIAL", "UNLOCK": "RATE_LIMITED",
                  "FINANCIAL": "ERROR", "FUND_FLOW": "UNSUPPORTED"}
        expected = {
            (exchange, symbol, domain): "STALE" if (symbol, domain) == ("000333", "FUND_FLOW") else state
            for exchange, symbol in HOLDINGS for domain, state in states.items()
        }

        def fetch(domain, symbol, exchange, start, end, **kwargs):
            status = expected[(exchange, symbol, domain)]
            if status == "OK":
                events = [{"title": "Disclosure evidence", "event_date": end, "source": "fixture",
                           "source_url": url, "details": {}}
                          for url in (PUBLIC_SOURCE, "http://localhost:8000/internal")]
                return RiskResult(status, "COMPLETE", end, events)
            if status == "PARTIAL":
                return RiskResult(status, "PARTIAL", end, detail="missing page")
            return RiskResult(status, detail=f"fixture {status}")

        with (
            patch.object(risk_evidence, "fetch_domain", side_effect=fetch),
            patch.object(guardian_routes, "fetch_tencent_quotes", return_value={}),
            patch.object(jobs, "fetch_tencent_quotes", return_value={}),
            patch.object(jobs.market_data, "get_major_indices", return_value=[]),
            patch.object(jobs.market_data, "get_market_radar", return_value={}),
            patch.object(notifications.httpx, "post", return_value=httpx.Response(200, json={"code": 0})) as webhook,
            self.running_app() as client,
        ):
            account_id = self.import_holdings(client)
            scan = self.request(client, "POST", "/api/guardian/risk-scan", json={"account_id": account_id})
            self.assertEqual(scan["account_id"], account_id)
            scanned = {(row["exchange"], row["symbol"], row["domain"]): row for row in scan["scans"]}
            self.assertEqual(len(scan["scans"]), len(expected))
            self.assertEqual({key: row["status"] for key, row in scanned.items()}, expected)
            with self.sessions() as db:
                stored = {
                    (row.exchange, row.symbol, row.domain): (row.status, row.id, row.completeness, set(row.evidence_refs))
                    for row in db.scalars(select(RiskFetchRecord))
                }
            self.assertEqual(stored, {
                key: (row["status"], row["fetch_id"], row["completeness"], set(row["evidence_refs"]))
                for key, row in scanned.items()
            })

            overview = self.overview(client, account_id)
            self.assertEqual(self.holding_values(overview["holdings"]), HOLDINGS)
            self.assertEqual(overview["data_health"]["risk"], {
                "OK": 3, "PARTIAL": 3, "STALE": 1, "RATE_LIMITED": 3, "ERROR": 3, "UNSUPPORTED": 2,
            })
            self.assertEqual(overview["data_health"]["risk_coverage_gaps"], 12)
            for holding in overview["holdings"]:
                for row in holding["risk"]:
                    self.assertEqual(row, scanned[(holding["exchange"], holding["symbol"], row["domain"])])

            self.request(client, "PUT", "/api/settings", json={"webhook_type": "feishu", "webhook_url": WEBHOOK_URL})
            briefing_request = {"kind": "MORNING", "account_id": account_id}
            first = self.request(client, "POST", "/api/briefings/generate", 201, json=briefing_request)
            webhook.assert_not_called()
            jobs._outbox_job_wrapper()
            second = self.request(client, "POST", "/api/briefings/generate", 201, json=briefing_request)
            jobs._outbox_job_wrapper()
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(first["trade_date"], self.now.date().isoformat())
            self.assertEqual(first["summary"]["account_id"], account_id)
            self.assertEqual({row["symbol"]: row["quantity"] for row in first["summary"]["real_holdings"]},
                             {symbol: values[0] for (_, symbol), values in HOLDINGS.items()})
            for state in set(expected.values()):
                self.assertIn(state, first["content"])
            self.assertEqual(self.overview(client, account_id)["latest_briefing"]["id"], first["id"])
            with self.sessions() as db:
                self.assertEqual(list(db.scalars(select(DailyBriefing.id))), [first["id"]])
                (outbox,) = db.scalars(select(NotificationOutbox)).all()
                self.assertEqual((outbox.account_id, outbox.trade_date, outbox.delivery_state, outbox.attempts),
                                 (account_id, first["trade_date"], "SENT", 1))
                webhook.assert_called_once_with(WEBHOOK_URL, json=outbox.payload, timeout=10.0)
                card = json.dumps(outbox.payload, ensure_ascii=False)
                self.assertIn(PUBLIC_SOURCE, card)
                self.assertIn("本机待办编号", card)
                self.assertNotRegex(card.lower(), r"localhost|127\.0\.0\.1|\[::1\]")

    def simulator_account(self, client):
        return self.request(client, "POST", "/api/guardian/accounts", 201, json={
            "name": "P7 simulator", "mode": "QMT_SIM", "broker_account_ref": BROKER_REF,
        })["id"]

    def open_bridge(self, account_id):
        bridge = QmtBridgeClient(mode="simulator", account_ref=BROKER_REF, state_file=self.directory / "simulator.json")
        self.addCleanup(bridge.close)
        bridge.start()
        self.assertIsNotNone(bridge.pid)
        reconciler = BrokerReconciler(bridge, self.sessions, account_id)
        self.assertTrue(reconciler.sync())
        return bridge, reconciler

    def phone_order(self, bridge, side, quantity, price, *, fill=False):
        order = bridge.request("SIM_EXTERNAL_ORDER", exchange="SZ", symbol=SYMBOL,
                               side=side, quantity=quantity, price=price)
        if fill:
            bridge.request("SIM_EXTERNAL_FILL", broker_order_id=order["broker_order_id"], quantity=quantity)
        return order["broker_order_id"]

    def next_trading_day(self, bridge):
        day = bridge.request("SIM_ROLLOVER")["broker_trading_day"]
        self.now = self.now + timedelta(days=1)
        self.assertEqual(day, self.now.date().isoformat())

    def test_reconcile_phone_fills_matches_simulator_holdings_and_cash(self):
        with patch.object(guardian_routes, "fetch_tencent_quotes", return_value={}), self.running_app() as client:
            account_id = self.simulator_account(client)
            bridge, reconciler = self.open_bridge(account_id)
            buy_id = self.phone_order(bridge, "BUY", 300, "10.25", fill=True)
            self.assertTrue(reconciler.sync())
            buy_snapshot = bridge.request("SNAPSHOT")
            self.next_trading_day(bridge)
            sell_id = self.phone_order(bridge, "SELL", 100, "10.50", fill=True)
            self.assertTrue(reconciler.sync())
            self.assertTrue(reconciler.sync())
            snapshot = bridge.request("SNAPSHOT")

            with self.sessions() as db:
                account = db.get(GuardianAccount, account_id)
                holdings = db.scalars(select(AccountHolding).filter_by(account_id=account_id)).all()
                trades = db.scalars(select(BrokerTrade).filter_by(account_id=account_id).order_by(BrokerTrade.id)).all()
                self.assertEqual(Decimal(account.cash), Decimal(snapshot["cash"]))
                self.assertEqual(account.source, "BROKER_SYNC")
                self.assertEqual(
                    {(row.exchange, row.symbol): (row.quantity, row.sellable, Decimal(row.avg_cost)) for row in holdings},
                    self.holding_values(snapshot["positions"]),
                )
                self.assertEqual([(row.broker_order_id, row.side, row.quantity, row.source) for row in trades],
                                 [(buy_id, "BUY", 300, "EXTERNAL"), (sell_id, "SELL", 100, "EXTERNAL")])
                self.assertEqual(
                    [(row.broker_trade_id, row.broker_trading_day, Decimal(row.price)) for row in trades],
                    [(row["broker_trade_id"], row["broker_trading_day"], Decimal(row["price"]))
                     for row in buy_snapshot["trades"] + snapshot["trades"]],
                )
            overview = self.overview(client, account_id)
            self.assertEqual(self.holding_values(overview["holdings"]), {("SZ", SYMBOL): (200, 200, Decimal("10.25"))})
            self.assertEqual(Decimal(overview["account"]["cash"]), Decimal("497975"))

    def quote(self, price, *, observed=None):
        return {"sz000001": {"symbol": SYMBOL, "name": "P7 Test Equity", "price": price,
                              "previous_close": 10, "as_of": (observed or self.now).isoformat()}}

    def test_monitor_sleep_gap_skips_missed_sell_and_only_dispatches_on_new_tick(self):
        with self.running_app() as client:
            account_id = self.simulator_account(client)
            bridge, reconciler = self.open_bridge(account_id)
            self.phone_order(bridge, "BUY", 300, "10.00", fill=True)
            self.next_trading_day(bridge)
            self.assertTrue(reconciler.sync())
            common = {"account_id": account_id, "symbol": SYMBOL, "side": "SELL", "quantity_cap": 100,
                      "expires_at": (self.now + timedelta(hours=2)).isoformat()}
            hard_stop = self.request(client, "POST", "/api/conditions", 201, json=common | {
                "rule_kind": "HARD_STOP_LOSS", "trigger_price": "9.50",
            })
            trailing_terms = common | {"rule_kind": "TRAILING_TAKE_PROFIT", "trailing_pct": "5"}
            trailing = self.request(client, "POST", "/api/conditions", 201, json=trailing_terms)
            trailing_url = f"/api/conditions/{trailing['id']}"
            self.request(client, "POST", f"{trailing_url}/revoke")
            trailing = self.request(client, "POST", f"{trailing_url}/arm", json=trailing_terms)
            self.assertEqual((hard_stop["status"], trailing["status"]), ("ARMED", "ARMED"))

            def scan(quote):
                with patch.object(monitor, "fetch_tencent_quotes", return_value=quote):
                    return self.request(client, "POST", "/api/monitor/scan-now")["conditions"]

            def rules():
                return {row["id"]: row for row in self.request(client, "GET", "/api/conditions",
                                                               params={"account_id": account_id})}

            self.now += timedelta(seconds=15)
            self.assertEqual(scan(self.quote(10.00))["triggered_rules"], 0)
            self.assertEqual(rules()[trailing["id"]]["high_watermark"], "10")
            missed = self.now + timedelta(seconds=15)
            self.now += timedelta(seconds=120)
            wake = scan(self.quote(9.40, observed=missed))
            self.assertEqual((wake["coverage_gap"], wake["paused_rules"], wake["triggered_rules"]), (True, 1, 0))
            armed = rules()
            self.assertEqual((armed[hard_stop["id"]]["status"], armed[hard_stop["id"]]["pause_reason"]),
                             ("ARMED", "SLEEP_GAP"))
            self.assertEqual((armed[trailing["id"]]["status"], armed[trailing["id"]]["pause_reason"]),
                             ("PAUSED", "SLEEP_GAP"))
            self.assertEqual(scan(self.quote(9.40))["triggered_rules"], 0)
            self.assertEqual(bridge.request("QUERY_ORDERS"), [])

            self.now += timedelta(seconds=15)
            self.assertEqual(scan(self.quote(9.40))["triggered_rules"], 1)
            self.assertEqual(scan(self.quote(9.40))["triggered_rules"], 0)
            self.assertEqual(rules()[hard_stop["id"]]["status"], "TRIGGERED")
            self.assertEqual(rules()[trailing["id"]]["status"], "PAUSED")
            (order,) = bridge.request("QUERY_ORDERS")
            self.assertEqual((order["source"], order["side"], order["quantity"], Decimal(order["price"])),
                             ("PLATFORM", "SELL", 100, Decimal("9.40")))
            (intent,) = self.request(client, "GET", "/api/execution/intents", params={"account_id": account_id})
            self.assertEqual((intent["status"], intent["source"], intent["condition_id"], intent["broker_order_id"]),
                             ("ACKNOWLEDGED", "ARMED_CONDITION", hard_stop["id"], order["broker_order_id"]))

    def test_persistent_halt_blocks_next_day_confirmation_until_resumed(self):
        def draft(client, account_id):
            return self.request(client, "POST", "/api/execution/intents", 201, json={
                "account_id": account_id, "symbol": SYMBOL, "side": "BUY", "price": "10.00", "quantity": 100,
            })

        def confirm(client, intent_id, token, status=200):
            return self.request(client, "POST", f"/api/execution/intents/{intent_id}/confirm", status,
                                json={"confirmation_token": token})

        with patch.object(order_service, "fetch_tencent_quotes", side_effect=lambda codes: self.quote(10.00)):
            with self.running_app() as client:
                account_id = self.simulator_account(client)
                bridge, reconciler = self.open_bridge(account_id)
                existing_order_id = self.phone_order(bridge, "BUY", 100, "10.00")
                self.assertTrue(reconciler.sync())
                first_engine = self.sessions.kw["bind"]
                pre_halt = draft(client, account_id)
                self.assertTrue(pre_halt["confirmation_token"])
                reason = "Operator kill switch"
                halt = self.request(client, "POST", "/api/execution/halt", json={"reason": reason})
                self.assertTrue(halt["is_halted"])
                (existing_order,) = bridge.request("QUERY_ORDERS")
                self.assertEqual((existing_order["broker_order_id"], existing_order["status"]),
                                 (existing_order_id, "ACKNOWLEDGED"))
                bridge.request("SIM_EXTERNAL_CANCEL", broker_order_id=existing_order_id)
                self.assertTrue(reconciler.sync())
                old_epoch = bridge.session_epoch
            self.assertIsNone(bridge.pid)

            self.now += timedelta(days=1)
            with self.running_app() as client:
                self.assertIsNot(self.sessions.kw["bind"], first_engine)
                bridge, reconciler = self.open_bridge(account_id)
                self.assertNotEqual(bridge.session_epoch, old_epoch)
                day = bridge.request("SIM_ROLLOVER")["broker_trading_day"]
                self.assertEqual(day, self.now.date().isoformat())
                order_id = self.phone_order(bridge, "BUY", 100, "10.00")
                self.assertTrue(reconciler.sync())
                status_url = f"/api/execution/status?account_id={account_id}"
                after_startup = self.request(client, "GET", status_url)
                self.assertTrue(after_startup["is_halted"])
                self.assertEqual(after_startup["halts"], [halt])
                with patch.object(bridge, "request_with_epoch", wraps=bridge.request_with_epoch) as ipc:
                    confirm(client, pre_halt["id"], pre_halt["confirmation_token"], 403)
                    blocked = draft(client, account_id)
                    self.assertIsNone(blocked["confirmation_token"])
                    self.assertFalse(blocked["risk"]["risk_passed"])
                    confirm(client, blocked["id"], pre_halt["confirmation_token"], 403)
                    cancel_url = "/api/execution/cancel-open-orders"
                    cancel = {"account_id": account_id}
                    self.request(client, "POST", cancel_url, 422, json=cancel)
                    self.request(client, "POST", cancel_url, 403, json=cancel | {"confirm_cancel": False})
                    ipc.assert_not_called()
                (open_order,) = bridge.request("QUERY_ORDERS")
                self.assertEqual((open_order["broker_order_id"], open_order["status"]), (order_id, "ACKNOWLEDGED"))
                canceled = self.request(client, "POST", cancel_url, json=cancel | {"confirm_cancel": True})
                self.assertEqual(canceled, {"requested": [order_id], "failed": []})
                self.assertEqual(bridge.request("QUERY_ORDERS")[0]["status"], "CANCELED")
                self.assertTrue(reconciler.sync())
                self.assertTrue(self.request(client, "GET", status_url)["is_halted"])

                resumed = self.request(client, "POST", "/api/execution/halt/resume", json={"resumed_by": "operator"})
                self.assertFalse(resumed["is_halted"])
                self.assertFalse(self.request(client, "GET", status_url)["is_halted"])
                allowed = draft(client, account_id)
                self.assertTrue(allowed["risk"]["risk_passed"], allowed["risk"])
                confirmed = confirm(client, allowed["id"], allowed["confirmation_token"])
                self.assertEqual(confirmed["status"], "ACKNOWLEDGED")
                confirm(client, allowed["id"], allowed["confirmation_token"], 403)
                (order,) = [row for row in bridge.request("QUERY_ORDERS") if row["source"] == "PLATFORM"]
                self.assertEqual((order["broker_order_id"], order["side"], order["quantity"]),
                                 (confirmed["broker_order_id"], "BUY", 100))

    def test_launcher_scripts_parse_and_keep_default_mode_free_of_reload(self):
        powershell_path = ROOT / "start.ps1"
        windows = powershell_path.read_text(encoding="utf-8")
        self.assertIn("Join-Path $PSScriptRoot 'backend'", windows)
        self.assertIn("Join-Path $PSScriptRoot 'frontend'", windows)
        self.assertIn("-WorkingDirectory $backendDirectory", windows)
        self.assertIn("-WorkingDirectory $frontendDirectory", windows)
        self.assertIn("if ($Dev) { $backendArgs += '--reload' }", windows)
        self.assertEqual(windows.count("--reload"), 1)
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        if powershell is not None:
            parse = (
                "$tokens = $errors = $null\n"
                "[void][System.Management.Automation.Language.Parser]::ParseFile("
                "(Resolve-Path -LiteralPath 'start.ps1').Path, [ref]$tokens, [ref]$errors)\n"
                "if ($errors.Count) { $errors | Out-String | Write-Output; exit 1 }"
            )
            parsed = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", parse],
                                    cwd=ROOT, capture_output=True, text=True, timeout=20)
            self.assertEqual(parsed.returncode, 0, parsed.stdout + parsed.stderr)

        script = (ROOT / "start.sh").read_bytes()
        self.assertTrue(script.strip())
        self.assertNotIn(b"\r", script)
        self.assertTrue(script.endswith(b"\n"))
        shell = script.decode("utf-8")
        self.assertIn('cd "$(dirname "$0")"', shell)
        self.assertIn('cd "$repo_root/backend"', shell)
        self.assertIn('cd "$repo_root/frontend"', shell)
        self.assertIn("\nmode=production\n", shell)
        self.assertIn('if [ "$mode" = development ]; then\n    set -- "$@" --reload\nfi', shell)
        self.assertEqual(shell.count("--reload"), 1)

        git = shutil.which("git.exe")
        git_bash = Path(git).parents[1] / "bin" / "bash.exe" if git else None
        interpreter = str(git_bash) if git_bash and git_bash.is_file() else shutil.which("bash") or shutil.which("sh")
        self.assertIsNotNone(interpreter, "No Bash or POSIX shell available to parse start.sh")
        parsed = subprocess.run([interpreter, "-n", "start.sh"], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(parsed.returncode, 0, parsed.stdout + parsed.stderr)


if __name__ == "__main__":
    unittest.main()
