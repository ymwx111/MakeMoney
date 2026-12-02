from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime
from typing import Any, AsyncGenerator
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.agents.deepseek_engine import _build_client, _extract_json
from app.core.settings_store import get_runtime_settings
from app.models.entities import TeamArtifact, TeamMessage, TeamSession
from app.team.orchestrator import _completion, _persist_message, serialize_message
from app.team.research import execute_research, missing, result
from app.team.research_plan import CAPABILITIES, get_symbols, plan_research


logger = logging.getLogger(__name__)
_PRIVATE = re.compile(r"我(?:的|账户|持仓)|账本|仓位|成本|提醒|买单|卖单|券商|实盘|委托|止损|银行卡")


def public_artifact(value: dict) -> dict:
    if value.get("artifact_type") != "research":
        return value
    payload = value["payload"]
    return {**value, "payload": {key: payload[key] for key in payload if key not in {"snapshot", "comparison_base"}}}


def _lock_session(db: Session, session_id: int) -> bool:
    locked = db.execute(update(TeamSession).where(TeamSession.id == session_id).values(updated_at=func.now()))
    return bool(locked.rowcount)


def _load_prior(
    db: Session, session_id: int, account_id: int | None, artifact_id: int | None,
) -> dict | None:
    query = select(TeamArtifact).where(TeamArtifact.session_id == session_id, TeamArtifact.artifact_type == "research")
    if artifact_id is not None:
        rows = db.scalars(query.where(TeamArtifact.id == artifact_id))
    else:
        rows = db.scalars(query.order_by(TeamArtifact.id.desc()).limit(30))
    for row in rows:
        raw = json.loads(row.payload_json)
        account = raw.get("account") or {}
        if account and account.get("id") != account_id:
            continue
        if not raw.get("spec") and artifact_id is None:
            continue
        return {**raw, "run_artifact_id": row.id}
    return None


def _turn_record(db: Session, session_id: int, request_id: str) -> tuple[dict, int | None] | None:
    if not request_id:
        return None
    requests = db.scalars(select(TeamMessage).where(
        TeamMessage.session_id == session_id, TeamMessage.sender_role == "user",
        TeamMessage.tool_calls_json.contains(request_id, autoescape=True),
    ).order_by(TeamMessage.id.desc()))
    for row in requests:
        fields = json.loads(row.tool_calls_json)
        for field in fields:
            if isinstance(field, dict) and field.get("client_request_id") == request_id:
                return serialize_message(row), field.get("account_id")
    return None


def _validate_chart_context(context: dict, prior: dict | None) -> None:
    if not prior:
        raise ValueError("请先选择当前会话的研究图表。")
    metadata = prior.get("metadata") or {}
    actual_start = metadata.get("actual_start")
    actual_end = metadata.get("actual_end")
    chosen = [context[key] for key in ("date", "start_date", "end_date") if context.get(key) is not None]
    if chosen:
        if not (actual_start and actual_end) and prior.get("kind") in {"kline", "event_study", "strategy", "compare"}:
            raise ValueError("原图表缺少可核对的行情区间。")
        if actual_start and actual_end:
            try:
                valid = all(isinstance(item, str) and date.fromisoformat(item).isoformat() == item
                            and actual_start <= item <= actual_end for item in chosen)
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("所选日期超出原图的有效时间范围。请从当前图表重新选择。")
    symbol = context.get("symbol")
    if symbol and symbol != (prior.get("spec") or {}).get("symbol") and prior.get("kind") != "compare":
        raise ValueError("所选图表的股票与原结果不一致。")


