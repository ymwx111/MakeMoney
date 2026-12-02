from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models.entities import AccountHolding, GuardianAccount


AccountMode = Literal["MANUAL_TRACK", "QMT_SIM", "QMT_LIVE", "PAPER"]
DEFAULT_MANUAL_TRACK_NAME = "主券商"
CASH_SCALE = Decimal("0.01")
PRICE_SCALE = Decimal("0.0001")


class RevisionConflictError(ValueError):
    """The account changed since the caller read its snapshot."""


def _scaled_decimal(value: Decimal | None, scale: Decimal) -> str | None:
    if value is None:
        return None
    scaled = value.quantize(scale)
    if scaled != value:
        raise ValueError(f"Amount must match the {scale} scale")
    return format(scaled, "f")


def list_guardian_accounts(db: Session) -> list[GuardianAccount]:
    return list(db.scalars(select(GuardianAccount).order_by(GuardianAccount.id)))


def get_guardian_account(db: Session, account_id: int) -> GuardianAccount | None:
    return db.get(GuardianAccount, account_id)


def create_guardian_account(
    db: Session,
    *,
    name: str,
    mode: AccountMode = "MANUAL_TRACK",
    broker_account_ref: str | None = None,
    cash: Decimal | None = None,
) -> GuardianAccount:
    account = GuardianAccount(
        name=name,
        mode=mode,
        broker_account_ref=broker_account_ref,
        cash=_scaled_decimal(cash, CASH_SCALE),
    )
    db.add(account)
    db.flush()
    return account


def ensure_default_manual_track_account(db: Session) -> GuardianAccount:
    db.execute(
        insert(GuardianAccount)
        .values(mode="MANUAL_TRACK", name=DEFAULT_MANUAL_TRACK_NAME)
        .on_conflict_do_nothing(index_elements=["mode", "name"])
    )
    return db.scalars(select(GuardianAccount).filter_by(
        mode="MANUAL_TRACK",
        name=DEFAULT_MANUAL_TRACK_NAME,
    )).one()


def list_account_holdings(db: Session, account_id: int) -> list[AccountHolding]:
    return list(db.scalars(
        select(AccountHolding)
        .filter_by(account_id=account_id)
        .order_by(AccountHolding.exchange, AccountHolding.symbol)
    ))


def get_account_holding(
    db: Session, account_id: int, exchange: str, symbol: str,
) -> AccountHolding | None:
    return db.scalars(
        select(AccountHolding)
        .filter_by(account_id=account_id, exchange=exchange, symbol=symbol)
        .execution_options(populate_existing=True)
    ).one_or_none()


def upsert_account_holding(
    db: Session,
    account_id: int,
    *,
    expected_revision: int,
    exchange: str,
    symbol: str,
    quantity: int | None,
    avg_cost: Decimal | None = None,
    sellable: int | None = None,
    name: str = "",
    stop_loss_price: Decimal | None = None,
    take_profit_price: Decimal | None = None,
    notes: str = "",
) -> AccountHolding:
    """Replace one holding and advance the account revision in the caller's transaction."""
    values = {
        "name": name,
        "quantity": quantity,
        "sellable": sellable,
        "avg_cost": _scaled_decimal(avg_cost, PRICE_SCALE),
        "stop_loss_price": _scaled_decimal(stop_loss_price, PRICE_SCALE),
        "take_profit_price": _scaled_decimal(take_profit_price, PRICE_SCALE),
        "notes": notes,
    }
    advanced = db.execute(
        update(GuardianAccount)
        .where(GuardianAccount.id == account_id, GuardianAccount.revision == expected_revision)
        .values(
            revision=GuardianAccount.revision + 1,
            as_of=datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            source="MANUAL_EDIT",
        )
    )
    if advanced.rowcount != 1:
        raise RevisionConflictError(f"Account {account_id} no longer has revision {expected_revision}")

    return db.scalars(
        insert(AccountHolding)
        .values(account_id=account_id, exchange=exchange, symbol=symbol, **values)
        .on_conflict_do_update(index_elements=["account_id", "exchange", "symbol"], set_=values)
        .returning(AccountHolding),
        execution_options={"populate_existing": True},
    ).one()
