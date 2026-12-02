"""Durable Matrix receipts and immutable, public-only evidence for research workers."""
from contextlib import contextmanager, closing
import hashlib
import json
import math
import os
import re
import sqlite3

from app.core.config import DATA_DIR


@contextmanager
def database():
    path = os.environ.get("MAKEMONEY_AGENTTEAMS_STATE") or DATA_DIR / "agentteams_research.db"
    with closing(sqlite3.connect(path, timeout=2)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS public_snapshot (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS review (
                txn TEXT PRIMARY KEY, room TEXT NOT NULL, session_id TEXT NOT NULL,
                turn_id TEXT NOT NULL, snapshot TEXT, cursor TEXT NOT NULL,
                sent_event TEXT, result TEXT);
            CREATE TABLE IF NOT EXISTS tool_read (
                id INTEGER PRIMARY KEY, txn TEXT NOT NULL, snapshot TEXT NOT NULL,
                read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        """)
        yield conn


def freeze_public_chart(symbol, evidence):
    """Copy only market columns into the separate store exposed through MCP."""
    if not evidence:
        return ""
    meta = evidence.get("metadata", {})
    if meta.get("symbol") != symbol or evidence.get("spec", {}).get("mode") != "chart":
        raise ValueError("公开行情范围不匹配")
    bars = []
    for row in evidence.get("bars", []):
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(row.get("date", ""))):
            raise ValueError("行情日期无效")
        values = {"date": row["date"]}
        for key in ("open", "high", "low", "close", "volume"):
            number = row.get(key)
            values[key] = number if type(number) in (int, float) and math.isfinite(number) else None
        bars.append(values)
    fields = ("symbol", "requested_start", "requested_end", "actual_start", "actual_end",
              "source", "as_of", "adjustment", "frequency", "currency", "volume_unit",
              "coverage", "snapshot_id")
    payload = json.dumps({"metadata": {k: meta.get(k) for k in fields}, "bars": bars},
                         ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    snapshot = hashlib.sha256(payload.encode()).hexdigest()
    with database() as conn:
        conn.execute("INSERT OR IGNORE INTO public_snapshot VALUES (?, ?)", (snapshot, payload))
    return snapshot


def read_snapshot(txn, snapshot):
    with database() as conn:
        row = conn.execute("""
            SELECT p.payload FROM public_snapshot p JOIN review r ON p.id = r.snapshot
            WHERE r.txn = ? AND p.id = ?
        """, (txn, snapshot)).fetchone()
        if not row:
            return None
        conn.execute("INSERT INTO tool_read (txn, snapshot) VALUES (?, ?)", (txn, snapshot))
        return json.loads(row["payload"])
