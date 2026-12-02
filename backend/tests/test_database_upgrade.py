from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.core.config import settings
from app.core.runtime_guard import InstanceAlreadyRunningError, SingleInstanceLock
from app.main import app
from app.portfolio.accounts import (
    RevisionConflictError,
    ensure_default_manual_track_account,
    get_account_holding,
    get_guardian_account,
    upsert_account_holding,
)


LEGACY_FIXTURE = Path(__file__).parent / "fixtures" / "legacy_makemoney_sanitized.db"
LEGACY_REVISION = "0001_legacy"
RUNTIME_URL = "/api/runtime/bootstrap"
GUARDIAN_ACCOUNTS_URL = "/api/guardian/accounts"
RESET_URL = "/api/trades/account/reset"
TOKEN_HEADER = "X-MakeMoney-Token"
LOCAL_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:4200", "http://[::1]:3000")


class DatabaseUpgradeTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "p1.db"
        self.backup_directory = directory / "backups"
        self.url = URL.create("sqlite", database=str(self.path))
        self.enterContext(patch.object(settings, "database_backup_dir", self.backup_directory))
        self.enterContext(patch.object(settings, "app_env", "development"))
        self.enterContext(patch.object(settings, "enforce_session_token", False))

    def rows(self, query: str) -> list[tuple]:
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)) as db:
            return db.execute(query).fetchall()

    def legacy_snapshot(self) -> list[str]:
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)) as db:
            return list(db.iterdump())

    def assert_healthy_database(self):
        self.assertEqual(self.rows("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

    def new_engine(self):
        engine = database.create_database_engine(self.url)
        self.addCleanup(engine.dispose)
        return engine

    def bind_api_to_test_database(self):
        sessions = sessionmaker(bind=self.new_engine())

        def get_test_db():
            with sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {database.get_db: get_test_db}))
        return sessions

    def client(self, *, host="localhost", peer="127.0.0.1") -> TestClient:
        client = TestClient(app, base_url=f"http://{host}", client=(peer, 32100))
        self.addCleanup(client.close)
        return client

    def test_empty_database_migrates_to_head_and_enables_sqlite_pragmas(self):
        database.bootstrap_database(self.url)
        self.assertEqual(self.rows("SELECT version_num FROM alembic_version"), [(database.get_head_revision(),)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM real_holdings"), [(0,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_holdings"), [(0,)])
        with self.new_engine().connect() as connection:
            for name, expected in (
                ("journal_mode", "wal"), ("foreign_keys", 1), ("busy_timeout", 5000), ("synchronous", 2),
            ):
                with self.subTest(pragma=name):
                    self.assertEqual(connection.exec_driver_sql(f"PRAGMA {name}").scalar_one(), expected)
        self.assert_healthy_database()

    def test_legacy_fixture_backfills_every_holding_and_restart_is_idempotent(self):
        database.backup_sqlite_online(LEGACY_FIXTURE, self.path)
        original_rows = self.rows("SELECT * FROM real_holdings ORDER BY id")
        self.assertTrue(original_rows)
        original_holdings = self.rows("""
            SELECT id, broker_name, symbol, name, quantity, avg_cost, stop_loss_price, take_profit_price, notes
            FROM real_holdings ORDER BY id
        """)
        with patch.object(database.command, "stamp", wraps=database.command.stamp) as stamp:
            database.bootstrap_database(self.url)
            stamp.assert_called_once()
            self.assertEqual(stamp.call_args.args[1], LEGACY_REVISION)

        self.assertEqual(self.rows("SELECT version_num FROM alembic_version"), [(database.get_head_revision(),)])
        self.assertEqual(self.rows("SELECT * FROM real_holdings ORDER BY id"), original_rows)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_holdings"), [(len(original_holdings),)])
        self.assertCountEqual(
            self.rows("SELECT name, mode FROM guardian_accounts"),
            {(row[1], "MANUAL_TRACK") for row in original_holdings},
        )
        migrated_holdings = self.rows("""
            SELECT h.legacy_real_holding_id, a.name, h.symbol, h.name, h.quantity,
                   h.avg_cost, h.stop_loss_price, h.take_profit_price, h.notes
            FROM account_holdings AS h JOIN guardian_accounts AS a ON a.id = h.account_id
            ORDER BY h.legacy_real_holding_id
        """)
        for original, migrated in zip(original_holdings, migrated_holdings, strict=True):
            with self.subTest(legacy_id=original[0]):
                self.assertEqual(migrated[:5], original[:5])
                for old_amount, new_amount in zip(original[5:8], migrated[5:8], strict=True):
                    if old_amount is None:
                        self.assertIsNone(new_amount)
                    else:
                        self.assertIsNotNone(new_amount)
                        self.assertEqual(Decimal(new_amount), Decimal(str(old_amount)))
                self.assertEqual(migrated[8], original[8])

        before_restart = self.legacy_snapshot()
        with patch.object(database.command, "upgrade", side_effect=AssertionError("already at head")):
            database.bootstrap_database(self.url)
        self.assertEqual(self.legacy_snapshot(), before_restart)
        self.assert_healthy_database()

    def test_unknown_schema_is_diagnosed_without_modifying_source(self):
        database.backup_sqlite_online(LEGACY_FIXTURE, self.path)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE INDEX unexpected_index ON real_holdings(quantity)")
        before = self.path.read_bytes()
        with self.assertRaises(database.UnknownSchemaError):
            database.bootstrap_database(self.url)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.rows("PRAGMA journal_mode"), [("delete",)])

    def test_migration_failure_restores_online_backup_even_after_partial_commit(self):
        database.backup_sqlite_online(LEGACY_FIXTURE, self.path)
        before = self.legacy_snapshot()

        def failing_upgrade(config, _revision):
            connection = config.attributes["connection"]
            connection.exec_driver_sql("UPDATE real_holdings SET quantity = quantity + 1")
            connection.exec_driver_sql("CREATE TABLE partial_migration (id INTEGER PRIMARY KEY)")
            connection.commit()
            self.assertNotEqual(self.legacy_snapshot(), before)
            raise RuntimeError("injected migration failure")

        with patch.object(database.command, "upgrade", side_effect=failing_upgrade):
            with self.assertRaisesRegex(RuntimeError, "injected migration failure"):
                database.bootstrap_database(self.url)
        self.assertEqual(self.legacy_snapshot(), before)
        backups = list(self.backup_directory.glob("*.db"))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(f"{backups[0].as_uri()}?mode=ro", uri=True)) as db:
            self.assertEqual(list(db.iterdump()), before)
        self.assert_healthy_database()

    def test_paper_reset_preserves_guardian_and_legacy_holdings(self):
        database.backup_sqlite_online(LEGACY_FIXTURE, self.path)
        database.bootstrap_database(self.url)
        self.bind_api_to_test_database()
        self.assertGreater(self.rows("SELECT COUNT(*) FROM positions")[0][0], 0)
        self.assertGreater(self.rows("SELECT COUNT(*) FROM trade_orders")[0][0], 0)
        protected_tables = ("guardian_accounts", "account_holdings", "real_holdings")
        before = {table: self.rows(f"SELECT * FROM {table} ORDER BY id") for table in protected_tables}

        response = self.client().post(RESET_URL, json={"initial_capital": 125_000})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM positions"), [(0,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM trade_orders"), [(0,)])
        self.assertEqual(
            self.rows("SELECT initial_capital, cash, realized_pnl FROM account_state WHERE id = 1"),
            [(125_000.0, 125_000.0, 0.0)],
        )
        for table, rows in before.items():
            with self.subTest(table=table):
                self.assertTrue(rows)
                self.assertEqual(self.rows(f"SELECT * FROM {table} ORDER BY id"), rows)

    def test_second_lifespan_cannot_start_scheduler_while_lock_is_held(self):
        sessions = sessionmaker(bind=self.new_engine())
        lock_path = self.path.parent / "makemoney.lock"

        def bootstrap_with_lock_check():
            with self.assertRaises(InstanceAlreadyRunningError):
                with SingleInstanceLock(lock_path):
                    self.fail("second instance acquired lock during migration")
            database.bootstrap_database(self.url)

        with (
            patch("app.core.runtime_guard.DATA_DIR", self.path.parent),
            patch("app.main.SessionLocal", sessions),
            patch("app.main.bootstrap_database", side_effect=bootstrap_with_lock_check) as bootstrap,
            patch("app.main.start_scheduler") as start_scheduler,
            self.client() as first,
        ):
            self.assertIs(first.get(RUNTIME_URL).json()["instance_locked"], True)
            with self.assertRaises(InstanceAlreadyRunningError):
                with self.client():
                    self.fail("second instance started")
            bootstrap.assert_called_once_with()
            start_scheduler.assert_called_once_with()
        with SingleInstanceLock(lock_path) as lock:
            self.assertTrue(lock.locked)

    def test_cors_allows_loopback_and_rejects_every_foreign_origin(self):
        client = self.client()
        preflight_headers = {
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": TOKEN_HEADER,
        }
        for origin in LOCAL_ORIGINS:
            with self.subTest(origin=origin):
                response = client.options(RESET_URL, headers={**preflight_headers, "Origin": origin})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), origin)
                self.assertIn(TOKEN_HEADER.lower(), response.headers["Access-Control-Allow-Headers"].lower())
        for origin in ("https://evil.example", "http://localhost.evil.example:5173", "null", "https://localhost:5173"):
            with self.subTest(origin=origin):
                get = client.get("/health", headers={"Origin": origin})
                preflight = client.options(RESET_URL, headers={**preflight_headers, "Origin": origin})
                for response in (get, preflight):
                    self.assertEqual(response.status_code, 403, response.text)
                    self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        duplicate_origins = [("Origin", LOCAL_ORIGINS[0]), ("Origin", "https://evil.example")]
        self.assertEqual(client.get("/health", headers=duplicate_origins).status_code, 403)

    def test_session_token_protects_sensitive_writes_and_bootstrap_is_loopback_only(self):
        database.bootstrap_database(self.url)
        self.bind_api_to_test_database()
        client = self.client()
        origin = {"Origin": LOCAL_ORIGINS[0]}
        with patch.object(settings, "enforce_session_token", True):
            bootstrap = client.get(RUNTIME_URL, headers=origin)
            self.assertEqual(bootstrap.status_code, 200, bootstrap.text)
            self.assertEqual(bootstrap.headers.get("Cache-Control"), "no-store")
            data = bootstrap.json()
            self.assertEqual(set(data), {"session_token", "mode", "instance_locked"})
            self.assertEqual(data["mode"], "development")
            self.assertFalse(data["instance_locked"])
            self.assertTrue(data["session_token"])
            for remote_client, headers in (
                (self.client(peer="198.51.100.1"), {"X-Forwarded-For": "127.0.0.1"}),
                (self.client(host="evil.example"), {}),
                (client, {"Origin": "https://evil.example"}),
            ):
                response = remote_client.get(RUNTIME_URL, headers=headers)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertNotIn("session_token", response.json())

            for method, path in (
                ("POST", RESET_URL),
                ("POST", "/api/monitor/rules"),
                ("POST", "/api/real-holdings"),
                ("POST", "/api/strategies/deployed"),
                ("PUT", "/api/settings"),
                ("POST", GUARDIAN_ACCOUNTS_URL),
            ):
                with self.subTest(path=path):
                    denied = client.request(method, path, json={}, headers=origin)
                    self.assertEqual(denied.status_code, 403, denied.text)
                    self.assertEqual(denied.headers.get("Access-Control-Allow-Origin"), LOCAL_ORIGINS[0])

            payload = {"name": "P1 tracking account", "cash": "1234.50"}
            denied = client.post(GUARDIAN_ACCOUNTS_URL, json=payload, headers={**origin, TOKEN_HEADER: "invalid"})
            self.assertEqual(denied.status_code, 403, denied.text)
            self.assertEqual(client.get(GUARDIAN_ACCOUNTS_URL).json(), [])
            allowed = client.post(
                GUARDIAN_ACCOUNTS_URL, json=payload, headers={**origin, TOKEN_HEADER: data["session_token"]},
            )
            self.assertEqual(allowed.status_code, 201, allowed.text)
            account = allowed.json()
            self.assertEqual((account["name"], account["cash"], account["mode"], account["revision"]),
                             (payload["name"], payload["cash"], "MANUAL_TRACK", 0))
            self.assertEqual(client.get(GUARDIAN_ACCOUNTS_URL).json(), [account])

        for mode in ("production", "live"):
            with self.subTest(mode=mode), patch.object(settings, "app_env", mode):
                self.assertEqual(client.put("/api/settings", json={}).status_code, 403)

    def test_holding_upsert_increments_revision_and_rejects_stale_writes(self):
        database.bootstrap_database(self.url)
        sessions = sessionmaker(bind=self.new_engine())
        with sessions.begin() as db:
            account = ensure_default_manual_track_account(db)
            account_id = account.id
            self.assertEqual(ensure_default_manual_track_account(db).id, account_id)
            holding = upsert_account_holding(
                db, account_id, expected_revision=0, exchange="SH", symbol="600000",
                quantity=100, avg_cost=Decimal("13.1234"),
            )
            holding_id = holding.id
        with sessions.begin() as db:
            self.assertEqual(get_guardian_account(db, account_id).revision, 1)
            with self.assertRaises(RevisionConflictError):
                upsert_account_holding(db, account_id, expected_revision=0, exchange="SH", symbol="600000", quantity=200)
            saved = get_account_holding(db, account_id, "SH", "600000")
            self.assertEqual((saved.quantity, saved.avg_cost), (100, "13.1234"))
            updated = upsert_account_holding(
                db, account_id, expected_revision=1, exchange="SH", symbol="600000", quantity=150,
            )
            self.assertEqual((updated.id, updated.quantity), (holding_id, 150))
        self.assertEqual(self.rows("SELECT revision FROM guardian_accounts"), [(2,)])

    def test_disk_wal_supports_two_minutes_of_concurrent_reads_and_writes(self):
        database.bootstrap_database(self.url)
        engine = self.new_engine()
        writers, readers = 3, 2
        operation_seconds = 120
        deadline = 0.0

        def start_together():
            nonlocal deadline
            deadline = monotonic() + operation_seconds

        ready = Barrier(writers + readers, action=start_together, timeout=10)

        def exercise_connection(worker: int):
            write = worker < writers
            operations = 0
            with engine.connect() as connection:
                connection_id = id(connection.connection.driver_connection)
                ready.wait()
                while monotonic() < deadline:
                    with connection.begin():
                        if write:
                            connection.exec_driver_sql(
                                "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
                                (f"wal-{worker}-{operations}", str(operations)),
                            )
                        else:
                            connection.exec_driver_sql("SELECT COUNT(*) FROM app_settings").scalar_one()
                    operations += 1
                    sleep(0.005)
            return connection_id, operations

        with ThreadPoolExecutor(max_workers=writers + readers) as executor:
            futures = [executor.submit(exercise_connection, worker) for worker in range(writers + readers)]
            results = [future.result(timeout=operation_seconds + 25) for future in futures]

        self.assertTrue(self.path.is_file())
        self.assertGreaterEqual(monotonic(), deadline)
        self.assertEqual(len({connection_id for connection_id, _ in results}), writers + readers)
        self.assertTrue(all(operations > 0 for _, operations in results))
        committed = dict(self.rows("SELECT key, value FROM app_settings ORDER BY key"))
        total_expected = sum(operations for _, operations in results[:writers])
        self.assertEqual(len(committed), total_expected)
        for worker, (_, operations) in enumerate(results[:writers]):
            expected = {f"wal-{worker}-{index}": str(index) for index in range(operations)}
            self.assertTrue(expected.items() <= committed.items(), f"lost or changed writes from worker {worker}")
        self.assert_healthy_database()


if __name__ == "__main__":
    unittest.main()
