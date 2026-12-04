from __future__ import annotations

import asyncio
import json
import math
import os
import re
from contextlib import aclosing
from datetime import datetime
from typing import Any, AsyncGenerator
from urllib.parse import quote
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.entities import AgentTeamsSessionRoom, TeamArtifact, TeamMessage
from app.team.agentteams_control import AgentTeamsConfig, AgentTeamsUnavailable, load_agentteams_config
from app.team.orchestrator import _persist_message, serialize_artifact, serialize_message
from app.team.workspace import _lock_session, _turn_record, public_artifact


_MATRIX = "/_matrix/client/v3"
_OFFLINE = "无法连接 AgentTeams 投研服务。请检查 Docker、AgentTeams 容器、Matrix 网关和登录配置。"
_MENTIONS = {
    "@行情分析师": "@market-analyst",
    "@量化研究员": "@quant-researcher",
    "@风控与持仓顾问": "@risk-portfolio-advisor",
}
_TOOL_LABELS = {
    "lookup_stock": "证券检索", "get_live_quote": "实时行情", "get_intraday_chart": "分时走势",
    "get_daily_bars_and_stats": "日线与区间统计", "compare_stocks": "证券对比",
    "run_event_study": "事件研究", "run_strategy_backtest": "策略回测",
    "get_market_radar": "市场雷达", "get_stock_risk_and_news": "风险与资讯",
    "get_portfolio_and_journal": "持仓与投研日志", "draft_action": "工作台操作草稿",
    "present_canvas_view": "生成结构化画布视图",
}
_MCP_TOOL = re.compile(r"(?:mcp[-_])?makemoney[._:-]+([a-z][a-z0-9_]*)")
_TURN_LOCKS: WeakValueDictionary[tuple, asyncio.Lock] = WeakValueDictionary()
_LOGIN: tuple[AgentTeamsConfig, str, str] | None = None


async def _matrix_request(client: httpx.AsyncClient, cfg: AgentTeamsConfig, method: str, path: str, **kwargs) -> dict:
    global _LOGIN
    for attempt in range(2):
        login = _LOGIN
        if login is None or login[0] != cfg:
            response = await client.post(f"{_MATRIX}/login", json={
                "type": "m.login.password",
                "identifier": {"type": "m.id.user", "user": cfg.matrix_user},
                "password": cfg.matrix_password,
                "initial_device_display_name": "MakeMoney",
            })
            response.raise_for_status()
            data = response.json()
            login = (cfg, data["access_token"], data.get("user_id") or cfg.matrix_user)
            _LOGIN = login
        response = await client.request(method, f"{_MATRIX}{path}", headers={"Authorization": f"Bearer {login[1]}"}, **kwargs)
        if response.status_code == 401 and attempt == 0:
            if _LOGIN is login:
                _LOGIN = None
            continue
        response.raise_for_status()
        return response.json()
    raise AgentTeamsUnavailable(_OFFLINE)


def _outbound_prompt(session_id: int, turn_id: int, message: str, **context: Any) -> str:
    for alias, name in _MENTIONS.items():
        message = message.replace(alias, name)
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    fields = {"session_id": session_id, "turn_id": turn_id, "today": today, **context}
    lines = [f"{key}: {value}" for key, value in fields.items() if value is not None]
    return "\n".join(["[MakeMoney Context]", *lines, "[/MakeMoney Context]", "", message])


def _tool_labels(blocks: Any):
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "tool_call":
            continue
        data = block.get("tool_call") or block.get("payload") or block.get("data") or block
        if not isinstance(data, dict):
            continue
        name = data.get("name") or data.get("tool_name") or data.get("toolName") or data.get("tool")
        if isinstance(name, str):
            if name in _TOOL_LABELS:
                yield name, _TOOL_LABELS[name]
                continue
            match = _MCP_TOOL.search(name)
            if match and match[1] in _TOOL_LABELS:
                yield match[1], _TOOL_LABELS[match[1]]
                continue
        # Some harnesses invoke registered MCP tools via mcporter in a shell tool.
        for match in _MCP_TOOL.finditer(json.dumps(data, ensure_ascii=False)):
            tool = match[1]
            if tool in _TOOL_LABELS:
                yield tool, _TOOL_LABELS[tool]


