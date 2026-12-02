"""Opt-in AgentTeams v1.2.9 Manager review of public market data."""
import asyncio
import hashlib
import json
import math
import os
import re
import sqlite3
from urllib.parse import quote, urlsplit

import httpx

from app.team.upstream_store import database, freeze_public_chart


def _config():
    def setting(name):
        return os.environ.get("MAKEMONEY_AGENTTEAMS_" + name, "").strip()

    base, room, manager, token = (setting(k) for k in ("MATRIX_URL", "ROOM", "MANAGER", "TOKEN"))
    parts = urlsplit(base)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if (not parts.hostname or parts.username or parts.password or parts.query or parts.fragment
            or not (parts.scheme == "https" or parts.scheme == "http" and local)):
        raise ValueError("Matrix 地址需要 HTTPS 或本机回环地址")
    if not room.startswith("!") or not manager.startswith("@") or not token:
        raise ValueError("Matrix 配置缺少房间、经理或令牌")
    timeout = float(setting("TIMEOUT") or 8)
    if not math.isfinite(timeout) or not 0 < timeout <= 180:
        raise ValueError("Matrix 等待时间无效")
    return base.rstrip("/"), room, manager, token, timeout


def _text_result(event, manager, run, txn):
    if event.get("sender") != manager or event.get("type") != "m.room.message":
        return None
    content = event.get("content", {})
    eid = event.get("event_id")
    if not eid:
        return None
    execution = content.get("com.agentteams.execution", {})
    if execution.get("run_id") == run and execution.get("status") in ("failed", "stopped"):
        return {"status": execution["status"], "response_event_id": eid}
    if content.get("msgtype") != "m.text" or not isinstance(content.get("body"), str):
        return None
    body = content["body"].strip()
    relation = content.get("m.relates_to", {}).get("m.in_reply_to", {})
    marker = f"[{txn}]"
    if relation.get("event_id") == run:
        # Strip the Matrix plain-text fallback quotation from native replies.
        if body.startswith(">") and "\n\n" in body:
            body = body.split("\n\n", 1)[1].strip()
    elif not body.startswith(marker):
        return None
    body = body.removeprefix(marker).strip()
    return {"status": "received", "text": body[:12000], "response_event_id": eid} if body else None


async def verify_room(client, room, manager):
    who = await client.get("/_matrix/client/v3/account/whoami")
    who.raise_for_status()
    identity = who.json()["user_id"]
    path = "/_matrix/client/v3/rooms/" + quote(room, safe="")
    members = await client.get(path + "/joined_members")
    members.raise_for_status()
    if identity == manager or set(members.json()["joined"]) != {identity, manager}:
        raise ValueError("需要专用的双成员经理房间")
    encryption = await client.get(path + "/state/m.room.encryption")
    if encryption.status_code != 404 or encryption.json().get("errcode") != "M_NOT_FOUND":
        raise ValueError("需要能核对加密状态的非加密研究房间")
    return identity


async def _read_gap(client, room_path, room, manager, run, txn, since, until):
    # Page in chronological order. Empty filtered pages may still have a successor.
    cursor = since
    visited = set()
    while cursor and cursor != until and cursor not in visited:
        visited.add(cursor)
        response = await client.get(room_path + "/messages", params={
            "from": cursor, "to": until, "dir": "f", "limit": 100,
            "filter": json.dumps({"types": ["m.room.message"], "senders": [manager]}),
        })
        response.raise_for_status()
        page = response.json()
        for event in page["chunk"]:
            if event.get("room_id") == room:
                result = _text_result(event, manager, run, txn)
                if result:
                    return result, True
        cursor = page.get("end")
    return None, not cursor or cursor == until


