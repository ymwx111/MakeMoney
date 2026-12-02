from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
from typing import Generator

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings


logger = logging.getLogger(__name__)
LEGACY_REVISION = "0001_legacy"
# Keep the original schema checks, including the fingerprint required to stamp a legacy database.
_SCHEMA_FINGERPRINTS = {
    LEGACY_REVISION: "cd92e2398941c275871aaa3bd38233494d20636432d580f1916a895dc116eab7",
    "0002_guardian_accounts": "f11cfeb1e8e7f6ee9f4fb84b4cc40bb11794c1d24a1b42d737ccbf2c04aa0141",
}
_VERSION_TABLE_DDL = (
    "CREATE TABLE alembic_version ( version_num VARCHAR(32) NOT NULL, "
    "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num) )"
)


class UnknownSchemaError(RuntimeError):
    """The database cannot be safely upgraded from a known revision."""


def _alembic_config() -> Config:
    return Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))


def get_head_revision(scripts: ScriptDirectory | None = None) -> str:
    if scripts is None:
        scripts = ScriptDirectory.from_config(_alembic_config())
    head = scripts.get_current_head()
    if head is None:
        raise RuntimeError("No Alembic head revision is configured")
    return head


def create_database_engine(database_url: str | URL) -> Engine:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return create_engine(url)

    memory = url.database in (None, "", ":memory:")
    options = {"poolclass": StaticPool} if memory else {}
    db_engine = create_engine(url, connect_args={"check_same_thread": False}, **options)

    @event.listens_for(db_engine, "connect")
    def set_sqlite_pragmas(connection: sqlite3.Connection, _record) -> None:
        connection.execute("PRAGMA busy_timeout=5000")
        if not memory and connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError("SQLite could not enable WAL for the database")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")

    return db_engine


engine = create_database_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def backup_sqlite_online(src_path: str | Path, dst_path: str | Path) -> None:
    src, dst = Path(src_path).resolve(), Path(dst_path).resolve()
    if src == dst:
        raise ValueError("SQLite backup must have a separate destination")
    with closing(_read_only(src)) as source, closing(sqlite3.connect(dst, timeout=5)) as destination:
        source.backup(destination)


def _inspect_schema(db: sqlite3.Connection, label: str, valid_revisions: set[str]) -> tuple[str | None, list[str]]:
    rows = [
        (kind, name, table, " ".join(sql.split()) if sql else None)
        for kind, name, table, sql in db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema "
            "WHERE substr(name, 1, 7) <> 'sqlite_' ORDER BY type, name"
        )
    ]
    if not rows:
        return None, []

    version_table = next((row for row in rows if row[1] == "alembic_version"), None)
    if version_table is not None:
        if version_table != ("table", "alembic_version", "alembic_version", _VERSION_TABLE_DDL):
            raise UnknownSchemaError(f"{label} has an unexpected Alembic version table")
        versions = db.execute("SELECT version_num FROM alembic_version LIMIT 2").fetchall()
        if len(versions) != 1 or versions[0][0] not in valid_revisions:
            raise UnknownSchemaError(f"{label} has an unsupported Alembic revision {versions!r}")
        revision = versions[0][0]
        rows.remove(version_table)
    else:
        revision = None

    expected = _SCHEMA_FINGERPRINTS.get(revision or LEGACY_REVISION)
    if expected is not None:
        fingerprint = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode("utf-8")).hexdigest()
        if fingerprint != expected:
            raise UnknownSchemaError(f"{label} has an unrecognized SQLite schema ({fingerprint})")
    return revision, [name for kind, name, _, _ in rows if kind == "table"]


def _check_integrity(db: sqlite3.Connection) -> None:
    integrity = db.execute("PRAGMA integrity_check").fetchall()
    if integrity != [("ok",)]:
        raise RuntimeError(f"SQLite integrity check failed: {integrity!r}")
    violation = db.execute("PRAGMA foreign_key_check").fetchone()
    if violation is not None:
        raise RuntimeError(f"SQLite foreign key check failed: {violation!r}")


