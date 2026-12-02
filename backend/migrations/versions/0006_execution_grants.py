"""Persist live execution intents, protective grants, and execution halts."""

from alembic import op
import sqlalchemy as sa

from app.models.entities import BROKER_INTENT_TRIGGER_DDL_V1


revision = "0006_execution_grants"
down_revision = "0005_broker_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "execution_halts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="CASCADE")),
        sa.Column("is_halted", sa.Boolean(), server_default="1", nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("triggered_by", sa.String(64), nullable=False),
        sa.Column("triggered_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("resumed_by", sa.String(64)),
        sa.Column("resumed_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("uq_execution_halts_scope", "execution_halts", [sa.text("coalesce(account_id, -1)")], unique=True)
    op.create_table(
        "armed_conditional_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), server_default="", nullable=False),
        sa.Column("rule_kind", sa.String(24), nullable=False),
        sa.Column("side", sa.String(4), server_default="SELL", nullable=False),
        sa.Column("trigger_price", sa.Text()),
        sa.Column("trailing_pct", sa.Text()),
        sa.Column("high_watermark", sa.Text()),
        sa.Column("quantity_cap", sa.Integer(), nullable=False),
        sa.Column("min_price_floor", sa.Text()),
        sa.Column("grant_hash", sa.String(64), nullable=False),
        sa.Column("armed_by", sa.String(64), nullable=False),
        sa.Column("armed_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(16), server_default="ARMED", nullable=False),
        sa.Column("pause_reason", sa.Text()),
        sa.Column("last_evaluated_at", sa.DateTime()),
        sa.Column("last_price", sa.Text()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("side = 'SELL'", name="ck_armed_conditions_sell"),
        sa.CheckConstraint("rule_kind IN ('HARD_STOP_LOSS', 'TRAILING_TAKE_PROFIT')", name="ck_armed_conditions_kind"),
        sa.CheckConstraint("quantity_cap > 0", name="ck_armed_conditions_quantity"),
        sa.CheckConstraint("status IN ('ARMED', 'PAUSED', 'TRIGGERED', 'EXPIRED', 'REVOKED')", name="ck_armed_conditions_status"),
    )
    op.create_index("ix_armed_conditions_account_status", "armed_conditional_orders", ["account_id", "status"])
    op.create_table(
        "order_intents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), server_default="", nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("order_type", sa.String(12), server_default="LIMIT", nullable=False),
        sa.Column("price", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("condition_id", sa.Integer(), sa.ForeignKey("armed_conditional_orders.id", ondelete="RESTRICT")),
        sa.Column("grant_hash", sa.String(64)),
        sa.Column("confirmation_token_hash", sa.String(64)),
        sa.Column("account_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), server_default="DRAFT", nullable=False),
        sa.Column("client_order_token", sa.String(20), unique=True, nullable=False),
        sa.Column("broker_order_id", sa.String(64)),
        sa.Column("reserved_cash", sa.Text(), server_default="0", nullable=False),
        sa.Column("reserved_qty", sa.Integer(), server_default="0", nullable=False),
        sa.Column("risk_checks_json", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_order_intents_side"),
        sa.CheckConstraint("order_type = 'LIMIT'", name="ck_order_intents_type"),
        sa.CheckConstraint("quantity > 0", name="ck_order_intents_quantity"),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'AUTHORIZED', 'RESERVED', 'DISPATCHING', 'ACKNOWLEDGED', 'PART_FILLED', "
            "'FILLED', 'CANCEL_PENDING', 'CANCELED', 'REJECTED', 'BLOCKED', 'UNKNOWN')",
            name="ck_order_intents_status",
        ),
        sa.CheckConstraint(
            "length(client_order_token) BETWEEN 1 AND 20 AND client_order_token NOT GLOB '*[^A-Za-z0-9]*'",
            name="ck_order_intents_token",
        ),
    )
    op.create_index("ix_order_intents_account_symbol_status", "order_intents", ["account_id", "symbol", "status"])
    for trigger_ddl in BROKER_INTENT_TRIGGER_DDL_V1.values():
        op.execute(trigger_ddl)


def downgrade() -> None:
    for trigger in BROKER_INTENT_TRIGGER_DDL_V1:
        op.execute(f"DROP TRIGGER {trigger}")
    op.drop_table("order_intents")
    op.drop_table("armed_conditional_orders")
    op.drop_table("execution_halts")
