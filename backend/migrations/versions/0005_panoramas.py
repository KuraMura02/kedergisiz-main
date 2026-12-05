"""users' panoramas and the direction of AI views

Revision ID: 0005_panoramas
Revises: 0004_external_imagery
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_panoramas"
down_revision = "0004_external_imagery"
branch_labels = None
depends_on = None

NEW = (("photos", "pano"), ("ai_findings", "view"))


def _has(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for table, column in NEW:
        if not _has(table, column):  # the app may already have added it (create_all on a dev DB)
            op.add_column(table, sa.Column(column, sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    for table, column in NEW:
        if _has(table, column):
            with op.batch_alter_table(table) as batch:
                batch.drop_column(column)