def _row_counts(db: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    counts = {}
    for table in tables:
        quoted_table = table.replace('"', '""')
        counts[table] = db.execute(f'SELECT COUNT(*) FROM "{quoted_table}"').fetchone()[0]
    return counts


def _check_migrated_rows(db: sqlite3.Connection, previous_counts: dict[str, int], revision: str | None) -> None:
    if _row_counts(db, list(previous_counts)) != previous_counts:
        raise RuntimeError("SQLite migration changed legacy table row counts")
    # Holdings are backfilled only when upgrading from the legacy baseline.
    if revision not in (None, LEGACY_REVISION):
        return
    migrated = db.execute(
        "SELECT COUNT(*) FROM account_holdings h "
        "JOIN real_holdings r ON r.id = h.legacy_real_holding_id"
    ).fetchone()[0]
    if migrated != previous_counts.get("real_holdings", 0):
        raise RuntimeError("SQLite migration did not backfill all legacy holdings")


def _prepare_backup(path: Path, head: str, valid_revisions: set[str]) -> tuple[Path, str | None, dict[str, int]]:
    directory = settings.database_backup_dir or path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = directory / f"{path.name}.pre-migration-{timestamp}.db"
    try:
        backup_sqlite_online(path, backup)
        with closing(sqlite3.connect(backup)) as db:
            # Keep snapshots self-contained even when the live database uses WAL.
            db.execute("PRAGMA journal_mode=DELETE")
            revision, tables = _inspect_schema(db, str(path), valid_revisions)
            _check_integrity(db)
            counts = _row_counts(db, tables) if revision != head else {}
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup, revision, counts


def bootstrap_database(database_url: str | URL | None = None) -> None:
    """Verify and migrate SQLite while the application holds its instance lock."""
    url = make_url(database_url if database_url is not None else settings.database_url)
    if url.get_backend_name() != "sqlite" or "uri" in url.query:
        raise ValueError("Database bootstrap requires a SQLite path or an in-memory SQLite URL")

    path = Path(url.database).resolve() if url.database not in (None, "", ":memory:") else None
    if path is not None and path.anchor.startswith("\\\\"):
        raise ValueError("SQLite needs a local database path")
    config = _alembic_config()
    scripts = ScriptDirectory.from_config(config)
    head = get_head_revision(scripts)
    valid_revisions = {script.revision for script in scripts.walk_revisions()}
    label = str(path) if path is not None else "In-memory database"
    backup = None
    revision = None
    counts = {}
    if path is not None and path.exists():
        backup, revision, counts = _prepare_backup(path, head, valid_revisions)
        if revision == head:
            backup.unlink()
            backup = None
        else:
            logger.info("Saved verified SQLite backup to %s", backup)

    target = engine if url == engine.url else create_database_engine(url)
    migration_started = False
    try:
        with target.connect() as connection:
            db = connection.connection.driver_connection
            if path is None:
                revision, tables = _inspect_schema(db, label, valid_revisions)
                counts = _row_counts(db, tables) if revision != head else {}
            if revision == head:
                _check_integrity(db)
                return

            config.attributes["connection"] = connection
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            migration_started = True
            if revision is None and counts:
                command.stamp(config, LEGACY_REVISION)
            command.upgrade(config, "head")
            migrated_revision, _ = _inspect_schema(db, label, valid_revisions)
            if migrated_revision != head:
                raise RuntimeError("Alembic did not reach the expected revision")
            _check_integrity(db)
            _check_migrated_rows(db, counts, revision)
            connection.commit()
    except BaseException:
        if path is not None and migration_started:
            target.dispose()
            if backup is not None:
                logger.warning("Restoring SQLite database from %s", backup)
                backup_sqlite_online(backup, path)
                with closing(_read_only(path)) as restored:
                    _check_integrity(restored)
            else:
                path.unlink(missing_ok=True)
        raise
    finally:
        if target is not engine:
            target.dispose()


def init_db() -> None:
    bootstrap_database()
