"""Add Guardian import previews, reconciliation rows, and manual trades."""

from alembic import op
import sqlalchemy as sa


revision = "0003_imports"
down_revision = "0002_guardian_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "holding_import_batches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("source_kind", sa.String(32), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("coverage", sa.String(16), nullable=False),
        sa.Column("captured_at", sa.String(40), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PREVIEWED"),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("confirmation_summary", sa.JSON()),
        sa.CheckConstraint("kind IN ('HOLDING', 'TRADE')", name="ck_holding_import_batches_kind"),
        sa.CheckConstraint("coverage IN ('FULL', 'PARTIAL')", name="ck_holding_import_batches_coverage"),
        sa.CheckConstraint("status IN ('PREVIEWED', 'CONFIRMED')", name="ck_holding_import_batches_status"),
    )
    op.create_index("ix_holding_import_batches_account_id", "holding_import_batches", ["account_id"])

    op.create_table(
        "holding_import_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "batch_id", sa.Integer(), sa.ForeignKey("holding_import_batches.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("normalized", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("resolution", sa.String(16)),
        sa.UniqueConstraint("batch_id", "row_number", name="uq_holding_import_rows_number"),
    )

    op.create_table(
        "manual_trade_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "batch_id", sa.Integer(), sa.ForeignKey("holding_import_batches.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("trade_time", sa.String(24)),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), nullable=False, server_default=""),
        sa.Column("broker_trade_id", sa.String(128), nullable=False),
        sa.Column("side", sa.String(16), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("price", sa.Text(), nullable=False),
        sa.Column("amount", sa.Text()),
        sa.Column("commission", sa.Text()),
        sa.Column("stamp_duty", sa.Text()),
        sa.Column("transfer_fee", sa.Text()),
        sa.Column("fees", sa.Text()),
        sa.UniqueConstraint(
            "account_id", "trade_date", "exchange", "broker_trade_id", name="uq_manual_trade_records_broker_fill",
        ),
    )


def downgrade() -> None:
    op.drop_table("manual_trade_records")
    op.drop_table("holding_import_rows")
    op.drop_table("holding_import_batches")
