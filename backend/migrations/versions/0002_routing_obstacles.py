"""routing details, temporary obstacles and community confirmations

Revision ID: 0002_routing_obstacles
Revises: 0001_init
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_routing_obstacles"
down_revision = "0001_init"
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    additions = {
        "obstacles": [
            sa.Column("expires_at", DT, nullable=True),
            sa.Column("last_confirmed_at", DT, nullable=True),
            sa.Column("confirm_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("gone_count", sa.Integer(), nullable=False, server_default="0"),
        ],
        "routes": [
            sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
            sa.Column("details", sa.JSON(), nullable=True),
        ],
    }
    # Idempotent: the app's create_all safety net may already have produced some of this.
    for table, columns in additions.items():
        existing = _columns(table)
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)
    if not sa.inspect(op.get_bind()).has_table("obstacle_confirmations"):
        op.create_table(
            "obstacle_confirmations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("obstacle_id", sa.String(36), sa.ForeignKey("obstacles.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("still_there", sa.Boolean(), nullable=False),
            sa.Column("created_at", DT, nullable=False),
            sa.UniqueConstraint("obstacle_id", "user_id", name="uq_confirm_obstacle_user"),
        )
        op.create_index("ix_obstacle_confirmations_obstacle_id", "obstacle_confirmations", ["obstacle_id"])
        op.create_index("ix_obstacle_confirmations_user_id", "obstacle_confirmations", ["user_id"])


def downgrade() -> None:
    op.drop_table("obstacle_confirmations")
    with op.batch_alter_table("routes") as batch:
        batch.drop_column("details")
        batch.drop_column("status")
    with op.batch_alter_table("obstacles") as batch:
        for name in ("gone_count", "confirm_count", "last_confirmed_at", "expires_at"):
            batch.drop_column(name)
