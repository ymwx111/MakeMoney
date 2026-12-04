"""Persist per-item Today actions and trailing reminder watermarks."""

from alembic import op
import sqlalchemy as sa


revision = "0007_today_ack"
down_revision = "0006_execution_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "today_item_states",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE")),
        sa.Column("item_key", sa.String(128), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("snooze_until", sa.String(64)),
        sa.Column("updated_at", sa.String(64), nullable=False),
    )
    op.create_index(
        "uq_today_item_states_scope", "today_item_states", [sa.text("coalesce(account_id, -1)"), "item_key"], unique=True,
    )
    op.add_column("monitor_rules", sa.Column("high_watermark", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("monitor_rules", "high_watermark")
    op.drop_index("uq_today_item_states_scope", table_name="today_item_states")
    op.drop_table("today_item_states")
