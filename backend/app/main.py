"""KEDERGІSІZ AI — main FastAPI backend.

Modern, accessible mobility navigation for Kyzylorda / Kazakhstan.
Honesty rules throughout: unknowns stay unknown; unverified != accessible;
AI results require human review; no invented contacts; demo data labeled.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import __version__
from .ai_client import AIServiceError, AIServiceUnavailable, get_ai_client
from .config import get_settings
from .db import get_db, init_db
from .features import ELEMENTS, FEATURES, PATH_ELEMENTS, STREET_WARNING_FEATURES
from .imagery import api as imagery_api
from .imagery import service as imagery_service
from .limits import BodyLimit
from .maintenance import delete_building, purge_demo_data
from .media import evidence_levels, log_change, nearby_street_photos, photo_out, save_photo, visible_photos
from .media import router as media_router
from .panorama import api as panorama_api
from .panorama import upload as panorama_upload
from .models import (
    ACCESSIBLE,
    INACCESSIBLE,
    PARTIALLY_ACCESSIBLE,
    REPORT_CATEGORIES,
    REPORT_CATEGORY_LABELS_RU,
    REPORT_STATUSES,
    REPORT_STATUS_LABELS_RU,
    UNCERTAIN,
    AIAnalysis,
    AIFinding,
    AccessibilityChange,
    AccessibilityFeature,
    Building,
    Entrance,
    Inspection,
    Obstacle,
    ObstacleConfirmation,
    Organization,
    Photo,
    Report,
    ReportStatusHistory,
    Route,
    SavedPlace,
    User,
)
from .obstacle_catalog import CATALOG, label_of
from .ratelimit import rate_limit
from .routing import active_obstacles, build_accessible_route, haversine_m, loaded_graphs
from .routing.service import NoDetour
from .routing.geo import project_on_segment
from .routing.import_osm import import_region
from .routing.service import data_dir
from .schemas import (
    AIAnalysisOut,
    AIReviewIn,
    BuildingDetail,
    BuildingSummary,
    EntranceIn,
    EntranceOut,
    LoginIn,
    ObstacleIn,
    ObstacleVoteIn,
    RegisterIn,
    ReportIn,
    ReportOut,
    ReportStatusIn,
    RouteOut,
    RouteSegmentOut,
    RoutePoint,
    RouteRequest,
    SavedPlaceIn,
    SavedPlaceOut,
    TokenOut,
    UserOut,
    UserUpdateIn,
)
from .security import (
    create_access_token,
    get_current_user,
    get_optional_user,
    hash_password,
    require_admin,
    verify_password,
)
from .seed import relocate_old_demo_data, seed_demo_data

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kedergisiz")

settings = get_settings()

app = FastAPI(
    title="KEDERGІSІZ AI",
    description="Smart accessibility navigation for Kyzylorda / Kazakhstan. "
                "AI analysis via Inclusive Hub Maps. Unknowns stay unknown; unverified ≠ accessible.",
    version=__version__,
)

app.add_middleware(BodyLimit)  # added first: CORS headers still wrap its refusals
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    settings.check_production_secrets()
    init_db()
    from .db import SessionLocal

    with SessionLocal() as db:
        if settings.seed_demo_data:
            relocate_old_demo_data(db)
            seed_demo_data(db)
        else:
            removed = purge_demo_data(db)
            if removed:
                logger.warning("Removed demo data: %s", removed)
    if settings.osm_auto_import and not (data_dir() / f"{settings.osm_region_name}.json.gz").exists():
        threading.Thread(target=_auto_import, daemon=True).start()
    if settings.imagery_auto_scan:
        app.state.imagery_worker = imagery_service.Worker(SessionLocal)
        app.state.imagery_worker.start()
    logger.info("KEDERGІSІZ started.")


@app.on_event("shutdown")
def shutdown() -> None:
    worker = getattr(app.state, "imagery_worker", None)
    if worker:
        worker.stop()


def _auto_import() -> None:
    try:
        logger.info("OSM import: %s", import_region(settings.osm_region_name, settings.osm_region_bbox))
    except Exception as exc:  # routing falls back honestly; the site keeps working
        logger.error("OSM import failed: %s", exc)


app.include_router(media_router)
app.include_router(imagery_api.router)
app.include_router(panorama_api.router)
app.include_router(panorama_upload.router)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _feature_list(db: Session, entrance_id: str) -> list[AccessibilityFeature]:
    return list(db.execute(select(AccessibilityFeature).where(
        AccessibilityFeature.entrance_id == entrance_id)).scalars())


def _entrance_out(db: Session, e: Entrance) -> EntranceOut:
    return EntranceOut(
        id=e.id, building_id=e.building_id, name=e.name, kind=e.kind,
        latitude=e.latitude, longitude=e.longitude, accessibility_status=e.accessibility_status,
        verified=e.verified, instructions=e.instructions, requires_call=e.requires_call,
        requires_assistance=e.requires_assistance, contact_note=e.contact_note, photo_id=e.photo_id,
        features=[f for f in _feature_list(db, e.id)],
    )


def _building_summary(db: Session, b: Building, evidence: str | None = None) -> BuildingSummary:
    org_name = None
    if b.organization_id:
        org = db.get(Organization, b.organization_id)
        org_name = org.name if org else None
    return BuildingSummary(
        id=b.id, name=b.name, address=b.address, category=b.category,
        latitude=b.latitude, longitude=b.longitude, accessibility_status=b.accessibility_status,
        verified=b.verified, verification_source=b.verification_source, last_checked_at=b.last_checked_at,
        contact_phone=b.contact_phone, organization_name=org_name, is_demo=b.is_demo,
        evidence=evidence or evidence_levels(db, [b])[b.id],
    )


def _report_out(r: Report) -> ReportOut:
    return ReportOut(
        id=r.id, number=r.number, building_id=r.building_id, entrance_id=r.entrance_id,
        category=r.category, category_label=REPORT_CATEGORY_LABELS_RU.get(r.category, r.category),
        description=r.description, photo_id=r.photo_id, latitude=r.latitude, longitude=r.longitude,
        contact=r.contact, status=r.status, status_label=REPORT_STATUS_LABELS_RU.get(r.status, r.status),
        resolution_note=r.resolution_note, is_demo=r.is_demo, created_at=r.created_at, updated_at=r.updated_at,
    )


# --------------------------------------------------------------------------
# system
# --------------------------------------------------------------------------
@app.get("/api/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(select(func.count()).select_from(User)).scalar_one()
    except Exception:
        db_ok = False
    # AI service state is reported but NOT required for site health (§13).
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "KEDERGІSІZ AI",
        "version": __version__,
        "database": settings.database_url.split("://", 1)[0],
        "inclusive_hub_maps_url": settings.inclusive_hub_maps_url,
        "maps_provider": settings.maps_provider,
    }


@app.get("/api/ai/status", tags=["system"])
async def ai_status():
    """Non-fatal check of the AI service (§13)."""
    client = get_ai_client()
    try:
        h = await client.health()
        return {"ai_available": True, "inclusive_hub_maps": h}
    except AIServiceUnavailable as exc:
        return {"ai_available": False, "detail": str(exc),
                "note": "Карта и существующие отчёты продолжают работать."}


@app.get("/api/config", tags=["system"])
def public_config():
    return {
        "app_name": settings.app_name,
        "maps_provider": settings.maps_provider,
        "osm_tile_url": settings.osm_tile_url,
        "osm_attribution": "&copy; OpenStreetMap contributors",
        "center": [settings.map_default_center_lat, settings.map_default_center_lng],
        "zoom": settings.map_default_zoom,
        "default_language": "ru",
        "supported_languages": ["ru", "kk", "en"],  # ru full; kk/en architecture
        "accessibility_statuses": [ACCESSIBLE, PARTIALLY_ACCESSIBLE, INACCESSIBLE, UNCERTAIN],
        "report_categories": REPORT_CATEGORIES,
        "report_category_labels": REPORT_CATEGORY_LABELS_RU,
        "report_statuses": REPORT_STATUSES,
        "report_status_labels": REPORT_STATUS_LABELS_RU,
        "obstacle_types": [{"type": k, "label": v.label, "positive": v.positive,
                            "temporary_days": v.ttl_days} for k, v in CATALOG.items()],
        "inclusive_hub_maps_configured": bool(settings.inclusive_hub_maps_url),
        "features": [{"key": k, "label": v.label} for k, v in FEATURES.items()],
        "demo_data_note": ("Включены тестовые демонстрационные данные (is_demo)."
                           if settings.seed_demo_data else ""),
        "photo_elements": [{"key": k, "label": v, "on_path": k in PATH_ELEMENTS} for k, v in ELEMENTS.items()],
        "max_photo_bytes": settings.max_file_size_bytes,
    }


# --------------------------------------------------------------------------
# auth
# --------------------------------------------------------------------------
@app.post("/api/auth/register", response_model=TokenOut, tags=["auth"],
          dependencies=[Depends(rate_limit("register", 5))])
def register(payload: RegisterIn, db: Session = Depends(get_db)):
    email = payload.email.lower().strip()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Пользователь с таким email уже существует.")
    user = User(
        email=email, full_name=payload.full_name.strip(), phone=payload.phone,
        password_hash=hash_password(payload.password), role="user", is_active=True,
    )
    db.add(user); db.commit(); db.refresh(user)
    token = create_access_token(user.id, user.role)
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=TokenOut, tags=["auth"],
          dependencies=[Depends(rate_limit("login", 10))])
def login(payload: LoginIn, db: Session = Depends(get_db)):
    email = payload.email.lower().strip()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Неверный email или пароль.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Аккаунт деактивирован.")
    token = create_access_token(user.id, user.role)
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@app.get("/api/auth/me", response_model=UserOut, tags=["auth"])
def me(user: User = Depends(get_current_user)):
    return UserOut.model_validate(user)


@app.patch("/api/auth/me", response_model=UserOut, tags=["auth"])
def update_me(payload: UserUpdateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.phone is not None:
        user.phone = payload.phone
    db.commit(); db.refresh(user)
    return UserOut.model_validate(user)


# --------------------------------------------------------------------------
# buildings
# --------------------------------------------------------------------------
@app.get("/api/buildings", response_model=list[BuildingSummary], tags=["buildings"])
def list_buildings(
    q: str | None = Query(default=None, description="Search name/address"),
    status: str | None = Query(default=None, description="accessibility_status filter"),
    verified: bool | None = None,
    category: str | None = None,
    lat: float | None = None, lng: float | None = None,
    radius_m: float | None = Query(default=None, gt=0),
    limit: int = Query(default=200, le=1000), offset: int = 0,
    db: Session = Depends(get_db),
):
    stmt = select(Building)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Building.name.ilike(like), Building.address.ilike(like)))
    if status:
        if status not in (ACCESSIBLE, PARTIALLY_ACCESSIBLE, INACCESSIBLE, UNCERTAIN):
            raise HTTPException(status_code=422, detail="Unknown accessibility_status.")
        stmt = stmt.where(Building.accessibility_status == status)
    if verified is not None:
        stmt = stmt.where(Building.verified.is_(verified))
    if category:
        stmt = stmt.where(Building.category == category)
    stmt = stmt.limit(limit).offset(offset)
    items = list(db.execute(stmt).scalars())
    if lat is not None and lng is not None and radius_m is not None:
        items = [b for b in items if haversine_m(lat, lng, b.latitude, b.longitude) <= radius_m]
    levels = evidence_levels(db, items)
    return [_building_summary(db, b, levels[b.id]) for b in items]


@app.get("/api/buildings/{building_id}", response_model=BuildingDetail, tags=["buildings"])
def building_detail(building_id: str, user: User | None = Depends(get_optional_user),
                    db: Session = Depends(get_db)):
    b = db.get(Building, building_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    summary = _building_summary(db, b).model_dump()
    org = db.get(Organization, b.organization_id) if b.organization_id else None
    entrances = [_entrance_out(db, e) for e in db.execute(
        select(Entrance).where(Entrance.building_id == b.id)).scalars()]
    photos = visible_photos(db, b.id, user)
    latest_ai = db.execute(
        select(AIAnalysis).where(AIAnalysis.building_id == b.id).order_by(AIAnalysis.created_at.desc())
    ).scalars().first()
    # barriers: known obstacles for this building + AI-detected (unverified marked)
    obstacles = list(db.execute(select(Obstacle).where(
        Obstacle.building_id == b.id, Obstacle.resolved_at.is_(None))).scalars())
    barriers = [{
        "type": o.type, "label": label_of(o.type), "severity": o.severity, "description": o.description,
        "blocks_wheelchair": o.blocks_wheelchair, "verified": o.verified,
        "source": o.source, "is_demo": o.is_demo, "kind": "obstacle",
    } for o in obstacles]
    if latest_ai and latest_ai.review_status == "rejected":
        latest_ai = None
    if latest_ai and latest_ai.result:
        for bar in latest_ai.result.get("detected_barriers", []):
            barriers.append({**bar, "verified": latest_ai.review_status == "approved",
                             "source": "AI", "kind": "ai",
                             "review_status": latest_ai.review_status})
    return BuildingDetail(
        **summary,
        description=b.description, contact_note=b.contact_note,
        organization=org, entrances=entrances, photos=photos,
        nearby_street_photos=nearby_street_photos(db, b, user),
        latest_ai=AIAnalysisOut.model_validate(latest_ai).model_dump(mode="json") if latest_ai else None,
        barriers=barriers,
    )


@app.get("/api/buildings/{building_id}/entrances", response_model=list[EntranceOut], tags=["buildings"])
def list_entrances(building_id: str, db: Session = Depends(get_db)):
    b = db.get(Building, building_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    return [_entrance_out(db, e) for e in db.execute(
        select(Entrance).where(Entrance.building_id == b.id)).scalars()]


@app.post("/api/buildings/{building_id}/entrances", response_model=EntranceOut, tags=["buildings"])
def add_entrance(building_id: str, payload: EntranceIn,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Users / org reps can add an alternative entrance (§6).

    Created entries are verified=false until admin/org confirms.
    Nothing about accessibility is invented; caller supplies explicit fields.
    """
    b = db.get(Building, building_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    e = Entrance(
        building_id=b.id, name=payload.name, kind=payload.kind,
        latitude=payload.latitude, longitude=payload.longitude,
        accessibility_status=payload.accessibility_status, verified=False,
        instructions=payload.instructions, requires_call=payload.requires_call,
        requires_assistance=payload.requires_assistance, contact_note=payload.contact_note,
    )
    db.add(e); db.commit(); db.refresh(e)
    return _entrance_out(db, e)


# --------------------------------------------------------------------------
# obstacles
# --------------------------------------------------------------------------
def _obstacle_out(o: Obstacle) -> dict:
    kind = CATALOG.get(o.type)
    return {
        "id": o.id, "building_id": o.building_id, "latitude": o.latitude, "longitude": o.longitude,
        "type": o.type, "label": label_of(o.type), "positive": bool(kind and kind.positive),
        "severity": o.severity, "description": o.description, "blocks_wheelchair": o.blocks_wheelchair,
        "verified": o.verified, "source": o.source, "is_demo": o.is_demo,
        "confirm_count": o.confirm_count or 0, "gone_count": o.gone_count or 0,
        "created_at": o.created_at.isoformat(),
        "expires_at": o.expires_at.isoformat() if o.expires_at else None,
        "last_confirmed_at": o.last_confirmed_at.isoformat() if o.last_confirmed_at else None,
    }


def _new_obstacle(*, kind: str, latitude: float, longitude: float, **extra) -> Obstacle:
    info = CATALOG[kind]
    expires = datetime.now(timezone.utc) + timedelta(days=info.ttl_days) if info.ttl_days else None
    return Obstacle(type=kind, latitude=latitude, longitude=longitude, severity=info.severity,
                    blocks_wheelchair=info.blocks_wheelchair, expires_at=expires, **extra)


@app.get("/api/obstacles", tags=["obstacles"])
def list_obstacles(
    lat: float | None = None, lng: float | None = None, radius_m: float = 500,
    db: Session = Depends(get_db),
):
    items = active_obstacles(db)
    if lat is not None and lng is not None:
        items = [o for o in items if haversine_m(lat, lng, o.latitude, o.longitude) <= radius_m]
    return [_obstacle_out(o) for o in items]


@app.post("/api/obstacles", tags=["obstacles"], status_code=201,
          dependencies=[Depends(rate_limit("obstacle", 10))])
def create_obstacle(payload: ObstacleIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Community mark. Always unverified until an administrator checks it."""
    if payload.building_id and db.get(Building, payload.building_id) is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    o = _new_obstacle(kind=payload.type, latitude=payload.latitude, longitude=payload.longitude,
                      description=payload.description, building_id=payload.building_id,
                      verified=False, source="user", is_demo=False, reported_by=user.id)
    db.add(o); db.commit(); db.refresh(o)
    return _obstacle_out(o)


@app.post("/api/obstacles/{obstacle_id}/confirm", tags=["obstacles"],
          dependencies=[Depends(rate_limit("vote", 30))])
def confirm_obstacle(obstacle_id: str, payload: ObstacleVoteIn,
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """One vote per user ("still there" / "gone"). Votes never make a mark `verified`."""
    o = db.get(Obstacle, obstacle_id)
    if o is None or o.resolved_at is not None:
        raise HTTPException(status_code=404, detail="Метка не найдена.")
    vote = db.execute(select(ObstacleConfirmation).where(
        ObstacleConfirmation.obstacle_id == o.id, ObstacleConfirmation.user_id == user.id)).scalar_one_or_none()
    if vote is None:
        db.add(ObstacleConfirmation(obstacle_id=o.id, user_id=user.id, still_there=payload.still_there))
    else:
        vote.still_there = payload.still_there
    db.flush()
    counts = dict(db.execute(select(ObstacleConfirmation.still_there, func.count())
                             .where(ObstacleConfirmation.obstacle_id == o.id)
                             .group_by(ObstacleConfirmation.still_there)).all())
    o.confirm_count, o.gone_count = counts.get(True, 0), counts.get(False, 0)
    if payload.still_there:
        now = datetime.now(timezone.utc)
        o.last_confirmed_at = now
        info = CATALOG.get(o.type)
        if info and info.ttl_days and o.expires_at is not None:
            o.expires_at = now + timedelta(days=info.ttl_days)
    db.commit(); db.refresh(o)
    return _obstacle_out(o)


# --------------------------------------------------------------------------
# AI analyses (read). Upload and analysis live in media.py
# --------------------------------------------------------------------------
@app.get("/api/ai/analyses/{analysis_id}", response_model=AIAnalysisOut, tags=["ai"])
def get_analysis(analysis_id: str, db: Session = Depends(get_db)):
    a = db.get(AIAnalysis, analysis_id)
    if a is None:
        raise HTTPException(status_code=404, detail="AI-отчёт не найден.")
    return AIAnalysisOut.model_validate(a)


# --------------------------------------------------------------------------
# routing (§4, §5)
# --------------------------------------------------------------------------
@app.post("/api/routes", response_model=RouteOut, tags=["routes"],
          dependencies=[Depends(rate_limit("route", 30))])
async def create_route(payload: RouteRequest, user: User | None = Depends(get_optional_user),
                       db: Session = Depends(get_db)):
    if payload.destination_building_id and db.get(Building, payload.destination_building_id) is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    try:
        route = await build_accessible_route(
            db,
            avoid=[(p.lat, p.lng) for p in payload.avoid],
            origin=(payload.origin.lat, payload.origin.lng), origin_name=payload.origin.name,
            destination=(payload.destination.lat, payload.destination.lng),
            destination_name=payload.destination.name,
            destination_building_id=payload.destination_building_id,
            profile=payload.profile, user_id=user.id if user else None, strict=payload.strict,
        )
    except NoDetour as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _warn_pending_findings(db, route)
    return _route_out(db, route)


def _warn_pending_findings(db: Session, route: Route) -> None:
    """Unreviewed AI findings never change a path, but the traveller is told they exist."""
    if route.profile == "car" or not route.geometry:
        return
    rows = db.execute(
        select(Photo.id, Photo.latitude, Photo.longitude, Photo.element, Photo.external_source, AIFinding.feature)
        .join(AIFinding, AIFinding.photo_id == Photo.id)
        .where(AIFinding.review_status == "pending", AIFinding.detection == "detected",
               AIFinding.feature.in_([k for k, v in FEATURES.items() if not v.positive]),
               Photo.element.in_(PATH_ELEMENTS), Photo.moderation_status != "rejected",
               Photo.latitude.is_not(None))).all()
    points = {(pid, lat, lng) for pid, lat, lng, element, source, feature in rows
              if (element != "street" or feature in STREET_WARNING_FEATURES)
              and (source is None or imagery_service.policy(source).routing_allowed)}
    segments = list(zip(route.geometry, route.geometry[1:]))
    near = [pid for pid, lat, lng in points
            if any(project_on_segment(lat, lng, tuple(a), tuple(b))[0] <= 30 for a, b in segments)]
    if near:
        route.warnings = [*(route.warnings or []),
                          f"Рядом с путём есть фото ({len(near)}), где AI увидел возможные препятствия. "
                          "Они ещё не проверены человеком и в расчёт пути не включены."]
        db.commit(); db.refresh(route)


def _route_out(db: Session, r: Route) -> RouteOut:
    chosen = db.get(Entrance, r.chosen_entrance_id) if r.chosen_entrance_id else None
    details = r.details or {}
    return RouteOut(
        status=r.status or "ok", data_coverage=details.get("data_coverage"), reasons=details.get("reasons") or [],
        steps=details.get("steps") or [], comparison=details.get("comparison"), barriers=details.get("barriers") or [],
        id=r.id,
        origin=RoutePoint(lat=r.origin_lat, lng=r.origin_lng, name=r.origin_name),
        destination=RoutePoint(lat=r.destination_lat, lng=r.destination_lng, name=r.destination_name),
        destination_building_id=r.destination_building_id, destination_name=r.destination_name,
        chosen_entrance=_entrance_out(db, chosen) if chosen else None,
        profile=r.profile, accessible=r.accessible, fully_verified=r.fully_verified,
        accessibility_score=r.accessibility_score, distance_m=r.distance_m, duration_s=r.duration_s,
        summary=r.summary, warnings=r.warnings, geometry=r.geometry, base_provider=r.base_provider,
        segments=[RouteSegmentOut(
            sequence=s.sequence, from_lat=s.from_lat, from_lng=s.from_lng, to_lat=s.to_lat, to_lng=s.to_lng,
            distance_m=s.distance_m, instruction=s.instruction, has_ramp=s.has_ramp, has_steps=s.has_steps,
            kerb_lowered=s.kerb_lowered, surface_ok=s.surface_ok, crossing_type=s.crossing_type,
            accessible=s.accessible, verified=s.verified, notes=s.notes, obstacle_ids=s.obstacle_ids or [],
        ) for s in sorted(r.segments, key=lambda s: s.sequence)], created_at=r.created_at,
    )


@app.get("/api/routing/status", tags=["routes"])
def routing_status():
    return {
        "regions": [{"name": g.name, "osm_timestamp": g.timestamp, "edges": len(g.edges),
                     "bbox": list(g.bbox)} for g in loaded_graphs()],
        "external_fallback": settings.external_routing_enabled,
        "attribution": "Дорожные данные © OpenStreetMap contributors (ODbL)",
    }


@app.get("/api/routes/history", response_model=list[RouteOut], tags=["routes"])
def route_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    routes = db.execute(select(Route).where(Route.user_id == user.id)
                        .order_by(Route.created_at.desc()).limit(100)).scalars()
    return [_route_out(db, r) for r in routes]


@app.get("/api/routes/{route_id}", response_model=RouteOut, tags=["routes"])
def get_route(route_id: str, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    r = db.get(Route, route_id)
    if r is None or (r.user_id and not _owns(user, r.user_id)):
        raise HTTPException(status_code=404, detail="Маршрут не найден.")
    return _route_out(db, r)


# --------------------------------------------------------------------------
# reports (§7) — NOT claiming submission to akimat
# --------------------------------------------------------------------------
def _owns(user: User | None, owner_id: str | None) -> bool:
    return user is not None and (user.role == "admin" or user.id == owner_id)


def _report_number(db: Session) -> str:
    prefix = f"KZ-{datetime.now(timezone.utc):%Y%m%d}-"
    last = db.execute(select(func.max(Report.number)).where(Report.number.like(prefix + "%"))).scalar_one()
    return f"{prefix}{(int(last.rsplit('-', 1)[1]) if last else 0) + 1:05d}"


async def _create_report(db: Session, payload: ReportIn, photo_id: str | None, user: User | None) -> Report:
    if payload.building_id and db.get(Building, payload.building_id) is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    user_id = user.id if user else None
    for attempt in range(5):
        report = Report(
            number=_report_number(db), user_id=user_id,
            building_id=payload.building_id, entrance_id=payload.entrance_id, category=payload.category,
            description=payload.description, photo_id=photo_id, latitude=payload.latitude,
            longitude=payload.longitude, contact=payload.contact, status="new",
        )
        db.add(report)
        try:
            db.flush()
            break
        except IntegrityError:  # concurrent request took the same number
            db.rollback()
            if attempt == 4:
                raise
    db.add(ReportStatusHistory(report_id=report.id, from_status=None, to_status="new",
                               changed_by=user_id, note="Обращение создано."))
    db.commit(); db.refresh(report)
    return report


@app.post("/api/reports", response_model=ReportOut, tags=["reports"],
          dependencies=[Depends(rate_limit("report", 10))])
async def create_report(payload: ReportIn,
                        user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    """Create report (JSON). NOT claiming submission to akimat. Attach photo via /api/reports/{id}/photo."""
    report = await _create_report(db, payload, None, user)
    return _report_out(report)


@app.post("/api/reports/with-photo", response_model=ReportOut, tags=["reports"],
          dependencies=[Depends(rate_limit("report", 10))])
async def create_report_with_photo(
    file: UploadFile = File(...),
    building_id: str | None = Form(default=None), entrance_id: str | None = Form(default=None), category: str = Form(default="other"),
    description: str | None = Form(default=None), latitude: float | None = Form(default=None), longitude: float | None = Form(default=None),
    contact: str | None = Form(default=None),
    user: User | None = Depends(get_optional_user), db: Session = Depends(get_db),
):
    """Multipart variant: report + photo in one request. Form fields + `file`."""
    if category not in REPORT_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unknown category.")
    data = await file.read()
    photo = await save_photo(db, data=data, building_id=building_id, entrance_id=entrance_id,
                             user_id=user.id if user else None, caption="report", source="report",
                             latitude=latitude, longitude=longitude)
    payload = ReportIn(building_id=building_id, entrance_id=entrance_id, category=category,
                       description=description, latitude=latitude, longitude=longitude, contact=contact)
    report = await _create_report(db, payload, photo.id, user)
    return _report_out(report)


@app.get("/api/reports/{number}", response_model=ReportOut, tags=["reports"])
def get_report(number: str, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    r = db.execute(select(Report).where(Report.number == number)).scalar_one_or_none()
    if r is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    out = _report_out(r)
    if not _owns(user, r.user_id):  # numbers are guessable: never expose personal contact
        out.contact = None
    return out


@app.get("/api/me/reports", response_model=list[ReportOut], tags=["reports"])
def my_reports(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.execute(select(Report).where(Report.user_id == user.id)
                       .order_by(Report.created_at.desc())).scalars()
    return [_report_out(r) for r in items]


@app.get("/api/me/photos", tags=["photos"])
def my_photos(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.execute(select(Photo).where(Photo.user_id == user.id)
                       .order_by(Photo.created_at.desc())).scalars()
    return [photo_out(db, p, user) for p in items]


@app.post("/api/reports/{report_id}/photo", response_model=ReportOut, tags=["reports"],
          dependencies=[Depends(rate_limit("report-photo", 10))])
async def add_report_photo(report_id: str, file: UploadFile = File(...),
                           user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    if not _owns(user, r.user_id) and (r.user_id or r.photo_id):
        raise HTTPException(status_code=403, detail="Фото может добавить только автор обращения.")
    data = await file.read()
    photo = await save_photo(db, data=data, building_id=r.building_id, entrance_id=r.entrance_id,
                              user_id=user.id if user else None, caption="report", source="report")
    r.photo_id = photo.id
    db.commit(); db.refresh(r)
    return _report_out(r)


# --------------------------------------------------------------------------
# saved places (§9)
# --------------------------------------------------------------------------
@app.get("/api/me/saved-places", response_model=list[SavedPlaceOut], tags=["saved"])
def list_saved(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.execute(select(SavedPlace).where(SavedPlace.user_id == user.id)
                       .order_by(SavedPlace.created_at.desc())).scalars()
    return [SavedPlaceOut.model_validate(s) for s in items]


@app.post("/api/me/saved-places", response_model=SavedPlaceOut, tags=["saved"])
def add_saved(payload: SavedPlaceIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.building_id:
        if db.get(Building, payload.building_id) is None:
            raise HTTPException(status_code=404, detail="Здание не найдено.")
        existing = db.execute(select(SavedPlace).where(
            SavedPlace.user_id == user.id, SavedPlace.building_id == payload.building_id)).scalar_one_or_none()
        if existing:
            return SavedPlaceOut.model_validate(existing)
    s = SavedPlace(user_id=user.id, building_id=payload.building_id, name=payload.name,
                   latitude=payload.latitude, longitude=payload.longitude, note=payload.note)
    db.add(s); db.commit(); db.refresh(s)
    return SavedPlaceOut.model_validate(s)


@app.delete("/api/me/saved-places/{saved_id}", tags=["saved"])
def delete_saved(saved_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(SavedPlace, saved_id)
    if s is None or s.user_id != user.id:
        raise HTTPException(status_code=404, detail="Не найдено.")
    db.delete(s); db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# ADMIN (§10)
# --------------------------------------------------------------------------
@app.get("/api/admin/buildings", response_model=list[BuildingSummary], tags=["admin"])
def admin_buildings(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [_building_summary(db, b) for b in db.execute(select(Building)).scalars()]


@app.patch("/api/admin/buildings/{building_id}", response_model=BuildingSummary, tags=["admin"])
def admin_update_building(building_id: str, payload: dict,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    b = db.get(Building, building_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    allowed = {"name", "address", "description", "category", "latitude", "longitude",
               "accessibility_status", "verified", "verification_source", "contact_phone", "contact_note"}
    for key, value in payload.items():
        if key not in allowed:
            continue
        if key == "accessibility_status" and value not in (ACCESSIBLE, PARTIALLY_ACCESSIBLE, INACCESSIBLE, UNCERTAIN):
            raise HTTPException(status_code=422, detail="Unknown accessibility_status.")
        old = getattr(b, key)
        if old != value:
            setattr(b, key, value)
            log_change(db, building_id=b.id, entrance_id=None, field=key, old=old, new=value,
                        user_id=admin.id, source="admin")
    if payload.get("verified") is True and not b.last_checked_at:
        b.last_checked_at = datetime.now(timezone.utc)
    db.commit(); db.refresh(b)
    return _building_summary(db, b)


@app.delete("/api/admin/buildings/{building_id}", tags=["admin"])
def admin_delete_building(building_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    b = db.get(Building, building_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    delete_building(db, b); db.commit()
    return {"ok": True, "deleted": building_id}


@app.patch("/api/admin/entrances/{entrance_id}", response_model=EntranceOut, tags=["admin"])
def admin_update_entrance(entrance_id: str, payload: dict,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    e = db.get(Entrance, entrance_id)
    if e is None:
        raise HTTPException(status_code=404, detail="Вход не найден.")
    allowed = {"name", "kind", "latitude", "longitude", "accessibility_status", "verified",
               "instructions", "requires_call", "requires_assistance", "contact_note"}
    for key, value in payload.items():
        if key in allowed:
            old = getattr(e, key); setattr(e, key, value)
            log_change(db, building_id=e.building_id, entrance_id=e.id, field=key, old=old, new=value,
                        user_id=admin.id, source="admin")
    db.commit(); db.refresh(e)
    return _entrance_out(db, e)


# --- AI review queue (§10): AI NOT auto-confirmed ---
@app.get("/api/admin/ai-analyses", response_model=list[AIAnalysisOut], tags=["admin"])
def admin_ai_analyses(status: str | None = None, admin: User = Depends(require_admin),
                      db: Session = Depends(get_db)):
    stmt = select(AIAnalysis).order_by(AIAnalysis.created_at.desc())
    if status:
        stmt = stmt.where(AIAnalysis.review_status == status)
    return [AIAnalysisOut.model_validate(a) for a in db.execute(stmt).scalars()]


@app.post("/api/admin/ai-analyses/{analysis_id}/review", response_model=AIAnalysisOut, tags=["admin"])
def admin_review_ai(analysis_id: str, payload: AIReviewIn,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    a = db.get(AIAnalysis, analysis_id)
    if a is None:
        raise HTTPException(status_code=404, detail="AI-отчёт не найден.")
    a.review_status = payload.decision
    a.reviewed_by = admin.id
    a.reviewed_at = datetime.now(timezone.utc)
    a.review_note = payload.note

    if payload.decision == "approved":
        # Only AFTER human review does AI feed verified accessibility.
        status = a.accessibility_status
        target_building = a.building_id
        conclusive = status != UNCERTAIN
        if target_building and conclusive:
            b = db.get(Building, target_building)
            if b is not None:
                old = b.accessibility_status
                b.accessibility_status = status
                b.verified = True
                b.verification_source = "AI + человеческая проверка администратора"
                b.last_checked_at = datetime.now(timezone.utc)
                log_change(db, building_id=b.id, entrance_id=a.entrance_id, field="accessibility_status",
                            old=old, new=status, user_id=admin.id, source="ai_approved")
        db.add(Inspection(
            building_id=a.building_id, entrance_id=a.entrance_id, inspector_user_id=admin.id,
            inspected_at=datetime.now(timezone.utc), source="admin",
            summary="AI-отчёт подтверждён администратором.", accessibility_status=status,
            verified=conclusive, ai_analysis_id=a.id))
        a.applied_to_building = bool(target_building) and conclusive
    db.commit(); db.refresh(a)
    return AIAnalysisOut.model_validate(a)


# --- reports management ---
@app.get("/api/admin/reports", response_model=list[ReportOut], tags=["admin"])
def admin_reports(status: str | None = None, admin: User = Depends(require_admin),
                  db: Session = Depends(get_db)):
    stmt = select(Report).order_by(Report.created_at.desc())
    if status:
        stmt = stmt.where(Report.status == status)
    return [_report_out(r) for r in db.execute(stmt).scalars()]


@app.post("/api/admin/reports/{report_id}/status", response_model=ReportOut, tags=["admin"])
def admin_report_status(report_id: str, payload: ReportStatusIn,
                        admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    if payload.status == "rejected" and not payload.note:
        raise HTTPException(status_code=422, detail="При отклонении требуется объяснение (note).")
    old = r.status
    r.status = payload.status
    if payload.note:
        r.resolution_note = payload.note
    db.add(ReportStatusHistory(report_id=r.id, from_status=old, to_status=payload.status,
                               changed_by=admin.id, note=payload.note))
    db.commit(); db.refresh(r)
    return _report_out(r)


# --- obstacles ---
@app.get("/api/admin/obstacles", tags=["admin"])
def admin_obstacles(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    items = db.execute(select(Obstacle).where(Obstacle.resolved_at.is_(None))
                       .order_by(Obstacle.verified, Obstacle.created_at.desc())).scalars()
    return [_obstacle_out(o) for o in items]


@app.post("/api/admin/obstacles/{obstacle_id}/verify", tags=["admin"])
def admin_verify_obstacle(obstacle_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    o = db.get(Obstacle, obstacle_id)
    if o is None or o.resolved_at is not None:
        raise HTTPException(status_code=404, detail="Не найдено.")
    if o.is_demo:
        raise HTTPException(status_code=422, detail="Тестовые данные нельзя пометить проверенными.")
    now = datetime.now(timezone.utc)
    o.verified, o.last_confirmed_at = True, now
    info = CATALOG.get(o.type)
    if info and info.ttl_days:
        o.expires_at = now + timedelta(days=info.ttl_days)
    log_change(db, building_id=o.building_id, entrance_id=o.entrance_id, field=f"obstacle:{o.type}",
                old="unverified", new="verified", user_id=admin.id, source="admin")
    db.commit(); db.refresh(o)
    return _obstacle_out(o)


_REPORT_TO_OBSTACLE = {
    "no_ramp": "stairs_without_ramp", "broken_ramp": "broken_ramp", "high_kerb": "high_kerb",
    "inaccessible_crossing": "crossing_without_kerb_lowering", "broken_elevator": "broken_elevator",
    "blocked_entrance": "blocked_entrance", "missing_handrail": "other",
    "inaccessible_sidewalk": "inaccessible_sidewalk", "other": "other",
}


@app.post("/api/admin/reports/{report_id}/obstacle", tags=["admin"], status_code=201)
def admin_obstacle_from_report(report_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The administrator confirms a report as a real obstacle that affects routing."""
    r = db.get(Report, report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    lat, lng = r.latitude, r.longitude
    building = db.get(Building, r.building_id) if r.building_id else None
    if (lat is None or lng is None) and building is not None:
        lat, lng = building.latitude, building.longitude
    if lat is None or lng is None:
        raise HTTPException(status_code=422, detail="В обращении нет координат.")
    source = f"report {r.number}"
    if db.execute(select(Obstacle).where(Obstacle.source == source, Obstacle.resolved_at.is_(None))).first():
        raise HTTPException(status_code=409, detail="Метка по этому обращению уже создана.")
    o = _new_obstacle(kind=_REPORT_TO_OBSTACLE.get(r.category, "other"), latitude=lat, longitude=lng,
                      description=(r.description or "")[:500] or None, building_id=r.building_id,
                      entrance_id=r.entrance_id, verified=not r.is_demo, source=source, is_demo=r.is_demo,
                      reported_by=r.user_id, last_confirmed_at=datetime.now(timezone.utc))
    db.add(o); db.commit(); db.refresh(o)
    return _obstacle_out(o)


@app.delete("/api/admin/obstacles/{obstacle_id}", tags=["admin"])
def admin_delete_obstacle(obstacle_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    o = db.get(Obstacle, obstacle_id)
    if o is None:
        raise HTTPException(status_code=404, detail="Не найдено.")
    for vote in db.execute(select(ObstacleConfirmation).where(ObstacleConfirmation.obstacle_id == o.id)).scalars():
        db.delete(vote)
    db.flush()
    db.delete(o); db.commit()
    return {"ok": True}


@app.post("/api/admin/obstacles/{obstacle_id}/resolve", tags=["admin"])
def admin_resolve_obstacle(obstacle_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    o = db.get(Obstacle, obstacle_id)
    if o is None:
        raise HTTPException(status_code=404, detail="Не найдено.")
    o.resolved_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True}


# --- stats + history ---
@app.get("/api/admin/stats/barriers", tags=["admin"])
def admin_barrier_stats(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    obstacle_counts = Counter()
    for (t,) in db.execute(select(Obstacle.type).where(Obstacle.resolved_at.is_(None))).all():
        obstacle_counts[t] += 1
    # barrier types found by AI (human-pending/approved shown separately)
    ai_barrier_counts = Counter()
    ai_status_counts = Counter()
    for (payload, review, status) in db.execute(
            select(AIAnalysis.result, AIAnalysis.review_status, AIAnalysis.accessibility_status)).all():
        ai_status_counts[status] += 1
        for bar in (payload or {}).get("detected_barriers", []):
            ai_barrier_counts[bar.get("type", "unknown")] += 1
    report_counts = Counter()
    for (cat,) in db.execute(select(Report.category)).all():
        report_counts[cat] += 1
    building_counts = Counter()
    for (s,) in db.execute(select(Building.accessibility_status)).all():
        building_counts[s] += 1
    return {
        "obstacles_by_type": dict(obstacle_counts),
        "ai_barriers_by_type": dict(ai_barrier_counts),
        "ai_status_by_kind": dict(ai_status_counts),
        "reports_by_category": dict(report_counts),
        "buildings_by_accessibility": dict(building_counts),
        "note": "Статистика по доступным данным; AI-данные отдельно от подтверждённых.",
    }


@app.get("/api/admin/accessibility-changes", tags=["admin"])
def admin_changes(admin: User = Depends(require_admin), db: Session = Depends(get_db), limit: int = 200):
    items = db.execute(select(AccessibilityChange).order_by(AccessibilityChange.created_at.desc())
                       .limit(limit)).scalars()
    return [{
        "id": c.id, "building_id": c.building_id, "entrance_id": c.entrance_id, "field": c.field,
        "old_value": c.old_value, "new_value": c.new_value, "changed_by": c.changed_by,
        "source": c.source, "created_at": c.created_at.isoformat(),
    } for c in items]


@app.get("/api/admin/report-categories", tags=["admin"])
def admin_report_categories(admin: User = Depends(require_admin)):
    return {"categories": REPORT_CATEGORIES, "labels": REPORT_CATEGORY_LABELS_RU,
            "statuses": REPORT_STATUSES, "status_labels": REPORT_STATUS_LABELS_RU}

# --------------------------------------------------------------------------
# Static frontend (no-build). Served at / when present.
# --------------------------------------------------------------------------
def _frontend_dir() -> Path | None:
    candidates = []
    if settings.frontend_dir:
        candidates.append(Path(settings.frontend_dir))
    here = Path(__file__).resolve()
    candidates.append(here.parents[2] / "frontend")   # repo/kedergisiz-main/frontend
    candidates.append(here.parents[1] / "frontend")   # backend/frontend
    candidates.append(Path("/app/frontend"))
    for c in candidates:
        if c.is_dir() and (c / "index.html").exists():
            return c
    return None


_FRONTEND = _frontend_dir()
if _FRONTEND is not None:
    _assets = _FRONTEND / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=_assets), name="assets")

    def _page(name: str) -> Response:
        target = _FRONTEND / name
        if not target.exists():
            raise HTTPException(status_code=404)
        return FileResponse(target)

    @app.get("/", include_in_schema=False)
    def index():
        return _page("index.html")

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin.html", include_in_schema=False)
    def admin_page():
        return _page("admin.html")

    @app.get("/cabinet", include_in_schema=False)
    @app.get("/cabinet.html", include_in_schema=False)
    def cabinet_page():
        return _page("cabinet.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)