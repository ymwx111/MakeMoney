"""Persist a private AgentTeams Matrix room per research session."""

from alembic import op
import sqlalchemy as sa


revision = "0008_agentteams_rooms"
down_revision = "0007_today_ack"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agentteams_session_rooms",
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("team_sessions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("matrix_room_id", sa.String(160), nullable=False),
        sa.Column("matrix_since", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("agentteams_session_rooms")
