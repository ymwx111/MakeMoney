"""Add independent Guardian accounts and preserve legacy real holdings."""

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = "0002_guardian_accounts"
down_revision = "0001_legacy"
branch_labels = None
depends_on = None


def _legacy_exchange(symbol: str) -> str:
    if len(symbol) != 6 or not symbol.isascii() or not symbol.isdigit():
        return "UNKNOWN"
    if symbol.startswith(("6", "9")) and not symbol.startswith("92"):
        return "SH"
    if symbol.startswith(("0", "2", "3")):
        return "SZ"
    if symbol.startswith(("4", "8", "92")):
        return "BJ"
    return "UNKNOWN"


def _legacy_as_of(value: str) -> str:
    stamp = datetime.fromisoformat(value)
    # Legacy SQLAlchemy defaults use SQLite CURRENT_TIMESTAMP (UTC).
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def upgrade() -> None:
    accounts = op.create_table(
        "guardian_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("broker_account_ref", sa.String(128)),
        sa.Column("source", sa.String(32), nullable=False, server_default="MANUAL_EDIT"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("as_of", sa.String(40)),
        sa.Column("coverage", sa.String(16), nullable=False, server_default="PARTIAL"),
        sa.Column("cash", sa.Text()),
        sa.CheckConstraint(
            "mode IN ('MANUAL_TRACK', 'QMT_SIM', 'QMT_LIVE', 'PAPER')",
            name="ck_guardian_accounts_mode",
        ),
        sa.CheckConstraint("coverage IN ('FULL', 'PARTIAL')", name="ck_guardian_accounts_coverage"),
        sa.UniqueConstraint("mode", "name", name="uq_guardian_accounts_mode_name"),
        sa.UniqueConstraint("mode", "broker_account_ref", name="uq_guardian_accounts_broker_ref"),
    )
    holdings = op.create_table(
        "account_holdings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), nullable=False, server_default=""),
        sa.Column("quantity", sa.Integer()),
        sa.Column("sellable", sa.Integer()),
        sa.Column("avg_cost", sa.Text()),
        sa.Column("stop_loss_price", sa.Text()),
        sa.Column("take_profit_price", sa.Text()),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("legacy_real_holding_id", sa.Integer()),
        sa.UniqueConstraint("account_id", "exchange", "symbol", name="uq_account_holdings_instrument"),
        sa.UniqueConstraint("legacy_real_holding_id", name="uq_account_holdings_legacy_id"),
    )
    op.create_index("ix_account_holdings_exchange_symbol", "account_holdings", ["exchange", "symbol"])

    bind = op.get_bind()
    rows_by_broker = {}
    for row in bind.execute(sa.text("""
        SELECT id, broker_name, symbol, name, quantity, avg_cost,
               stop_loss_price, take_profit_price, notes, updated_at
        FROM real_holdings
        ORDER BY id
    """)).mappings():
        rows_by_broker.setdefault(row["broker_name"], []).append(row)

    for broker_name, rows in rows_by_broker.items():
        account_id = bind.execute(accounts.insert().values(
            name=broker_name,
            mode="MANUAL_TRACK",
            source="LEGACY_REAL_HOLDINGS",
            as_of=max(_legacy_as_of(row["updated_at"]) for row in rows),
        )).inserted_primary_key[0]
        # Python's float string representation round-trips the original SQLite REAL.
        bind.execute(holdings.insert(), [{
            "account_id": account_id,
            "exchange": _legacy_exchange(row["symbol"]),
            "symbol": row["symbol"],
            "name": row["name"],
            "quantity": row["quantity"],
            "avg_cost": str(row["avg_cost"]),
            "stop_loss_price": str(row["stop_loss_price"]) if row["stop_loss_price"] is not None else None,
            "take_profit_price": str(row["take_profit_price"]) if row["take_profit_price"] is not None else None,
            "notes": row["notes"],
            "legacy_real_holding_id": row["id"],
        } for row in rows])


def downgrade() -> None:
    op.drop_table("account_holdings")
    op.drop_table("guardian_accounts")
