"""Pydantic request/response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from .models import REPORT_CATEGORIES, REPORT_STATUSES

# ---------- auth ----------


class RegisterIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    phone: str | None = Field(default=None, max_length=32)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: str
    email: EmailStr
    full_name: str
    phone: str | None = None
    role: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class UserUpdateIn(BaseModel):
    full_name: str | None = None
    phone: str | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- organizations ----------


class OrganizationOut(BaseModel):
    id: str
    name: str
    contact_phone: str | None = None
    contact_email: str | None = None
    website: str | None = None
    address: str | None = None
    is_verified: bool

    model_config = {"from_attributes": True}


# ---------- buildings ----------


class FeatureOut(BaseModel):
    id: str
    key: str
    value: str
    note: str | None = None
    source: str | None = None
    verified: bool

    model_config = {"from_attributes": True}


class EntranceOut(BaseModel):
    id: str
    building_id: str
    name: str
    kind: str
    latitude: float | None = None
    longitude: float | None = None
    accessibility_status: str
    verified: bool
    instructions: str | None = None
    requires_call: bool
    requires_assistance: bool
    contact_note: str | None = None
    photo_id: str | None = None
    features: list[FeatureOut] = []

    model_config = {"from_attributes": True}


class EntranceIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    kind: str = "alternative"
    latitude: float | None = None
    longitude: float | None = None
    accessibility_status: str = "uncertain"
    instructions: str | None = None
    requires_call: bool = False
    requires_assistance: bool = False
    contact_note: str | None = None

    @field_validator("accessibility_status")
    @classmethod
    def _status(cls, v: str) -> str:
        allowed = {"accessible", "partially_accessible", "inaccessible", "uncertain"}
        if v not in allowed:
            raise ValueError(f"accessibility_status must be one of {sorted(allowed)}")
        return v

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        return v if v in {"main", "alternative", "service"} else "alternative"


class PhotoOut(BaseModel):
    id: str
    building_id: str | None = None
    entrance_id: str | None = None
    caption: str | None = None
    source: str
    exif_stripped: bool
    is_demo: bool
    url: str
    created_at: datetime

    model_config = {"from_attributes": True}


class BuildingSummary(BaseModel):
    id: str
    name: str
    address: str | None = None
    category: str | None = None
    latitude: float
    longitude: float
    accessibility_status: str
    verified: bool
    verification_source: str | None = None
    last_checked_at: datetime | None = None
    contact_phone: str | None = None
    organization_name: str | None = None
    is_demo: bool

    model_config = {"from_attributes": True}


class BuildingDetail(BuildingSummary):
    description: str | None = None
    contact_note: str | None = None
    organization: OrganizationOut | None = None
    entrances: list[EntranceOut] = []
    photos: list[PhotoOut] = []
    latest_ai: dict | None = None
    barriers: list[dict] = []


# ---------- AI ----------


class AIAnalysisOut(BaseModel):
    id: str
    building_id: str | None = None
    entrance_id: str | None = None
    photo_id: str | None = None
    inclusive_hub_analysis_id: str | None = None
    model: str | None = None
    accessibility_status: str
    confidence: float
    result: dict
    review_status: str  # pending|approved|rejected — AI not auto-confirmed
    review_note: str | None = None
    applied_to_building: bool
    created_at: datetime

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class AIReviewIn(BaseModel):
    decision: str  # approved | rejected
    note: str | None = None

    @field_validator("decision")
    @classmethod
    def _decision(cls, v: str) -> str:
        if v not in {"approved", "rejected"}:
            raise ValueError("decision must be 'approved' or 'rejected'")
        return v


# ---------- routes ----------


class RoutePoint(BaseModel):
    lat: float
    lng: float
    name: str | None = None


class RouteRequest(BaseModel):
    origin: RoutePoint
    destination: RoutePoint
    destination_building_id: str | None = None
    profile: str = "wheelchair"  # wheelchair | reduced_mobility
    language: str = "ru"

    @field_validator("profile")
    @classmethod
    def _profile(cls, v: str) -> str:
        return v if v in {"wheelchair", "reduced_mobility"} else "wheelchair"


class RouteSegmentOut(BaseModel):
    sequence: int
    from_lat: float | None = None
    from_lng: float | None = None
    to_lat: float | None = None
    to_lng: float | None = None
    distance_m: float
    instruction: str | None = None
    has_ramp: str
    has_steps: str
    kerb_lowered: str
    surface_ok: str
    crossing_type: str | None = None
    accessible: str
    verified: bool
    notes: str | None = None
    obstacle_ids: list = []


class RouteOut(BaseModel):
    id: str
    origin: RoutePoint
    destination: RoutePoint
    destination_building_id: str | None = None
    destination_name: str | None = None
    chosen_entrance: EntranceOut | None = None
    profile: str
    accessible: str
    fully_verified: bool
    accessibility_score: float | None = None  # ESTIMATE from available data
    distance_m: float
    duration_s: float | None = None
    summary: str | None = None
    warnings: list[str]
    geometry: list[list[float]]
    base_provider: str | None = None
    segments: list[RouteSegmentOut] = []
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------- reports ----------


class ReportIn(BaseModel):
    building_id: str | None = None
    entrance_id: str | None = None
    category: str
    description: str | None = Field(default=None, max_length=4000)
    latitude: float | None = None
    longitude: float | None = None
    contact: str | None = Field(default=None, max_length=255)

    @field_validator("category")
    @classmethod
    def _category(cls, v: str) -> str:
        if v not in REPORT_CATEGORIES:
            raise ValueError(f"category must be one of {list(REPORT_CATEGORIES)}")
        return v


class ReportOut(BaseModel):
    id: str
    number: str
    building_id: str | None = None
    entrance_id: str | None = None
    category: str
    category_label: str
    description: str | None = None
    photo_id: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    contact: str | None = None
    status: str
    status_label: str
    resolution_note: str | None = None
    is_demo: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ReportStatusIn(BaseModel):
    status: str
    note: str | None = None

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        if v not in REPORT_STATUSES:
            raise ValueError(f"status must be one of {list(REPORT_STATUSES)}")
        return v


# ---------- saved ----------


class SavedPlaceIn(BaseModel):
    building_id: str | None = None
    name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    note: str | None = None


class SavedPlaceOut(BaseModel):
    id: str
    building_id: str | None = None
    name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    note: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