def _chat_timeout() -> float:
    try:
        value = float(os.environ.get("MAKEMONEY_AGENTTEAMS_CHAT_TIMEOUT", "120"))
        if math.isfinite(value) and value > 0:
            return value
    except ValueError:
        pass
    return 120.0


def _status(message: str, turn_id: int) -> dict:
    return {"event": "status", "data": {"message": message, "turn_id": turn_id}}


def _error(message: str) -> dict:
    return {"event": "error", "data": {"message": message}}


def _save_cursor(db: Session, session_id: int, cursor: str) -> None:
    if not _lock_session(db, session_id):
        db.rollback()
        return
    db.execute(update(AgentTeamsSessionRoom).where(AgentTeamsSessionRoom.session_id == session_id).values(matrix_since=cursor))
    db.commit()


def _replay(db: Session, session_id: int, user_message: dict) -> list[dict]:
    turn = user_message["id"]
    frames = [{"event": "message", "data": user_message}]
    artifacts = db.scalars(select(TeamArtifact).where(
        TeamArtifact.session_id == session_id, TeamArtifact.artifact_type == "research", TeamArtifact.ref_id == str(turn),
    ).order_by(TeamArtifact.id))
    frames.extend({"event": "artifact", "data": public_artifact(serialize_artifact(row))} for row in artifacts)
    replies = db.scalars(select(TeamMessage).where(
        TeamMessage.session_id == session_id, TeamMessage.sender_role == "manager", TeamMessage.id > turn,
    ).order_by(TeamMessage.id))
    for row in replies:
        reply = serialize_message(row)
        if any(field.get("turn_id") == turn for field in reply["tool_calls"] if isinstance(field, dict)):
            frames.append({"event": "message", "data": reply})
            break
    if frames[-1]["event"] != "message" or frames[-1]["data"]["id"] == turn:
        frames.append(_status("该请求已接收。若回复尚未保存，请刷新会话查看结果。", turn))
    return frames


async def stream_agentteams_chat(
    db: Session, session_id: int, message: str, *, account_id: int | None = None,
    artifact_id: int | None = None, focus_symbol: str | None = None, focus_days: int | None = None,
    focus_range: dict | None = None, chart_context: dict | None = None, client_request_id: str = "",
) -> AsyncGenerator[dict[str, Any], None]:
    # Matrix replies and opaque sync cursors are ordered per room.
    lock = _TURN_LOCKS.setdefault((db.get_bind(), session_id), asyncio.Lock())
    async with lock:
        source = _stream_turn(
            db, session_id, message, account_id=account_id, artifact_id=artifact_id, focus_symbol=focus_symbol,
            focus_days=focus_days, focus_range=focus_range, chart_context=chart_context, client_request_id=client_request_id,
        )
        async with aclosing(source):
            async for frame in source:
                yield frame


