"""SQLAlchemy models — PostgreSQL design (§12) + audit tables.

Required entities: Users, Buildings, Entrances, AccessibilityFeatures, Inspections,
Photos, AIAnalysis, Routes, RouteSegments, Obstacles, Reports, Organizations, SavedPlaces.
Extra: ReportStatusHistory, AccessibilityChange (track changes; human review).

Portable types only (String/JSON/DateTime) so schema runs on PostgreSQL and SQLite.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


# Accessibility statuses (never invent; uncertain by default)
ACCESSIBLE = "accessible"
PARTIALLY_ACCESSIBLE = "partially_accessible"
INACCESSIBLE = "inaccessible"
UNCERTAIN = "uncertain"
ACCESSIBILITY_STATUSES = (ACCESSIBLE, PARTIALLY_ACCESSIBLE, INACCESSIBLE, UNCERTAIN)

TRI_UNKNOWN = "unknown"


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")  # user | admin
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    saved_places: Mapped[list["SavedPlace"]] = relationship(back_populates="user")


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    # NOT invented; null unless a verifiable official contact is known.
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    buildings: Mapped[list["Building"]] = relationship(back_populates="organization")


class Building(Base):
    __tablename__ = "buildings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    address: Mapped[str | None] = mapped_column(String(512), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)

    accessibility_status: Mapped[str] = mapped_column(String(32), default=UNCERTAIN, index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)  # human-verified?
    verification_source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Optional org contact copy (only if verifiably known)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    contact_note: Mapped[str | None] = mapped_column(String(512), nullable=True)

    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)  # explicitly marked test data
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    organization: Mapped[Organization | None] = relationship(back_populates="buildings")
    entrances: Mapped[list["Entrance"]] = relationship(back_populates="building", cascade="all, delete-orphan")
    photos: Mapped[list["Photo"]] = relationship(back_populates="building")


class Entrance(Base):
    __tablename__ = "entrances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str] = mapped_column(ForeignKey("buildings.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32), default="main")  # main | alternative | service
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    accessibility_status: Mapped[str] = mapped_column(String(32), default=UNCERTAIN)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    requires_call: Mapped[bool] = mapped_column(Boolean, default=False)  # call security
    requires_assistance: Mapped[bool] = mapped_column(Boolean, default=False)  # staff assistance
    contact_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    photo_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    building: Mapped[Building] = relationship(back_populates="entrances")
    features: Mapped[list["AccessibilityFeature"]] = relationship(back_populates="entrance", cascade="all, delete-orphan")


class AccessibilityFeature(Base):
    __tablename__ = "accessibility_features"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True, index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    key: Mapped[str] = mapped_column(String(64))  # ramp, stairs, handrails, kerb_lowered, ...
    value: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)  # true|false|unknown
    note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    entrance: Mapped[Entrance | None] = relationship(back_populates="features")


class Inspection(Base):
    __tablename__ = "inspections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    inspector_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    source: Mapped[str] = mapped_column(String(32), default="user")  # user|admin|organization|ai|demo
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    accessibility_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_analysis_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    storage_path: Mapped[str] = mapped_column(String(1024))
    caption: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="user")
    exif_stripped: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    element: Mapped[str] = mapped_column(String(32), default="other", server_default="other")  # what is shown
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)  # where, if the user marked it
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    moderation_status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    moderation_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    building: Mapped[Building | None] = relationship(back_populates="photos")

    # --- photos collected automatically from open sources (no file of ours; see app.imagery) ---
    external_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)  # page of the original
    thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # provider's preview
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    license: Mapped[str | None] = mapped_column(String(64), nullable=True)
    license_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heading: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_pano: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    position_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    street_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    street_distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    urls_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # done|failed
    ai_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_labels: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)  # provider's own CV
    # a user's panorama: real angular coverage and how it was made (see app.panorama.view)
    pano: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    __table_args__ = (Index("uq_photos_external", "external_source", "external_id", unique=True),)


class AIAnalysis(Base):
    __tablename__ = "ai_analysis"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    photo_id: Mapped[str | None] = mapped_column(ForeignKey("photos.id"), nullable=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    inclusive_hub_analysis_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # id in AI service
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    accessibility_status: Mapped[str] = mapped_column(String(32), default=UNCERTAIN)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    result: Mapped[dict] = mapped_column(JSON, default=dict)  # validated AI JSON
    raw_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    # HUMAN REVIEW — AI is NOT auto-confirmed fact (§10)
    review_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    applied_to_building: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    model_config = {"protected_namespaces": ()}


class AIFinding(Base):
    """One visible feature reported by the model for one photo, plus the human decision."""

    __tablename__ = "ai_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    analysis_id: Mapped[str] = mapped_column(ForeignKey("ai_analysis.id", ondelete="CASCADE"), index=True)
    photo_id: Mapped[str] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    feature: Mapped[str] = mapped_column(String(48))
    detection: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)  # detected|not_detected|unknown
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    limitations: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    review_status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|confirmed|rejected
    confirmed_value: Mapped[str | None] = mapped_column(String(16), nullable=True)  # present|absent
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    obstacle_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # for panoramas: the perspective view the model looked at {yaw, pitch, fov}, picture coordinates
    view: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    model_config = {"protected_namespaces": ()}


class ImageryTile(Base):
    """An area one photo source was asked about, so we neither repeat requests nor guess coverage."""

    __tablename__ = "imagery_tiles"

    id: Mapped[str] = mapped_column(String(96), primary_key=True)  # "<source>:<row>x<col>"
    source: Mapped[str] = mapped_column(String(32), index=True)
    south: Mapped[float] = mapped_column(Float)
    west: Mapped[float] = mapped_column(Float)
    north: Mapped[float] = mapped_column(Float)
    east: Mapped[float] = mapped_column(Float)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok|error
    found: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(String(512), nullable=True)


class Route(Base):
    __tablename__ = "routes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    origin_lat: Mapped[float] = mapped_column(Float)
    origin_lng: Mapped[float] = mapped_column(Float)
    origin_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    destination_building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True)
    destination_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    destination_lat: Mapped[float] = mapped_column(Float)
    destination_lng: Mapped[float] = mapped_column(Float)
    chosen_entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    profile: Mapped[str] = mapped_column(String(32), default="wheelchair")
    accessible: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)  # true|false|unknown
    fully_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    accessibility_score: Mapped[float | None] = mapped_column(Float, nullable=True)  # estimate, labeled
    distance_m: Mapped[float] = mapped_column(Float, default=0.0)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    geometry: Mapped[list] = mapped_column(JSON, default=list)  # [[lat,lng],...]
    base_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok|has_barriers|external|unavailable
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=dict)  # coverage, steps, reasons
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    segments: Mapped[list["RouteSegment"]] = relationship(back_populates="route", cascade="all, delete-orphan")


class RouteSegment(Base):
    __tablename__ = "route_segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    route_id: Mapped[str] = mapped_column(ForeignKey("routes.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    from_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    from_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    to_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    to_lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    distance_m: Mapped[float] = mapped_column(Float, default=0.0)
    instruction: Mapped[str | None] = mapped_column(String(512), nullable=True)
    has_ramp: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)
    has_steps: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)
    kerb_lowered: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)
    surface_ok: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)
    crossing_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    accessible: Mapped[str] = mapped_column(String(16), default=TRI_UNKNOWN)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    obstacle_ids: Mapped[list] = mapped_column(JSON, default=list)

    route: Mapped[Route] = relationship(back_populates="segments")


class Obstacle(Base):
    __tablename__ = "obstacles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    type: Mapped[str] = mapped_column(String(64))  # steps, broken_ramp, high_kerb, blocked_crossing, ...
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocks_wheelchair: Mapped[bool] = mapped_column(Boolean, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(255), default="user")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    reported_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # temporary ones
    last_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirm_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    gone_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ObstacleConfirmation(Base):
    """One community vote per user: is the obstacle still there?"""

    __tablename__ = "obstacle_confirmations"
    __table_args__ = (UniqueConstraint("obstacle_id", "user_id", name="uq_confirm_obstacle_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    obstacle_id: Mapped[str] = mapped_column(ForeignKey("obstacles.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    still_there: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


REPORT_CATEGORIES = (
    "no_ramp", "broken_ramp", "high_kerb", "inaccessible_crossing", "broken_elevator",
    "blocked_entrance", "missing_handrail", "inaccessible_sidewalk", "other",
)
# Russian labels for the API consumers (frontend i18n mirrors these).
REPORT_CATEGORY_LABELS_RU = {
    "no_ramp": "Нет пандуса",
    "broken_ramp": "Сломан пандус",
    "high_kerb": "Высокий бордюр",
    "inaccessible_crossing": "Недоступный пешеходный переход",
    "broken_elevator": "Сломанный лифт",
    "blocked_entrance": "Заблокирован вход",
    "missing_handrail": "Отсутствует поручень",
    "inaccessible_sidewalk": "Недоступный тротуар",
    "other": "Другое",
}

REPORT_STATUSES = (
    "new", "in_review", "forwarded_to_organization", "in_progress", "resolved", "rejected",
)
REPORT_STATUS_LABELS_RU = {
    "new": "Новое",
    "in_review": "На проверке",
    "forwarded_to_organization": "Передано организации",
    "in_progress": "Решается",
    "resolved": "Решено",
    "rejected": "Отклонено с объяснением",
}


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(32), unique=True, index=True)  # e.g. KZ-20261204-00001
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo_id: Mapped[str | None] = mapped_column(ForeignKey("photos.id"), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    contact: Mapped[str | None] = mapped_column(String(255), nullable=True)  # optional user contact
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    history: Mapped[list["ReportStatusHistory"]] = relationship(back_populates="report", cascade="all, delete-orphan")


class ReportStatusHistory(Base):
    __tablename__ = "report_status_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("reports.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    changed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    report: Mapped[Report] = relationship(back_populates="history")


class SavedPlace(Base):
    __tablename__ = "saved_places"
    __table_args__ = (UniqueConstraint("user_id", "building_id", name="uq_saved_user_building"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="saved_places")


class AccessibilityChange(Base):
    """Track accessibility changes (§10)."""

    __tablename__ = "accessibility_changes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), nullable=True, index=True)
    entrance_id: Mapped[str | None] = mapped_column(ForeignKey("entrances.id"), nullable=True)
    field: Mapped[str] = mapped_column(String(64))
    old_value: Mapped[str | None] = mapped_column(String(512), nullable=True)
    new_value: Mapped[str | None] = mapped_column(String(512), nullable=True)
    changed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="admin")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