async def _ai_plan(
    config: dict, text: str, initial: dict, prior: dict | None, *, allow_llm: bool,
) -> dict:
    if not allow_llm or not (config.get("llm_api_key") or "").strip():
        return initial
    if initial["action"] not in {"open", "needs_rules", "needs_symbol", "explain"}:
        return initial
    # Private content and account evidence never go to the planner.
    if _PRIVATE.search(text) or (prior or {}).get("account"):
        return initial
    try:
        client = _build_client(config)
    except Exception:
        return initial
    if client is None:
        return initial
    scope = {key: initial.get(key) for key in ("symbol", "range") if initial.get(key)}
    try:
        raw = await asyncio.wait_for(_completion(
            client, [config.get("llm_fast_model", "")],
            "将 A 股投研问题转换为 JSON。允许 action: explanation, needs, daily。"
            "非行情问题返回 needs，给出具体所需数据 missing；只能返回可普适验证的概念解释，不得给未核实的事实和数值。"
            "daily 的 spec 字段：mode chart/event/strategy，symbol 六位 A股代码，start_date/end_date 为 ISO 日期，"
            "recent_bars，ma_windows，hold_days，position_pct，initial_capital，exit_at open/close，"
            "conditions/exit_conditions，combine/exit_combine all/any。规则 kind 可取 breakout/breakdown(window)，"
            "volume_ratio(window,multiplier)，ma_cross_up/down(fast,slow)，above_ma/below_ma(window)，"
            "return_above/below(window,threshold_pct)，compare(left,op,right)。比较操作 gt/gte/lt/lte/cross_up/cross_down，"
            "操作数为 {value:数字} 或 {field:open/high/low/close/volume,aggregate:value/mean/max/min,window,lag,multiplier}。"
            "明确保留每条条件。无法实现的条件放在 missing，不用相近规则替换。缺少不确定条件时问一句具体话。"
            "永远不运行代码或交易。JSON 格式 {action,spec,summary,missing}。",
            {"question": text, "today": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
             "scope": scope, "capabilities": CAPABILITIES},
        ), timeout=24)
    except TimeoutError:
        return initial
    parsed = _extract_json(raw)
    action = parsed.get("action")
    summary = parsed.get("summary")
    gaps = parsed.get("missing")
    gaps = [str(value)[:160] for value in gaps[:8]] if isinstance(gaps, list) else []
    if action == "daily" and not gaps:
        spec = parsed.get("spec")
        if isinstance(spec, dict) and re.fullmatch(r"[034689]\d{5}", str(spec.get("symbol", ""))):
            symbol = scope.get("symbol")
            if symbol and spec["symbol"] != symbol:
                return initial
            mode = spec.get("mode")
            if mode == "chart" and (spec["symbol"] == symbol or spec["symbol"] in get_symbols(text)):
                return {"action": "daily", "spec": {**spec, **(scope.get("range") or {})}}
            if mode in {"event", "strategy"}:
                return {"action": "strategy_draft", "spec": {**spec, **(scope.get("range") or {})},
                        "missing": [], "use_snapshot": False}
    if action in {"needs", "explanation"} and isinstance(summary, str) and summary.strip():
        return {"action": "model_text", "kind": "missing" if action == "needs" else "explanation",
                "summary": summary[:1200], "missing": gaps}
    return initial


