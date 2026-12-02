from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import case, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models.entities import (
    AccountHolding,
    GuardianAccount,
    HoldingImportBatch,
    HoldingImportRow,
    ManualTradeRecord,
)
from app.portfolio.accounts import RevisionConflictError, list_account_holdings
from app.portfolio.statements import ParsedStatement


HOLDING_COLUMNS = ("name", "quantity", "sellable", "avg_cost")
TRADE_KEY = ("trade_date", "exchange", "broker_trade_id")
TRADE_COLUMNS = (
    *TRADE_KEY, "symbol", "side", "quantity", "price", "name", "trade_time", "amount",
    "commission", "stamp_duty", "transfer_fee", "fees",
)
APPLICABLE_ACTIONS = {"ADD", "UPDATE"}


class ImportNotFoundError(LookupError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _get_account(db: Session, account_id: int) -> GuardianAccount:
    account = db.get(GuardianAccount, account_id, populate_existing=True)
    if account is None:
        raise ImportNotFoundError(f"Guardian account {account_id} was not found")
    return account


def _write_restriction(account: GuardianAccount) -> str | None:
    if account.mode in {"QMT_LIVE", "QMT_SIM"}:
        return "QMT holdings are broker-authoritative. Use the preview to reconcile with the broker snapshot."
    if account.mode != "MANUAL_TRACK":
        return "Manual holding writes and imports require a MANUAL_TRACK account."
    return None


def advance_manual_revision(
    db: Session,
    account_id: int,
    expected_revision: int,
    *,
    source: str | None = "MANUAL_EDIT",
    as_of: str | None = None,
    coverage: str | None = None,
) -> int:
    """Claim a write by advancing the revision in the caller's transaction."""
    values = {"revision": GuardianAccount.revision + 1}
    if source is not None:
        values.update(source=source, as_of=as_of or _utc_now())
    if coverage is not None:
        values["coverage"] = coverage
    revision = db.scalar(
        update(GuardianAccount)
        .where(
            GuardianAccount.id == account_id,
            GuardianAccount.mode == "MANUAL_TRACK",
            GuardianAccount.revision == expected_revision,
        )
        .values(**values)
        .returning(GuardianAccount.revision)
    )
    if revision is None:
        account = _get_account(db, account_id)
        raise RevisionConflictError(
            _write_restriction(account)
            or f"Account {account_id} changed from revision {expected_revision} to {account.revision}. Refresh and retry."
        )
    return revision


def _holding_values(row: dict) -> dict:
    return {key: row[key] for key in HOLDING_COLUMNS if row.get(key) is not None}


def _holding_changed(holding: AccountHolding, row: dict) -> bool:
    values = _holding_values(row)
    if "avg_cost" in values and holding.avg_cost is not None:
        if Decimal(values["avg_cost"]) == Decimal(holding.avg_cost):
            del values["avg_cost"]
    return any(getattr(holding, key) != value for key, value in values.items())


def preview_import_batch(
    db: Session,
    account_id: int,
    statement: ParsedStatement,
    *,
    source_kind: str,
    file_hash: str,
    coverage: str = "FULL",
    captured_at: str | None = None,
) -> dict:
    account = _get_account(db, account_id)
    batch = HoldingImportBatch(
        account_id=account.id,
        base_revision=account.revision,
        kind=statement.kind,
        source_kind=source_kind,
        file_hash=file_hash,
        coverage="PARTIAL" if source_kind == "SCREENSHOT_OCR" else coverage,
        captured_at=captured_at or _utc_now(),
        warnings=[],
    )
    db.add(batch)
    db.flush()
    # Read the revision and diff data together while the batch insert holds the SQLite write lock.
    db.refresh(account)
    batch.base_revision = account.revision
    restriction = _write_restriction(account)
    if restriction is not None:
        batch.warnings = [restriction]

    holdings = {}
    seen_trades = set()
    if statement.kind == "HOLDING":
        holdings = {(holding.exchange, holding.symbol): holding for holding in list_account_holdings(db, account_id)}
    else:
        trade_dates = {row.normalized["trade_date"] for row in statement.rows if row.normalized}
        seen_trades = set(db.execute(
            select(ManualTradeRecord.trade_date, ManualTradeRecord.exchange, ManualTradeRecord.broker_trade_id)
            .where(ManualTradeRecord.account_id == account_id, ManualTradeRecord.trade_date.in_(trade_dates))
        ))

    rows = []
    seen_holdings = set()
    for source in statement.rows:
        row = source.normalized
        warnings = list(source.warnings)
        if not row:
            action = "INVALID_SKIP"
        elif statement.kind == "TRADE":
            key = tuple(row[column] for column in TRADE_KEY)
            action = "DUPLICATE_SKIP" if key in seen_trades else "ADD"
            if action == "DUPLICATE_SKIP":
                warnings.append("This broker trade ID already appears for this exchange and trade date.")
            seen_trades.add(key)
        else:
            key = (row["exchange"], row["symbol"])
            holding = holdings.get(key)
            if key in seen_holdings:
                action = "DUPLICATE_SKIP"
                warnings.append("This instrument already appears in the snapshot.")
            elif holding is None:
                action = "ADD"
            else:
                action = "UPDATE" if _holding_changed(holding, row) else "UNCHANGED"
            seen_holdings.add(key)
        rows.append(HoldingImportRow(
            batch_id=batch.id, row_number=source.row_number, action=action,
            raw=source.raw, normalized=row, warnings=warnings,
        ))

    next_row = max((row.row_number for row in rows), default=0) + 1
    for row_number, (exchange, symbol) in enumerate(sorted(holdings.keys() - seen_holdings), start=next_row):
        rows.append(HoldingImportRow(
            batch_id=batch.id, row_number=row_number, action="KEEP_MISSING", raw={},
            normalized={"exchange": exchange, "symbol": symbol}, warnings=["Absent from the uploaded snapshot."],
        ))
    db.add_all(rows)
    db.flush()
    return {
        "batch_id": batch.id, "account_id": account_id, "base_revision": batch.base_revision,
        "source_kind": batch.source_kind, "file_hash": batch.file_hash, "kind": batch.kind,
        "coverage": batch.coverage, "captured_at": batch.captured_at, "status": batch.status,
        "warnings": batch.warnings,
        "rows": [{
            "id": row.id, "row_number": row.row_number, "action": row.action, "raw": row.raw,
            "normalized": row.normalized, "warnings": row.warnings, "resolution": row.resolution,
        } for row in rows],
    }


def confirm_import_batch(db: Session, batch_id: int, resolutions: dict[int, str] | None = None) -> dict:
    """Apply a preview once, with all changes committed by the caller."""
    batch = db.get(HoldingImportBatch, batch_id, populate_existing=True)
    if batch is None:
        raise ImportNotFoundError(f"Import batch {batch_id} was not found")
    if batch.status == "CONFIRMED":
        return batch.confirmation_summary

    rows = list(db.scalars(
        select(HoldingImportRow).where(HoldingImportRow.batch_id == batch.id).order_by(HoldingImportRow.row_number)
    ))
    resolutions = resolutions or {}
    if resolutions.keys() - {row.id for row in rows}:
        raise ValueError("Resolutions reference rows outside this import batch.")
    for row in rows:
        if row.id not in resolutions:
            continue
        resolution = resolutions[row.id]
        if resolution != "SKIP" and (resolution != "APPLY" or row.action not in APPLICABLE_ACTIONS):
            raise ValueError(f"Invalid resolution for import row {row.id}.")

    snapshot = batch.kind == "HOLDING"
    observed = [
        row for row in rows if row.action == "UNCHANGED"
        or (row.action in APPLICABLE_ACTIONS and resolutions.get(row.id) != "SKIP")
    ] if snapshot else []
    coverage = batch.coverage if len(observed) == len(rows) else "PARTIAL"
    try:
        revision = advance_manual_revision(
            db, batch.account_id, batch.base_revision,
            source=batch.source_kind if observed else None,
            as_of=batch.captured_at if observed else None,
            coverage=coverage if observed else None,
        )
    except RevisionConflictError:
        # Concurrent confirmation commits the revision and stored summary in the same transaction.
        db.refresh(batch)
        if batch.status == "CONFIRMED":
            return batch.confirmation_summary
        raise

    applied = 0
    for row in rows:
        values = row.normalized
        row.resolution = resolutions.get(row.id, "APPLY" if row.action in APPLICABLE_ACTIONS else "SKIP")
        if row.resolution == "SKIP":
            continue
        if snapshot:
            updates = _holding_values(values)
            replacements = dict(updates)
            if "sellable" not in updates and "quantity" in updates:
                replacements["sellable"] = case(
                    (AccountHolding.sellable > updates["quantity"], None), else_=AccountHolding.sellable,
                )
            db.scalars(
                insert(AccountHolding)
                .values(account_id=batch.account_id, exchange=values["exchange"], symbol=values["symbol"], **updates)
                .on_conflict_do_update(index_elements=["account_id", "exchange", "symbol"], set_=replacements)
                .returning(AccountHolding),
                execution_options={"populate_existing": True},
            ).one()
            applied += 1
        else:
            result = db.execute(
                insert(ManualTradeRecord)
                .values(account_id=batch.account_id, batch_id=batch.id,
                        **{column: values[column] for column in TRADE_COLUMNS if values.get(column) is not None})
                .on_conflict_do_nothing(index_elements=["account_id", *TRADE_KEY])
            )
            applied += result.rowcount

    batch.status = "CONFIRMED"
    batch.confirmation_summary = {
        "batch_id": batch.id, "account_id": batch.account_id, "status": batch.status,
        "kind": batch.kind, "coverage": batch.coverage, "revision": revision,
        "actions": dict(Counter(row.action for row in rows)), "applied": applied,
        "trade_records_inserted": 0 if snapshot else applied,
    }
    db.flush()
    return batch.confirmation_summary