async def _exchange(client, room, manager, session, turn, symbol, evidence, receipt):
    txn = receipt["transaction_id"]
    room_path = "/_matrix/client/v3/rooms/" + quote(room, safe="")
    sync_filter = json.dumps({"room": {"rooms": [room], "timeline": {
        "types": ["m.room.message"], "senders": [manager], "limit": 100}}}, separators=(",", ":"))

    async def sync(cursor=None):
        params = {"filter": sync_filter, "timeout": 1500 if cursor else 0}
        if cursor:
            params["since"] = cursor
        response = await client.get("/_matrix/client/v3/sync", params=params)
        response.raise_for_status()
        page = response.json()
        if not isinstance(page.get("next_batch"), str) or not page["next_batch"]:
            raise ValueError("Matrix 同步响应缺少游标")
        return page

    with database() as conn:
        state = conn.execute("SELECT * FROM review WHERE txn=?", (txn,)).fetchone()
    if state is None:
        # Save the cursor BEFORE sending, including on an interrupted first request.
        cursor = (await sync())["next_batch"]
        snapshot = freeze_public_chart(symbol, evidence)
        with database() as conn:
            conn.execute("""
                INSERT OR IGNORE INTO review (txn,room,session_id,turn_id,snapshot,cursor)
                VALUES (?,?,?,?,?,?)
            """, (txn, room, session, turn, snapshot, cursor))
            state = conn.execute("SELECT * FROM review WHERE txn=?", (txn,)).fetchone()
    run, snapshot, cursor = state["sent_event"], state["snapshot"], state["cursor"]
    if snapshot:
        receipt["evidence_id"] = snapshot
    if not run:
        await verify_room(client, room, manager)
        task = (f"请只核查 A 股 {symbol} 的公开日线资料，说明日期和来源。"
                "如无法取得证据请列出缺口。")
        if snapshot:
            task += (f"请委派行情 Worker 调用 read_public_chart，transaction_id={txn}，"
                     f"evidence_id={snapshot}。核对最后一个交易日的日期（YYYY-MM-DD）、"
                     "收盘价（保留两位小数）和成交量单位。")
        payload = {"msgtype": "m.text", "m.mentions": {"user_ids": [manager]},
                   "body": f"{manager} {task} 请以 [{txn}] 开始最终回复。"}
        sent = await client.put(f"{room_path}/send/m.room.message/{txn}", json=payload)
        sent.raise_for_status()
        run = sent.json().get("event_id")
        if not isinstance(run, str) or not run.startswith("$"):
            raise ValueError("Matrix 发送响应缺少事件编号")
        with database() as conn:
            conn.execute("UPDATE review SET sent_event=? WHERE txn=?", (run, txn))
    receipt["request_event_id"] = run
    if state["result"]:
        return {**receipt, **json.loads(state["result"])}
    while True:
        page = await sync(cursor)
        timeline = page.get("rooms", {}).get("join", {}).get(room, {}).get("timeline", {})
        result = None
        for event in timeline.get("events", []):
            result = _text_result(event, manager, run, txn)
            if result:
                break
        next_cursor = page["next_batch"]
        if timeline.get("limited") and not result:
            result, recovered = await _read_gap(client, room_path, room, manager, run, txn,
                                                cursor, next_cursor)
            if not recovered:
                return {**receipt, "status": "history_gap"}
        with database() as conn:
            if result:
                result["evidence_reads"] = conn.execute(
                    "SELECT COUNT(*) FROM tool_read WHERE txn=?", (txn,)
                ).fetchone()[0]
                conn.execute("UPDATE review SET result=? WHERE txn=? AND result IS NULL",
                             (json.dumps(result), txn))
            conn.execute("UPDATE review SET cursor=? WHERE txn=? AND cursor=?",
                         (next_cursor, txn, cursor))
            completed = conn.execute("SELECT result FROM review WHERE txn=?", (txn,)).fetchone()[0]
        if completed:
            return {**receipt, **json.loads(completed)}
        cursor = next_cursor


def transaction_id(base, room, manager, session_id, turn_id, symbol):
    key = json.dumps([base, room, manager, str(session_id), str(turn_id), symbol])
    return "mm-" + hashlib.sha256(key.encode()).hexdigest()[:32]


async def review_public_research(*, session_id: str, turn_id: str, symbol: str, evidence=None):
    """Only call for explicit public equity research. All other conversation stays local."""
    if os.environ.get("MAKEMONEY_AGENTTEAMS_ENABLED", "").strip().lower() not in {"true", "1"}:
        return None
    receipt = {"provider": "AgentTeams", "status": "unavailable"}
    try:
        if not re.fullmatch(r"[0-9]{6}", symbol):
            raise ValueError("证券代码无效")
        base, room, manager, token, timeout = _config()
        txn = transaction_id(base, room, manager, session_id, turn_id, symbol)
        receipt.update(room_id=room, manager_id=manager, transaction_id=txn)
        async with httpx.AsyncClient(base_url=base, headers={"Authorization": "Bearer " + token},
                                     trust_env=False, timeout=timeout) as client:
            async with asyncio.timeout(timeout):
                return await _exchange(client, room, manager, session_id, turn_id,
                                       symbol, evidence, receipt)
    except (httpx.TimeoutException, TimeoutError):
        return {**receipt, "status": "pending" if receipt.get("request_event_id") else "unconfirmed"}
    except httpx.HTTPStatusError as exc:
        return {**receipt, "http_status": exc.response.status_code}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, OSError):
        return receipt