async def stream_workspace_chat(
    db: Session, session_id: int, message: str, *, account_id: int | None = None,
    artifact_id: int | None = None, run_spec: dict | None = None,
    chart_context: dict | None = None, client_request_id: str = "",
    focus_symbol: str | None = None, focus_days: int | None = None, focus_range: dict | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    done = {"event": "done", "data": {"session_id": session_id}}
    if not _lock_session(db, session_id):
        db.rollback()
        yield done
        return
    existing = _turn_record(db, session_id, client_request_id)
    if existing is not None:
        existing, saved_scope = existing
        if saved_scope != account_id:
            db.rollback()
            yield {"event": "status", "data": {"message": "该请求标识已用于另一个账户，请在当前账户重新发送。"}}
            yield done
            return
        artifact_row = db.scalar(select(TeamArtifact).where(
            TeamArtifact.session_id == session_id, TeamArtifact.artifact_type == "research",
            TeamArtifact.ref_id == str(existing["id"]),
        ).order_by(TeamArtifact.id.desc()).limit(1))
        duplicate = None
        if artifact_row is not None:
            from app.team.orchestrator import serialize_artifact
            duplicate = public_artifact(serialize_artifact(artifact_row))
        db.rollback()
        yield {"event": "message", "data": existing}
        if duplicate is not None:
            yield {"event": "artifact", "data": duplicate}
        else:
            yield {"event": "status", "data": {"message": "该请求已接收。若连接中断，刷新会话查看结果。"}}
        yield done
        return
    # A direct lookup shows fresh public data. Only an explicitly attached artifact
    # can supply a previous strategy, frozen chart, or pending account action here.
    prior = _load_prior(db, session_id, account_id, artifact_id) if artifact_id or not focus_symbol else None
    config = get_runtime_settings(db)
    saved = _persist_message(db, session_id, "user", message,
                             tool_calls=[{"client_request_id": client_request_id, "account_id": account_id}],
                             private_title=account_id is not None)
    if saved is None:
        yield done
        return
    turn = saved[0]["id"]
    yield {"event": "message", "data": saved[0]}
    yield {"event": "status", "data": {"message": "正在核对研究对象、日期和可用数据…", "turn_id": turn}}
    if prior and prior.get("kind") == "reminder" and not prior.get("receipt") and re.search(r"^\s*(?:取消|撤回|不要|不设|别再|停掉)", message):
        plan = {"action": "cancel_reminder"}
    elif (prior and prior.get("kind") == "reminder" and re.search(r"改(?:成|为).{0,24}[元%％]", message)
            and not re.search(r"不要|取消|别再|不提醒", message) and run_spec is None):
        symbols = get_symbols(message)
        plan = {"action": "reminder", "symbol": symbols[0] if symbols else prior.get("spec", {}).get("symbol", ""),
                "revision_family": prior.get("draft_family") if not prior.get("receipt") else None}
    elif artifact_id is not None and prior is None:
        plan = {"action": "missing", "summary": "这个研究结果已不可用，请在当前会话重新选择看板。"}
    else:
        try:
            if chart_context:
                _validate_chart_context(chart_context, prior)
            plan = plan_research(message, prior=prior, run_spec=run_spec, chart_context=chart_context,
                                 focus_symbol=None if artifact_id else focus_symbol,
                                 focus_range=focus_range or ({"recent_bars": focus_days} if focus_days else None))
        except ValueError as exc:
            message_error = str(exc)
            if message_error.startswith(("请先选择", "原图表", "所选")):
                plan = {"action": "missing", "summary": message_error}
            else:
                plan = {"action": "missing", "summary": "日期或时间范围有误。请给出合法的起止日，例如 2024-01-01 到 2024-06-30。"}
        except OverflowError:
            plan = {"action": "missing", "summary": "日期或时间范围有误。请给出合法的起止日，例如 2024-01-01 到 2024-06-30。"}
    plan = await _ai_plan(config, message, plan, prior, allow_llm=run_spec is None)
    bind = db.get_bind()
    if plan["action"] == "cancel_reminder":
        output = result("reminder", "提醒草稿已撤回", "这个提醒草稿已撤回。", draft_family=prior.get("draft_family"),
                        spec=prior.get("spec", {}))
    elif plan["action"] == "model_text":
        output = result(plan["kind"], "分析依据", plan["summary"], missing=plan["missing"], capabilities=CAPABILITIES)
    else:
        labels = {"daily": "正在取数并计算看板…", "compare": "正在对齐各标的交易日…",
                  "market": "正在核对市场样本…", "events": "正在查询带日期的资料…"}
        if plan["action"] in labels:
            yield {"event": "status", "data": {"message": labels[plan["action"]], "turn_id": turn}}
        try:
            output = await asyncio.to_thread(execute_research, bind, message, plan, prior, account_id)
        except (ValueError, OverflowError) as exc:
            output = missing({"summary": str(exc)[:800], "spec": plan.get("spec", {}), "missing": ["请检查数据范围和规则参数"]})
        except Exception:
            logger.exception("Research workspace failure in %s", plan["action"])
            output = missing({"summary": "本轮取数或计算失败。可缩小范围或稍后再试。", "spec": plan.get("spec", {})})
    if (output["kind"] == "kline" and output.get("bars") and account_id is None
            and not _PRIVATE.search(message) and not (prior or {}).get("account")):
        try:
            from app.team.upstream import review_public_research
        except ModuleNotFoundError as exc:
            if exc.name != "app.team.upstream":
                raise
        else:
            try:
                review = await review_public_research(session_id=str(session_id), turn_id=str(turn),
                                                      symbol=output["spec"]["symbol"], evidence=output)
                if review:
                    output["upstream"] = review
            except Exception:
                logger.exception("Optional AgentTeams review failed")
    if output["kind"] == "reminder" and output.get("reminder"):
        output["draft_family"] = plan.get("revision_family") or f"reminder:{turn}"
    if output["kind"] == "holding" and output.get("holding"):
        output["draft_family"] = f"holding:{account_id}:{output['holding']['symbol']}"
    output.update(turn_id=turn, version=1)
    saved_answer = _persist_message(
        db, session_id, "manager", output["summary"],
        tool_calls=[{"tool": plan["action"], "turn_id": turn, "account_id": account_id, "summary": output["summary"][:200]}],
        artifact={"artifact_type": "research", "title": output["title"][:128],
                  "ref_id": str(turn), "payload": output},
    )
    if saved_answer is not None:
        response, artifact = saved_answer
        yield {"event": "artifact", "data": public_artifact(artifact)}
        yield {"event": "message", "data": response}
    yield done
