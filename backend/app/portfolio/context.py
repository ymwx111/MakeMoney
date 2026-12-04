from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.risk_evidence import latest_risk_evidence
from app.models.entities import GuardianAccount, GuardianJournalScope, TradeJournalMemory
from app.portfolio.accounts import list_account_holdings
from app.portfolio.statements import normalize_instrument


def resolve_guardian_account(
    db: Session, account_id: int | None = None, *, include_paper: bool = False,
) -> GuardianAccount | None:
    accounts = select(GuardianAccount)
    if not include_paper:
        accounts = accounts.where(GuardianAccount.mode != "PAPER")
    if account_id is not None:
        return db.scalar(accounts.where(GuardianAccount.id == account_id))
    return db.scalar(accounts.order_by(GuardianAccount.id).limit(1))


def scoped_journal_query(account_id: int | None):
    query = select(TradeJournalMemory)
    if account_id is None:
        scope = select(GuardianJournalScope.memory_id).where(GuardianJournalScope.memory_id == TradeJournalMemory.id)
        return query.where(~scope.exists())
    return query.join(GuardianJournalScope, GuardianJournalScope.memory_id == TradeJournalMemory.id).where(
        GuardianJournalScope.account_id == account_id,
    )


def get_scoped_memories(db: Session, account_id: int, symbol: str, *, limit: int = 5) -> list[dict]:
    query = scoped_journal_query(account_id).where(TradeJournalMemory.symbol == symbol).order_by(
        TradeJournalMemory.created_at.desc(), TradeJournalMemory.id.desc(),
    ).limit(limit)
    return [
        {"id": row.id, "category": row.category, "title": row.title, "content": row.content,
         "symbol": row.symbol, "source": row.source}
        for row in db.scalars(query)
    ]


def attach_journal_scope(db: Session, memory: TradeJournalMemory, account_id: int) -> None:
    db.flush()
    db.add(GuardianJournalScope(memory_id=memory.id, account_id=account_id))


def build_guardian_context(
    db: Session, account_id: int | None = None, *, symbol: str | None = None, include_paper: bool = False,
) -> dict:
    account = resolve_guardian_account(db, account_id, include_paper=include_paper)
    output = {"account": None, "holdings": [], "memories": [], "risk": [], "evidence_refs": [], "risk_fetch_ids": []}
    if account is not None:
        output["account"] = {
            key: getattr(account, key) for key in ("id", "name", "mode", "source", "revision", "as_of", "coverage", "cash")
        }
    if account_id is not None and account is None:
        return output
    try:
        instrument = normalize_instrument(symbol) if symbol else None
    except ValueError:
        return output
    evidence = []
    for row in list_account_holdings(db, account.id) if account is not None else ():
        if instrument is not None and (row.exchange, row.symbol) != instrument:
            continue
        holding = {
            key: getattr(row, key) for key in (
                "id", "account_id", "exchange", "symbol", "name", "quantity", "sellable", "avg_cost",
                "stop_loss_price", "take_profit_price", "notes",
            )
        }
        risk = latest_risk_evidence(db, row.exchange, row.symbol)
        holding["risk"] = risk
        output["holdings"].append(holding)
        evidence.extend(risk)
    if instrument is not None:
        if not evidence:
            evidence = latest_risk_evidence(db, *instrument)
        if account is not None:
            output["memories"] = get_scoped_memories(db, account.id, instrument[1])
    output["risk"] = evidence
    output["evidence_refs"] = list(dict.fromkeys(ref for badge in evidence for ref in badge["evidence_refs"]))
    output["risk_fetch_ids"] = [badge["fetch_id"] for badge in evidence if badge["fetch_id"] is not None]
    return output
