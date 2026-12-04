"""initial schema: KEDERGІSІZ (§12) — PostgreSQL + SQLite compatible.

Revision ID: 0001_init
Revises:
Create Date: 2026-12-04

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_init"
down_revision = None
branch_labels = None
depends_on = None

DT = sa.DateTime(timezone=True)


def upgrade() -> None:
    # A database the app itself created (create_all, before Alembic was run) already has this schema;
    # later revisions are idempotent and add whatever it lacks.
    if sa.inspect(op.get_bind()).has_table("users"):
        return
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False),
        sa.Column("phone", sa.String(32), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(16), nullable=False, server_default="user"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", DT, nullable=False),
        sa.Column("updated_at", DT, nullable=False),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"])

    op.create_table(
        "organizations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("contact_phone", sa.String(32), nullable=True),
        sa.Column("contact_email", sa.String(255), nullable=True),
        sa.Column("website", sa.String(512), nullable=True),
        sa.Column("address", sa.String(512), nullable=True),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
    )

    op.create_table(
        "buildings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("address", sa.String(512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("category", sa.String(64), nullable=True),
        sa.Column("accessibility_status", sa.String(32), nullable=False, server_default="uncertain"),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verification_source", sa.String(255), nullable=True),
        sa.Column("last_checked_at", DT, nullable=True),
        sa.Column("contact_phone", sa.String(32), nullable=True),
        sa.Column("contact_note", sa.String(512), nullable=True),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
        sa.Column("updated_at", DT, nullable=False),
    )
    op.create_index("ix_buildings_name", "buildings", ["name"])
    op.create_index("ix_buildings_accessibility_status", "buildings", ["accessibility_status"])

    op.create_table(
        "entrances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="main"),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("accessibility_status", sa.String(32), nullable=False, server_default="uncertain"),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("requires_call", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requires_assistance", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contact_note", sa.String(512), nullable=True),
        sa.Column("photo_id", sa.String(36), nullable=True),
        sa.Column("created_at", DT, nullable=False),
        sa.Column("updated_at", DT, nullable=False),
    )
    op.create_index("ix_entrances_building_id", "entrances", ["building_id"])

    op.create_table(
        "accessibility_features",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("value", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("note", sa.String(512), nullable=True),
        sa.Column("source", sa.String(255), nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_accessibility_features_entrance_id", "accessibility_features", ["entrance_id"])
    op.create_index("ix_accessibility_features_building_id", "accessibility_features", ["building_id"])

    op.create_table(
        "inspections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("inspector_user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("inspected_at", DT, nullable=False),
        sa.Column("source", sa.String(32), nullable=False, server_default="user"),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("accessibility_status", sa.String(32), nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("ai_analysis_id", sa.String(36), nullable=True),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_inspections_building_id", "inspections", ["building_id"])

    op.create_table(
        "photos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("storage_path", sa.String(1024), nullable=False),
        sa.Column("caption", sa.String(512), nullable=True),
        sa.Column("source", sa.String(32), nullable=False, server_default="user"),
        sa.Column("exif_stripped", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_photos_building_id", "photos", ["building_id"])
    op.create_index("ix_photos_user_id", "photos", ["user_id"])

    op.create_table(
        "ai_analysis",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("photo_id", sa.String(36), sa.ForeignKey("photos.id"), nullable=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("inclusive_hub_analysis_id", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("accessibility_status", sa.String(32), nullable=False, server_default="uncertain"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("raw_response", sa.Text(), nullable=True),
        sa.Column("review_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", DT, nullable=True),
        sa.Column("review_note", sa.String(512), nullable=True),
        sa.Column("applied_to_building", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_ai_analysis_building_id", "ai_analysis", ["building_id"])

    op.create_table(
        "routes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("origin_lat", sa.Float(), nullable=False),
        sa.Column("origin_lng", sa.Float(), nullable=False),
        sa.Column("origin_name", sa.String(255), nullable=True),
        sa.Column("destination_building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("destination_name", sa.String(255), nullable=True),
        sa.Column("destination_lat", sa.Float(), nullable=False),
        sa.Column("destination_lng", sa.Float(), nullable=False),
        sa.Column("chosen_entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("profile", sa.String(32), nullable=False, server_default="wheelchair"),
        sa.Column("accessible", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("fully_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("accessibility_score", sa.Float(), nullable=True),
        sa.Column("distance_m", sa.Float(), nullable=False, server_default="0"),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("geometry", sa.JSON(), nullable=False),
        sa.Column("base_provider", sa.String(32), nullable=True),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_routes_user_id", "routes", ["user_id"])

    op.create_table(
        "route_segments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("route_id", sa.String(36), sa.ForeignKey("routes.id"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("from_lat", sa.Float(), nullable=True),
        sa.Column("from_lng", sa.Float(), nullable=True),
        sa.Column("to_lat", sa.Float(), nullable=True),
        sa.Column("to_lng", sa.Float(), nullable=True),
        sa.Column("distance_m", sa.Float(), nullable=False, server_default="0"),
        sa.Column("instruction", sa.String(512), nullable=True),
        sa.Column("has_ramp", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("has_steps", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("kerb_lowered", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("surface_ok", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("crossing_type", sa.String(32), nullable=True),
        sa.Column("accessible", sa.String(16), nullable=False, server_default="unknown"),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("obstacle_ids", sa.JSON(), nullable=False),
    )
    op.create_index("ix_route_segments_route_id", "route_segments", ["route_id"])

    op.create_table(
        "obstacles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False, server_default="medium"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("blocks_wheelchair", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source", sa.String(255), nullable=False, server_default="user"),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reported_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", DT, nullable=False),
        sa.Column("resolved_at", DT, nullable=True),
    )
    op.create_index("ix_obstacles_building_id", "obstacles", ["building_id"])

    op.create_table(
        "reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("number", sa.String(32), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("photo_id", sa.String(36), sa.ForeignKey("photos.id"), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("contact", sa.String(255), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="new"),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", DT, nullable=False),
        sa.Column("updated_at", DT, nullable=False),
        sa.UniqueConstraint("number", name="uq_reports_number"),
    )
    op.create_index("ix_reports_number", "reports", ["number"])
    op.create_index("ix_reports_user_id", "reports", ["user_id"])
    op.create_index("ix_reports_building_id", "reports", ["building_id"])
    op.create_index("ix_reports_status", "reports", ["status"])

    op.create_table(
        "report_status_history",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("report_id", sa.String(36), sa.ForeignKey("reports.id"), nullable=False),
        sa.Column("from_status", sa.String(32), nullable=True),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("changed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_report_status_history_report_id", "report_status_history", ["report_id"])

    op.create_table(
        "saved_places",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("note", sa.String(512), nullable=True),
        sa.Column("created_at", DT, nullable=False),
        sa.UniqueConstraint("user_id", "building_id", name="uq_saved_user_building"),
    )
    op.create_index("ix_saved_places_user_id", "saved_places", ["user_id"])

    op.create_table(
        "accessibility_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("building_id", sa.String(36), sa.ForeignKey("buildings.id"), nullable=True),
        sa.Column("entrance_id", sa.String(36), sa.ForeignKey("entrances.id"), nullable=True),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("old_value", sa.String(512), nullable=True),
        sa.Column("new_value", sa.String(512), nullable=True),
        sa.Column("changed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("source", sa.String(32), nullable=False, server_default="admin"),
        sa.Column("created_at", DT, nullable=False),
    )
    op.create_index("ix_accessibility_changes_building_id", "accessibility_changes", ["building_id"])


def downgrade() -> None:
    op.drop_table("accessibility_changes")
    op.drop_table("saved_places")
    op.drop_table("report_status_history")
    op.drop_table("reports")
    op.drop_table("obstacles")
    op.drop_table("route_segments")
    op.drop_table("routes")
    op.drop_table("ai_analysis")
    op.drop_table("photos")
    op.drop_table("inspections")
    op.drop_table("accessibility_features")
    op.drop_table("entrances")
    op.drop_table("buildings")
    op.drop_table("organizations")
    op.drop_table("users")
