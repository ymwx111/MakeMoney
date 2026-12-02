from __future__ import annotations

import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.guardian_routes import HoldingUpsert, _advance_revision, _apply_edits
from app.api.monitor_routes import MonitorRuleCreate
from app.models.entities import AccountHolding, GuardianAccount, MonitorRule, TeamArtifact
from app.portfolio.accounts import get_account_holding
from app.portfolio.statements import normalize_instrument
from app.team.research_plan import security_name
from app.team.workspace import _lock_session


def confirm_research_artifact(
    db: Session, session_id: int, artifact_id: int, account_id: int | None, changes: dict,
) -> dict:
    if not _lock_session(db, session_id):
        raise HTTPException(status_code=404, detail="投研会话不存在")
    artifacts = select(TeamArtifact).where(TeamArtifact.session_id == session_id, TeamArtifact.artifact_type == "research")
    artifact = db.scalar(artifacts.where(TeamArtifact.id == artifact_id))
    if artifact is None:
        raise HTTPException(status_code=404, detail="草稿不存在")
    draft = json.loads(artifact.payload_json)
    kind = draft.get("kind")
    if kind not in {"holding", "reminder"} or not draft.get(kind):
        raise HTTPException(status_code=422, detail="该结果没有可以确认的业务草稿")
    scope = (draft.get("account") or {}).get("id")
    if kind == "holding" and account_id != scope:
        raise HTTPException(status_code=409, detail="请在草稿对应的账户中确认")
    if draft.get("receipt"):
        return draft["receipt"]
    newer_drafts = db.scalars(artifacts.where(TeamArtifact.id > artifact_id))
    for candidate in newer_drafts:
        newer = json.loads(candidate.payload_json)
        if draft.get("draft_family") and newer.get("draft_family") == draft["draft_family"]:
            raise HTTPException(status_code=409, detail="已有更新的草稿。请确认最近一版")
    try:
        if kind == "reminder":
            requested = dict(draft["reminder"])
            if changes.get("threshold") is not None:
                value = changes["threshold"]
                if requested["rule_type"].startswith("CHANGE_PCT"):
                    value = -abs(value) if requested["rule_type"].endswith("BELOW") else value
                    if not -100 <= value <= 100 or (value < 0 and requested["rule_type"].endswith("ABOVE")):
                        raise ValueError("涨跌幅必须位于 ±100% 内")
                elif value <= 0:
                    raise ValueError("价格须大于 0")
                requested["threshold"] = value
            fields = MonitorRuleCreate.model_validate(requested)
            row = MonitorRule(**fields.model_dump(), name=security_name(fields.symbol))
            db.add(row)
            db.flush()
            receipt = {"rule_id": row.id, "status": "ACTIVE", "scope": "全局标的提醒", "threshold": fields.threshold}
            draft["reminder"] = requested
        else:
            requested = dict(draft["holding"])
            if changes.get("quantity") is not None:
                requested["quantity"] = changes["quantity"]
            if "cost_price" in changes:
                requested["avg_cost"] = changes["cost_price"]
            receipt = _confirm_holding(db, scope, requested)
            draft["holding"] = requested
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="草稿包含无效字段，请重新生成") from exc
    draft["receipt"] = receipt
    artifact.payload_json = json.dumps(draft, ensure_ascii=False, allow_nan=False)
    db.commit()
    return receipt


def _confirm_holding(db: Session, account_id: int, draft: dict) -> dict:
    account = db.get(GuardianAccount, account_id)
    if account is None or account.mode != "MANUAL_TRACK":
        raise HTTPException(status_code=422, detail="请在手工记账账户中录入持仓")
    values = {key: draft[key] for key in ("symbol", "name", "quantity")}
    if draft.get("avg_cost") is not None:
        values["avg_cost"] = draft["avg_cost"]
    fields = HoldingUpsert.model_validate(values)
    exchange, symbol = normalize_instrument(fields.symbol)
    revision = _advance_revision(db, account_id, draft["expected_revision"])
    row = get_account_holding(db, account_id, exchange, symbol)
    if row is None:
        row = AccountHolding(account_id=account_id, exchange=exchange, symbol=symbol)
        db.add(row)
    _apply_edits(row, fields.model_dump(exclude_unset=True, exclude={"symbol", "exchange"}))
    db.flush()
    return {"holding_id": row.id, "account_id": account_id, "revision": revision, "status": "RECORDED"}
