"""photo element/location/moderation and per-feature AI findings

Revision ID: 0003_photos_ai_findings
Revises: 0002_routing_obstacles
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_photos_ai_findings"
down_revision = "0002_routing_obstacles"
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)
PHOTO_COLUMNS = ("element", "latitude", "longitude", "moderation_status", "moderation_note", "content_sha256")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns("photos")}
    columns = [
        sa.Column("element", sa.String(32), nullable=False, server_default="other"),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("moderation_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("moderation_note", sa.String(512), nullable=True),
        sa.Column("content_sha256", sa.String(64), nullable=True),
    ]
    for column in columns:  # idempotent next to the app's create_all safety net
        if column.name not in existing:
            op.add_column("photos", column)
    if not inspector.has_table("ai_findings"):
        op.create_table(
            "ai_findings",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("analysis_id", sa.String(36), sa.ForeignKey("ai_analysis.id", ondelete="CASCADE"), nullable=False),
            sa.Column("photo_id", sa.String(36), sa.ForeignKey("photos.id", ondelete="CASCADE"), nullable=False),
            sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
            sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
            sa.Column("feature", sa.String(48), nullable=False),
            sa.Column("detection", sa.String(16), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("limitations", sa.JSON(), nullable=False),
            sa.Column("model", sa.String(128), nullable=True),
            sa.Column("analyzed_at", DT, nullable=False),
            sa.Column("review_status", sa.String(16), nullable=False),
            sa.Column("confirmed_value", sa.String(16), nullable=True),
            sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("reviewed_at", DT, nullable=True),
            sa.Column("review_note", sa.String(512), nullable=True),
            sa.Column("obstacle_id", sa.String(36), nullable=True),
        )
        for name in ("analysis_id", "photo_id", "building_id", "review_status"):
            op.create_index(f"ix_ai_findings_{name}", "ai_findings", [name])


def downgrade() -> None:
    op.drop_table("ai_findings")
    with op.batch_alter_table("photos") as batch:
        for name in reversed(PHOTO_COLUMNS):
            batch.drop_column(name)
