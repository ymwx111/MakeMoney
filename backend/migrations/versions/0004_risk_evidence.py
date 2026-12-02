"""Persist Guardian evidence, notification deliveries, and journal scope."""

from alembic import op
import sqlalchemy as sa


revision = "0004_risk_evidence"
down_revision = "0003_imports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "risk_fetch_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("domain", sa.String(16), nullable=False),
        sa.Column("window_start", sa.Date(), nullable=False),
        sa.Column("window_end", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("completeness", sa.String(16), nullable=False),
        sa.Column("as_of", sa.Date()),
        sa.Column("fetched_at", sa.String(40), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("rate_limited_sources", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "status IN ('OK', 'PARTIAL', 'STALE', 'RATE_LIMITED', 'ERROR', 'UNSUPPORTED')",
            name="ck_risk_fetch_records_status",
        ),
        sa.CheckConstraint(
            "completeness IN ('COMPLETE', 'PARTIAL', 'UNKNOWN') AND (status = 'OK' OR completeness != 'COMPLETE')",
            name="ck_risk_fetch_records_completeness",
        ),
        sa.CheckConstraint("window_start <= window_end", name="ck_risk_fetch_records_window"),
    )
    op.create_index(
        "ix_risk_fetch_records_instrument_domain", "risk_fetch_records", ["exchange", "symbol", "domain", "id"],
    )
    op.create_index("ix_risk_fetch_records_fetched_at", "risk_fetch_records", ["fetched_at"])
    op.create_table(
        "risk_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("fetch_id", sa.Integer(), sa.ForeignKey("risk_fetch_records.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("source_url", sa.Text()),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_risk_events_fetch_id", "risk_events", ["fetch_id"])
    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_key", sa.String(160), nullable=False, unique=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="SET NULL")),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("risk_events.id", ondelete="SET NULL")),
        sa.Column("trade_date", sa.String(10), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("todo_code", sa.String(20), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("delivery_state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.String(40)),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.CheckConstraint("channel IN ('feishu', 'wecom')", name="ck_notification_outbox_channel"),
        sa.CheckConstraint(
            "delivery_state IN ('PENDING', 'SENDING', 'RETRY', 'SENT', 'FAILED')",
            name="ck_notification_outbox_delivery_state",
        ),
    )
    op.create_index("ix_notification_outbox_delivery", "notification_outbox", ["delivery_state", "next_attempt_at"])
    op.create_index("ix_notification_outbox_created_at", "notification_outbox", ["created_at"])

    # Scope only explicitly associated journal memories. Legacy memories keep their original schema.
    op.create_table(
        "guardian_journal_scopes",
        sa.Column(
            "memory_id", sa.Integer(), sa.ForeignKey("trade_journal_memories.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("guardian_accounts.id", ondelete="RESTRICT"), nullable=False),
    )
    op.create_index("ix_guardian_journal_scopes_account_id", "guardian_journal_scopes", ["account_id"])


def downgrade() -> None:
    op.drop_table("guardian_journal_scopes")
    op.drop_table("notification_outbox")
    op.drop_table("risk_events")
    op.drop_table("risk_fetch_records")