async def _stream_turn(
    db: Session, session_id: int, message: str, *, account_id: int | None, artifact_id: int | None,
    focus_symbol: str | None, focus_days: int | None, focus_range: dict | None, chart_context: dict | None,
    client_request_id: str,
) -> AsyncGenerator[dict[str, Any], None]:
    done = {"event": "done", "data": {"session_id": session_id}}
    if not _lock_session(db, session_id):
        db.rollback()
        yield done
        return
    existing = _turn_record(db, session_id, client_request_id)
    if existing is not None:
        user_message, saved_scope = existing
        replay = _replay(db, session_id, user_message) if saved_scope == account_id else [
            _error("该请求标识已用于另一个账户，请在当前账户重新发送。"),
        ]
        db.rollback()
        for frame in replay:
            yield frame
        yield done
        return
    saved = _persist_message(
        db, session_id, "user", message, private_title=account_id is not None,
        tool_calls=[{"client_request_id": client_request_id, "account_id": account_id}],
    )
    if saved is None:
        yield done
        return
    turn_id = saved[0]["id"]
    yield {"event": "message", "data": saved[0]}
    room = db.get(AgentTeamsSessionRoom, session_id)
    room_id, cursor = (room.matrix_room_id, room.matrix_since) if room else ("", "")
    db.rollback()

    cfg = load_agentteams_config()
    initial_cursor = cursor
    observed_tools: dict[str, str] = {}
    reply_slots: dict[str, tuple[str, str]] = {}
    exec_status = ""
    error = None
    try:
        if not cfg.configured:
            raise AgentTeamsUnavailable(_OFFLINE)
        async with httpx.AsyncClient(
            base_url=cfg.matrix_url, headers={"Host": cfg.matrix_host}, trust_env=False, timeout=8.0,
        ) as client:
            async def matrix(method: str, path: str, **kwargs) -> dict:
                return await _matrix_request(client, cfg, method, path, **kwargs)

            if not room_id:
                created = await matrix("POST", "/createRoom", json={
                    "preset": "trusted_private_chat", "is_direct": True,
                    "invite": [cfg.manager_matrix_id], "name": f"MakeMoney #{session_id}",
                })
                room_id = created["room_id"]
                if not _lock_session(db, session_id):
                    db.rollback()
                    yield done
                    return
                # Preserve the private room if the Manager is still starting or a client disconnects.
                db.add(AgentTeamsSessionRoom(session_id=session_id, matrix_room_id=room_id))
                db.commit()

            room_path = f"/rooms/{quote(room_id, safe='')}"
            if not cursor:
                try:
                    async with asyncio.timeout(12):
                        while True:
                            members = await matrix("GET", f"{room_path}/joined_members")
                            if cfg.manager_matrix_id in members.get("joined", {}):
                                break
                            await asyncio.sleep(0.5)
                except TimeoutError:
                    raise AgentTeamsUnavailable("AgentTeams 投研经理暂未加入会话。请检查 Docker 和经理容器。") from None
                cursor = (await matrix("GET", "/sync", params={"timeout": 0}))["next_batch"]

            body = _outbound_prompt(
                session_id, turn_id, message, account_id=account_id, focus_symbol=focus_symbol, focus_days=focus_days,
                focus_range=f"{focus_range['start_date']}..{focus_range['end_date']}" if focus_range else None,
                attached_artifact_id=artifact_id,
                chart_context=json.dumps(chart_context, ensure_ascii=False, separators=(",", ":")) if chart_context else None,
            )
            sent = await matrix("PUT", f"{room_path}/send/m.room.message/mm-{session_id}-{turn_id}", json={
                "msgtype": "m.text", "body": body, "m.mentions": {"user_ids": [cfg.manager_matrix_id]},
            })
            sent_event_id = sent["event_id"]
            yield _status("AgentTeams 投研经理正在分析…", turn_id)

            loop = asyncio.get_running_loop()
            deadline = loop.time() + _chat_timeout()
            execution_at = receipt_at = None
            room_filter = json.dumps({"room": {"rooms": [room_id], "timeline": {"limit": 100}}}, separators=(",", ":"))
            while (remaining := deadline - loop.time()) > 0:
                if execution_at is not None:
                    remaining = min(remaining, execution_at + 3 - loop.time())
                elif receipt_at is not None and reply_slots:
                    remaining = min(remaining, receipt_at + 2 - loop.time())
                if remaining <= 0:
                    break
                poll = min(4.0, remaining)
                try:
                    async with asyncio.timeout(remaining):
                        sync = await matrix(
                            "GET", "/sync", params={"since": cursor, "timeout": int(poll * 1000), "filter": room_filter},
                            timeout=poll + 3,
                        )
                except TimeoutError:
                    break
                cursor = sync["next_batch"]
                events = sync.get("rooms", {}).get("join", {}).get(room_id, {}).get("timeline", {}).get("events", [])
                for index, event in enumerate(events):
                    if event.get("event_id") == sent_event_id:
                        events = events[index + 1:]
                        break
                for event in events:
                    sender = event.get("sender")
                    if not sender or (_LOGIN is not None and sender == _LOGIN[2]) or sender == cfg.matrix_user or sender.startswith(f"@{cfg.matrix_user}:"):
                        continue
                    content = event.get("content") or {}
                    relation = content.get("m.relates_to") or {}
                    if event.get("type") == "com.agentteams.session_receipt":
                        if relation.get("event_id") == sent_event_id and content.get("status") == "completed":
                            receipt_at = receipt_at or loop.time()
                        continue
                    if event.get("type") != "m.room.message":
                        continue

                    execution = content.get("com.agentteams.execution")
                    effective = content.get("m.new_content") or content
                    run = effective.get("org.agentteams.run") or content.get("org.agentteams.run") or {}
                    related = effective.get("org.agentteams.run_id") or run.get("run_id") or (relation.get("m.in_reply_to") or {}).get("event_id")
                    if isinstance(related, str) and related.startswith("$") and related != sent_event_id:
                        continue
                    if execution is not None:
                        if execution.get("run_id") != sent_event_id:
                            continue
                        state = execution.get("status")
                        if state == "running":
                            yield _status("投研经理已接收，正在推演与调用工具…", turn_id)
                        elif state in {"completed", "failed", "stopped"} and execution_at is None:
                            exec_status, execution_at = state, loop.time()

                    blocks = effective.get("org.agentteams.run.blocks") or content.get("org.agentteams.run.blocks") or run.get("blocks")
                    for tool, label in _tool_labels(blocks):
                        if tool not in observed_tools:
                            observed_tools[tool] = f"调用{label}工具"
                            yield _status(f"正在调用{label}工具…", turn_id)

                    if execution is not None or effective.get("msgtype") != "m.text":
                        continue
                    if effective.get("org.agentteams.progress_only") is True or content.get("org.agentteams.progress_only") is True:
                        continue
                    text = str(effective.get("body") or "").strip()
                    replace = relation.get("rel_type") == "m.replace"
                    if replace and effective is content and text.startswith("* "):
                        text = text[2:].lstrip()
                    if text.startswith(">") and "\n\n" in text:
                        text = text.split("\n\n", 1)[1].strip()
                    slot_id = relation.get("event_id") if replace else event.get("event_id")
                    if slot_id and text:
                        if sender != cfg.manager_matrix_id and slot_id not in reply_slots:
                            yield _status(f"{sender.split(':', 1)[0].lstrip('@')} 已返回研究进展…", turn_id)
                        reply_slots[slot_id] = (sender, text)

                if exec_status and (exec_status != "completed" or reply_slots):
                    break
    except AgentTeamsUnavailable as exc:
        error = str(exc)
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError):
        error = _OFFLINE
    finally:
        if cursor and cursor != initial_cursor:
            _save_cursor(db, session_id, cursor)

    reply = "\n\n".join(text for _, text in reply_slots.values())
    if error:
        yield _error(error)
    elif exec_status in {"failed", "stopped"} and (exec_status == "failed" or not reply):
        yield _error("AgentTeams 本轮运行未完成。请检查投研经理的模型配置和运行日志后重试。")
    elif exec_status == "completed" and not reply:
        yield _error("AgentTeams 已结束本轮，但投研经理没有返回可显示的回复。请检查经理运行日志。")
    elif not reply:
        yield _error("等待 AgentTeams 投研经理回复超时。请检查 Docker 容器和经理的模型连接。")
    else:
        scope = {"turn_id": turn_id, "account_id": account_id}
        calls = [{**scope, "tool": tool, "summary": summary} for tool, summary in observed_tools.items()]
        saved_reply = _persist_message(db, session_id, "manager", reply, sender_name="投研经理", tool_calls=calls or [scope])
        if saved_reply is not None:
            yield {"event": "message", "data": saved_reply[0]}
    yield done

