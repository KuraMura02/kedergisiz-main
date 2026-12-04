"""photos collected from open sources and the areas already asked

Revision ID: 0004_external_imagery
Revises: 0003_photos_ai_findings
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_external_imagery"
down_revision = "0003_photos_ai_findings"
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)


def _columns() -> list[sa.Column]:
    return [
        sa.Column("external_source", sa.String(32)), sa.Column("external_id", sa.String(128)),
        sa.Column("source_url", sa.String(1024)), sa.Column("thumb_url", sa.Text()),
        sa.Column("image_url", sa.Text()), sa.Column("author", sa.String(255)),
        sa.Column("license", sa.String(64)), sa.Column("license_url", sa.String(512)),
        sa.Column("captured_at", DT), sa.Column("heading", sa.Float()), sa.Column("is_pano", sa.Boolean()),
        sa.Column("position_accuracy_m", sa.Float()), sa.Column("street_name", sa.String(255)),
        sa.Column("street_distance_m", sa.Float()), sa.Column("urls_refreshed_at", DT),
        sa.Column("ai_status", sa.String(16)), sa.Column("ai_error", sa.String(512)),
        sa.Column("external_labels", sa.JSON(none_as_null=True)),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns("photos")}
    for column in _columns():  # idempotent next to the app's create_all safety net
        if column.name not in existing:
            op.add_column("photos", column)
    indexes = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("photos")}
    if "uq_photos_external" not in indexes:
        op.create_index("uq_photos_external", "photos", ["external_source", "external_id"], unique=True)
    if not inspector.has_table("imagery_tiles"):
        op.create_table(
            "imagery_tiles",
            sa.Column("id", sa.String(96), primary_key=True),
            sa.Column("source", sa.String(32), nullable=False, index=True),
            sa.Column("south", sa.Float(), nullable=False), sa.Column("west", sa.Float(), nullable=False),
            sa.Column("north", sa.Float(), nullable=False), sa.Column("east", sa.Float(), nullable=False),
            sa.Column("checked_at", DT, nullable=False), sa.Column("status", sa.String(16), nullable=False),
            sa.Column("found", sa.Integer(), nullable=False), sa.Column("imported", sa.Integer(), nullable=False),
            sa.Column("truncated", sa.Boolean(), nullable=False), sa.Column("error", sa.String(512)),
        )


def downgrade() -> None:
    op.drop_table("imagery_tiles")
    op.drop_index("uq_photos_external", table_name="photos")
    with op.batch_alter_table("photos") as batch:
        for column in reversed(_columns()):
            batch.drop_column(column.name)
