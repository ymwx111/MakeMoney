"""Persist broker orders, fills, and bridge evidence."""

from alembic import op
import sqlalchemy as sa


revision = "0005_broker_events"
down_revision = "0004_risk_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "broker_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("broker_trading_day", sa.String(10), nullable=False),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("broker_order_id", sa.String(64)),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("price", sa.Text(), nullable=False),
        sa.Column("filled_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("remaining_quantity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("short_remark_token", sa.String(20)),
        sa.Column("source", sa.String(16), nullable=False),
        sa.UniqueConstraint(
            "account_id", "broker_trading_day", "exchange", "broker_order_id", name="uq_broker_orders_identity",
        ),
        sa.UniqueConstraint("account_id", "short_remark_token", name="uq_broker_orders_remark_token"),
    )
    op.create_table(
        "broker_trades",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("broker_trading_day", sa.String(10), nullable=False),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("broker_trade_id", sa.String(64), nullable=False),
        sa.Column("broker_order_id", sa.String(64), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("price", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.UniqueConstraint(
            "account_id", "broker_trading_day", "exchange", "broker_trade_id", name="uq_broker_trades_identity",
        ),
    )
    op.create_index(
        "ix_broker_trades_order", "broker_trades", ["account_id", "broker_trading_day", "exchange", "broker_order_id"],
    )
    op.create_table(
        "broker_event_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_epoch", sa.String(64), nullable=False),
        sa.Column("seq", sa.Integer()),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("ts", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("broker_trading_day", sa.String(10)),
        sa.UniqueConstraint("session_epoch", "seq", name="uq_broker_event_logs_sequence"),
    )
    op.create_index(
        "ix_broker_event_logs_account_day_name", "broker_event_logs", ["account_id", "broker_trading_day", "name"],
    )


def downgrade() -> None:
    op.drop_table("broker_event_logs")
    op.drop_table("broker_trades")
    op.drop_table("broker_orders")
