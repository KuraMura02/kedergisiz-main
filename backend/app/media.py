"""Places, photos, AI findings and their human review.

Flow: user adds a place -> uploads photos -> asks for AI analysis (explicit consent) ->
each finding is stored as `pending` -> an administrator confirms or rejects it ->
only confirmed findings become verified features / obstacles that routing trusts.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .ai_client import AIServiceError, AIServiceUnavailable
from .config import get_settings
from .db import get_db
from .features import DETECTION_LABELS, DETECTIONS, ELEMENTS, FEATURES, PATH_ELEMENTS
from .imagery.service import fetch_for_analysis, policy, street_photos_near
from .imagery.sources import SourceError
from .models import (
    UNCERTAIN,
    AIAnalysis,
    AIFinding,
    AccessibilityChange,
    AccessibilityFeature,
    Building,
    Entrance,
    Inspection,
    Obstacle,
    Photo,
    Report,
    User,
)
from .obstacle_catalog import CATALOG, label_of
from .photos import PhotoValidationError, store_user_photo
from .panorama import projection
from .panorama.view import geometry_of
from .ratelimit import rate_limit
from .routing import loaded_graphs
from .routing.engine import OBSTACLE_SNAP_M
from .schemas import AnalyzeRequest, FindingReviewIn, PhotoModerationIn, PlaceIn
from .security import get_current_user, get_optional_user, require_admin

logger = logging.getLogger("kedergisiz.media")
router = APIRouter()

MAX_PHOTOS_PER_UPLOAD = 5
SIGNED_URL_TTL_S = 3600
USER_PLACE_SOURCE = "добавлено пользователем (не проверено)"
REVIEWED_SOURCE = "фото + проверка администратора"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def log_change(db: Session, *, building_id, entrance_id, field, old, new, user_id, source):
    db.add(AccessibilityChange(
        building_id=building_id, entrance_id=entrance_id, field=field,
        old_value=None if old is None else str(old), new_value=None if new is None else str(new),
        changed_by=user_id, source=source,
    ))


def is_owner_or_admin(user: User | None, owner_id: str | None) -> bool:
    return user is not None and (user.role == "admin" or (owner_id is not None and user.id == owner_id))


# --------------------------------------------------------------------------
# photo files
# --------------------------------------------------------------------------
def photo_path(photo: Photo) -> Path:
    path = Path(photo.storage_path)
    if path.is_file():
        return path
    # The project folder may have moved since upload: file names are random and unique.
    return Path(get_settings().photo_storage_dir) / path.name


def _signature(photo_id: str, expires: int) -> str:
    key = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(key, f"photo:{photo_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def photo_url(photo: Photo, viewer: User | None = None) -> str | None:
    """Public URL for moderated photos; a short-lived signed one for the owner/admin otherwise.
    External photos are shown from their provider; we hold no copy."""
    if photo.external_source:
        hidden = photo.moderation_status == "rejected" and not (viewer and viewer.role == "admin")
        return None if hidden else photo.thumb_url
    base = f"/api/photos/{photo.id}/file"
    if photo.moderation_status == "approved":
        return base
    if is_owner_or_admin(viewer, photo.user_id):
        expires = int(time.time()) + SIGNED_URL_TTL_S
        return f"{base}?exp={expires}&sig={_signature(photo.id, expires)}"
    return None


async def save_photo(db: Session, *, data: bytes, building_id: str | None, entrance_id: str | None,
                     user_id: str | None, caption: str | None, source: str, element: str = "other",
                     latitude: float | None = None, longitude: float | None = None) -> Photo:
    settings = get_settings()
    try:
        storage_path, stripped = store_user_photo(
            data, storage_dir=settings.photo_storage_dir,
            max_file_size_bytes=settings.max_file_size_bytes, max_image_dimension=settings.max_image_dimension,
        )
    except PhotoValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    try:
        photo = Photo(
            id=str(uuid.uuid4()), building_id=building_id, entrance_id=entrance_id, user_id=user_id,
            storage_path=storage_path, caption=caption, source=source, exif_stripped=stripped, is_demo=False,
            element=element, latitude=latitude, longitude=longitude, moderation_status="pending",
            content_sha256=hashlib.sha256(Path(storage_path).read_bytes()).hexdigest(),
        )
        db.add(photo); db.commit()
    except BaseException:
        Path(storage_path).unlink(missing_ok=True)  # no record, no file
        raise
    db.refresh(photo)
    return photo


def external_out(p: Photo) -> dict | None:
    if not p.external_source:
        return None
    rules = policy(p.external_source)
    return {
        "source": p.external_source, "label": rules.label, "page_url": p.source_url, "image_url": p.image_url,
        "author": p.author, "license": p.license, "license_url": p.license_url,
        "captured_at": p.captured_at.isoformat() if p.captured_at else None, "heading": p.heading,
        "is_pano": p.is_pano, "position_accuracy_m": p.position_accuracy_m or None, "street_name": p.street_name,
        "street_distance_m": p.street_distance_m, "ai_allowed": rules.ai_allowed,
        "routing_allowed": rules.routing_allowed, "terms_note": rules.note, "ai_error": p.ai_error,
        "provider_labels": p.external_labels or [],
    }


def delete_photo_records(db: Session, photo: Photo) -> None:
    """Remove a photo, its file and its unconfirmed AI output. Admin-made obstacles stay."""
    for finding in db.execute(select(AIFinding).where(AIFinding.photo_id == photo.id)).scalars():
        db.delete(finding)
    db.flush()
    for analysis in db.execute(select(AIAnalysis).where(AIAnalysis.photo_id == photo.id)).scalars():
        db.delete(analysis)
    db.execute(update(Report).where(Report.photo_id == photo.id).values(photo_id=None))
    db.execute(update(Entrance).where(Entrance.photo_id == photo.id).values(photo_id=None))
    path = photo_path(photo)
    db.delete(photo)
    db.flush()
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.error("Could not delete photo file %s: %s", path.name, exc)


# --------------------------------------------------------------------------
# serialisation
# --------------------------------------------------------------------------
def finding_out(f: AIFinding, photo: Photo | None, viewer: User | None) -> dict:
    kind = FEATURES.get(f.feature)
    return {
        "id": f.id, "analysis_id": f.analysis_id, "photo_id": f.photo_id, "building_id": f.building_id,
        "entrance_id": f.entrance_id, "feature": f.feature, "label": kind.label if kind else f.feature,
        "positive": bool(kind and kind.positive),
        "detection": f.detection, "detection_label": DETECTION_LABELS.get(f.detection, "Неизвестно"),
        "confidence": f.confidence, "description": f.description, "limitations": f.limitations or [],
        "model": f.model, "analyzed_at": f.analyzed_at.isoformat(),
        "review_status": f.review_status, "confirmed_value": f.confirmed_value, "review_note": f.review_note,
        "obstacle_id": f.obstacle_id,
        "view": f.view,
        "photo_url": photo_url(photo, viewer) if photo else None,
        "element": photo.element if photo else None,
        "external": external_out(photo) if photo else None,
        "latitude": photo.latitude if photo else None, "longitude": photo.longitude if photo else None,
    }


def photo_out(db: Session, p: Photo, viewer: User | None) -> dict:
    analysis = db.execute(select(AIAnalysis).where(AIAnalysis.photo_id == p.id)
                          .order_by(AIAnalysis.created_at.desc())).scalars().first()
    findings = []
    if analysis:
        findings = [finding_out(f, p, viewer) for f in db.execute(
            select(AIFinding).where(AIFinding.analysis_id == analysis.id)).scalars()]
        order = {key: i for i, key in enumerate(FEATURES)}
        findings.sort(key=lambda f: order.get(f["feature"], 99))
    url = photo_url(p, viewer)
    return {
        "id": p.id, "building_id": p.building_id, "entrance_id": p.entrance_id, "caption": p.caption,
        "source": p.source, "exif_stripped": p.exif_stripped, "is_demo": p.is_demo, "url": url,
        "element": p.element, "element_label": ELEMENTS.get(p.element, "Другое"),
        "latitude": p.latitude, "longitude": p.longitude, "moderation_status": p.moderation_status,
        "can_manage": is_owner_or_admin(viewer, p.user_id), "created_at": p.created_at.isoformat(),
        "external": external_out(p), "pano": geometry_of(p),
        "analysis": None if analysis is None else {
            "id": analysis.id, "model": analysis.model, "created_at": analysis.created_at.isoformat(),
            "accessibility_status": analysis.accessibility_status, "confidence": analysis.confidence,
            "review_status": analysis.review_status,
            "limitations": (analysis.result or {}).get("limitations", []),
            "findings": findings,
        },
    }


def visible_photos(db: Session, building_id: str, viewer: User | None) -> list[dict]:
    """Rejected photos are hidden from the public. Unmoderated ones list their AI findings,
    but the image itself is shown only to its author and administrators (privacy)."""
    photos = db.execute(select(Photo).where(Photo.building_id == building_id)
                        .order_by(Photo.created_at.desc())).scalars()
    return [photo_out(db, p, viewer) for p in photos
            if p.moderation_status != "rejected" or is_owner_or_admin(viewer, p.user_id)]


def nearby_street_photos(db: Session, building: Building, viewer: User | None) -> list[dict]:
    """Street pictures taken near a place. Proximity does not make them evidence about it."""
    out = []
    for distance, faces, photo in street_photos_near(db, building.latitude, building.longitude):
        item = photo_out(db, photo, viewer)
        item.update(distance_m=distance, camera_faces_place=faces, can_manage=False)
        out.append(item)
    return out


def evidence_levels(db: Session, buildings: list[Building]) -> dict[str, str]:
    """How trustworthy is what we know about each place:
    confirmed (human) > ai_pending > user_pending > none."""
    confirmed: set[str] = {b.id for b in buildings if b.verified}
    ai_pending: set[str] = set()
    user: set[str] = {b.id for b in buildings if b.accessibility_status != UNCERTAIN}
    for building_id, review, detection in db.execute(
            select(AIFinding.building_id, AIFinding.review_status, AIFinding.detection)
            .join(Photo, Photo.id == AIFinding.photo_id).where(Photo.moderation_status != "rejected")):
        if review == "confirmed":
            confirmed.add(building_id)
        elif review == "pending" and detection == "detected":
            ai_pending.add(building_id)
    confirmed.update(db.execute(select(Entrance.building_id).where(Entrance.verified.is_(True))).scalars())
    for building_id, verified in db.execute(
            select(Obstacle.building_id, Obstacle.verified).where(Obstacle.resolved_at.is_(None))):
        (confirmed if verified else user).add(building_id)
    user.update(db.execute(select(Photo.building_id).where(Photo.moderation_status != "rejected")).scalars())
    user.update(db.execute(select(Entrance.building_id).where(Entrance.accessibility_status != UNCERTAIN)).scalars())
    out = {}
    for b in buildings:
        out[b.id] = ("confirmed" if b.id in confirmed else "ai_pending" if b.id in ai_pending
                     else "user_pending" if b.id in user else "none")
    return out


# --------------------------------------------------------------------------
# places
# --------------------------------------------------------------------------
@router.post("/api/places", tags=["buildings"], status_code=201, dependencies=[Depends(rate_limit("place", 10))])
def add_place(payload: PlaceIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A user adds a real place. Nothing about its accessibility is assumed."""
    b = Building(name=payload.name.strip(), address=payload.address, category=payload.category,
                 latitude=payload.latitude, longitude=payload.longitude, accessibility_status=UNCERTAIN,
                 verified=False, verification_source=USER_PLACE_SOURCE, is_demo=False)
    db.add(b); db.flush()
    log_change(db, building_id=b.id, entrance_id=None, field="place", old=None, new="created",
               user_id=user.id, source="user")
    db.commit()
    return {"id": b.id, "name": b.name}


# --------------------------------------------------------------------------
# photos
# --------------------------------------------------------------------------
@router.post("/api/buildings/{building_id}/photos", tags=["photos"], status_code=201,
             dependencies=[Depends(rate_limit("photo", 10))])
async def upload_photos(
    building_id: str,
    files: list[UploadFile] = File(...),
    element: str = Form(default="other"),
    entrance_id: str | None = Form(default=None),
    latitude: float | None = Form(default=None, ge=-90, le=90),
    longitude: float | None = Form(default=None, ge=-180, le=180),
    caption: str | None = Form(default=None, max_length=512),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if db.get(Building, building_id) is None:
        raise HTTPException(status_code=404, detail="Здание не найдено.")
    if element not in ELEMENTS:
        raise HTTPException(status_code=422, detail=f"element должен быть одним из {list(ELEMENTS)}")
    if len(files) > MAX_PHOTOS_PER_UPLOAD:
        raise HTTPException(status_code=422, detail=f"Не более {MAX_PHOTOS_PER_UPLOAD} фото за раз.")
    if (latitude is None) != (longitude is None):
        raise HTTPException(status_code=422, detail="Укажите обе координаты или ни одной.")
    if entrance_id:
        entrance = db.get(Entrance, entrance_id)
        if entrance is None or entrance.building_id != building_id:
            raise HTTPException(status_code=422, detail="Вход не относится к этому объекту.")
    limit = get_settings().max_file_size_bytes
    saved: list[Photo] = []
    try:
        for upload in files:
            data = await upload.read(limit + 1)
            saved.append(await save_photo(
                db, data=data, building_id=building_id, entrance_id=entrance_id, user_id=user.id,
                caption=caption, source="user", element=element, latitude=latitude, longitude=longitude))
    except Exception:
        db.rollback()
        for photo in saved:  # all or nothing
            delete_photo_records(db, photo)
        db.commit()
        raise
    return [photo_out(db, p, user) for p in saved]


@router.get("/api/photos/{photo_id}/file", tags=["photos"])
def photo_file(photo_id: str, exp: int | None = Query(default=None), sig: str | None = Query(default=None),
               user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    p = db.get(Photo, photo_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    signed = bool(exp and sig and exp > time.time() and hmac.compare_digest(sig, _signature(p.id, exp)))
    if p.moderation_status != "approved" and not signed and not is_owner_or_admin(user, p.user_id):
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    path = photo_path(p)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл фотографии отсутствует.")
    cache = "public, max-age=300" if p.moderation_status == "approved" else "private, no-store"
    # Vary: a copy cached for <img> must not answer the panorama viewer's cross-origin request
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": cache, "Vary": "Origin"})


@router.delete("/api/photos/{photo_id}", tags=["photos"])
def delete_photo(photo_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Photo, photo_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    if not is_owner_or_admin(user, p.user_id):
        raise HTTPException(status_code=403, detail="Удалить фото может только автор или администратор.")
    if p.external_source:  # keep the record, otherwise the next scan would bring it back
        p.moderation_status, p.moderation_note = "rejected", "скрыто администратором"
        db.commit()
        return {"ok": True, "hidden": True}
    delete_photo_records(db, p)
    db.commit()
    return {"ok": True}


@router.get("/api/admin/photos", tags=["admin"])
def admin_photos(status: str | None = None, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    stmt = select(Photo).where(Photo.external_source.is_(None)).order_by(Photo.created_at.desc()).limit(200)
    if status:
        stmt = stmt.where(Photo.moderation_status == status)
    out = []
    for p in db.execute(stmt).scalars():
        item = photo_out(db, p, admin)
        building = db.get(Building, p.building_id) if p.building_id else None
        item["building_name"] = building.name if building else None
        out.append(item)
    return out


@router.post("/api/admin/photos/{photo_id}/moderate", tags=["admin"])
def moderate_photo(photo_id: str, payload: PhotoModerationIn,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    p = db.get(Photo, photo_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    log_change(db, building_id=p.building_id, entrance_id=p.entrance_id, field=f"photo:{p.id}",
               old=p.moderation_status, new=payload.decision, user_id=admin.id, source="admin")
    p.moderation_status, p.moderation_note = payload.decision, payload.note
    if payload.decision == "rejected":
        db.execute(update(AIFinding).where(AIFinding.photo_id == p.id, AIFinding.review_status == "pending")
                   .values(review_status="rejected", reviewed_by=admin.id, reviewed_at=_now(),
                           review_note="фото отклонено модератором"))
    db.commit(); db.refresh(p)
    return photo_out(db, p, admin)


# --------------------------------------------------------------------------
# AI analysis (§13) — through Inclusive Hub Maps only
# --------------------------------------------------------------------------
def _parse_findings(result: dict) -> list[dict]:
    out, seen = [], set()
    for item in result.get("findings") or []:
        if not isinstance(item, dict):
            continue
        feature = item.get("feature")
        if feature not in FEATURES or feature in seen:
            continue
        seen.add(feature)
        detection = item.get("detection") if item.get("detection") in DETECTIONS else "unknown"
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence") or 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        out.append({"feature": feature, "detection": detection, "confidence": confidence,
                    "description": str(item.get("description") or "")[:1000],
                    "limitations": [str(x)[:500] for x in (item.get("limitations") or [])][:10]})
    return out


NOT_BLURRED = ("Лица и номера автоматически не размываются: снимок уйдёт внешнему AI-сервису как есть. "
               "Проверьте снимок и подтвердите, что на нём нет узнаваемых лиц, читаемых номеров и документов.")


@router.post("/api/photos/{photo_id}/analyze", tags=["ai"], dependencies=[Depends(rate_limit("ai", 12))])
async def analyze_photo(photo_id: str, payload: AnalyzeRequest,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Send one photo to the AI service and keep every finding as pending."""
    p = db.get(Photo, photo_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    if not is_owner_or_admin(user, p.user_id):
        raise HTTPException(status_code=403, detail="Запустить анализ может только автор фото или администратор.")
    if not payload.consent:
        raise HTTPException(status_code=422, detail="Нужно согласие на передачу фото внешнему AI-сервису.")
    if p.moderation_status == "rejected":
        raise HTTPException(status_code=409, detail="Фото отклонено модератором.")
    if not p.external_source:
        if not payload.unblurred_ack:
            raise HTTPException(status_code=422, detail=NOT_BLURRED)
        if p.user_id != user.id and p.moderation_status != "approved":
            raise HTTPException(status_code=409, detail=(
                "Чужое фото можно передать на AI-анализ только после проверки и одобрения модератором."))
    reviewed = db.execute(select(AIFinding.id).where(
        AIFinding.photo_id == p.id, AIFinding.review_status == "confirmed")).first()
    if reviewed:
        raise HTTPException(status_code=409, detail="По этому фото уже есть подтверждённые выводы.")
    if p.external_source:
        rules = policy(p.external_source)
        if not rules.ai_allowed:
            raise HTTPException(status_code=403, detail=f"Условия источника не разрешают AI-анализ. {rules.note}")
    try:
        if p.external_source:
            data = await asyncio.to_thread(fetch_for_analysis, p)
        else:
            path = photo_path(p)
            if not path.is_file():
                raise HTTPException(status_code=404, detail="Файл фотографии отсутствует.")
            data = path.read_bytes()
        await run_analysis(db, p, data, user_id=user.id)
    except SourceError as exc:
        raise HTTPException(status_code=502, detail={
            "message": f"Не удалось получить снимок у источника: {exc}", "photo_id": p.id}) from exc
    except AIServiceUnavailable as exc:
        raise HTTPException(status_code=503, detail={
            "ai_available": False, "photo_id": p.id,
            "message": "AI-анализ сейчас недоступен. Фото сохранено, результат не создан.",
            "reason": str(exc)[:300]}) from exc
    except AIServiceError as exc:
        raise HTTPException(status_code=502, detail={"message": str(exc)[:400], "photo_id": p.id}) from exc
    db.refresh(p)
    return photo_out(db, p, user)


async def _ask_ai(p: Photo, data: bytes) -> tuple[dict, dict, list[dict]]:
    from . import main  # tests replace main.get_ai_client

    ai = await main.get_ai_client().analyze_image(  # never a second copy of a picture in the AI service
        data=data, filename="photo.jpg", content_type="image/jpeg", element=p.element, store=False)
    result = ai.get("result") or {}
    if not ai.get("ai_parsed", True):
        raise AIServiceError("Модель не вернула разбираемый ответ. Результат не сохранён.")
    findings = _parse_findings(result)
    if not findings:
        raise AIServiceError("AI-сервис не вернул признаки по фото (проверьте версию Inclusive Hub Maps).")
    return ai, result, findings


async def _ask_ai_panorama(p: Photo, data: bytes, geometry: dict) -> tuple[dict, dict, list[dict]]:
    """A sphere is never sent as it is: each flat view is analysed and keeps its direction."""
    try:
        views = await asyncio.to_thread(projection.split, data, geometry)
    except projection.ProjectionUnavailable as exc:
        raise AIServiceUnavailable(str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise AIServiceError("Панораму не удалось разложить на проекции.") from exc
    if not views:
        raise AIServiceError("У панорамы нет достаточно заполненных направлений для анализа.")
    detected: list[dict] = []
    other: dict[str, dict] = {}
    ai: dict = {}
    for view, jpeg in views:
        ai, _, findings = await _ask_ai(p, jpeg)  # any failure keeps nothing: no half results
        for item in findings:
            note = f"найдено на плоской проекции панорамы: поворот {round(view['yaw'])}° от центра снимка"
            if item["detection"] == "detected":
                detected.append({**item, "view": view, "limitations": [note, *item["limitations"]][:10]})
            elif item["detection"] == "not_detected" or item["feature"] not in other:
                other[item["feature"]] = item
    seen = {item["feature"] for item in detected}
    combined = detected + [{**item, "limitations": [*item["limitations"],
                            f"проверены проекции панорамы: {len(views)}"][:10]}
                           for key, item in other.items() if key not in seen]
    result = {"views": len(views), "accessibility_status": UNCERTAIN, "confidence": 0.0,
              "limitations": [f"Панорама разложена на {len(views)} плоских проекций (обзор "
                              f"{round(views[0][0]['fov'])}°); что вне них, не анализировалось."]}
    return ai, result, combined


async def run_analysis(db: Session, p: Photo, data: bytes, user_id: str | None) -> None:
    """Ask the AI service about one picture and store every finding as pending."""
    geometry = geometry_of(p)
    if geometry is None:
        ai, result, findings = await _ask_ai(p, data)
    else:
        ai, result, findings = await _ask_ai_panorama(p, data, geometry)
    # A repeated analysis replaces earlier unconfirmed output.
    for old in db.execute(select(AIFinding).where(AIFinding.photo_id == p.id)).scalars():
        db.delete(old)
    db.flush()
    for old in db.execute(select(AIAnalysis).where(AIAnalysis.photo_id == p.id)).scalars():
        db.delete(old)
    now = _now()
    analysis = AIAnalysis(
        building_id=p.building_id, entrance_id=p.entrance_id, photo_id=p.id, user_id=user_id,
        inclusive_hub_analysis_id=ai.get("id"), model=ai.get("model"),
        accessibility_status=result.get("accessibility_status", UNCERTAIN),
        confidence=float(result.get("confidence", 0.0) or 0.0),
        result=result, raw_response=None, review_status="pending", applied_to_building=False, created_at=now,
    )
    db.add(analysis); db.flush()
    for item in findings:
        db.add(AIFinding(analysis_id=analysis.id, photo_id=p.id, building_id=p.building_id,
                         entrance_id=p.entrance_id, model=ai.get("model"), analyzed_at=now,
                         review_status="pending", **item))
    db.add(Inspection(
        building_id=p.building_id, entrance_id=p.entrance_id, inspector_user_id=user_id, inspected_at=now,
        source="ai", summary="AI-анализ фото (ожидает проверки)",
        accessibility_status=analysis.accessibility_status, verified=False, ai_analysis_id=analysis.id))
    if p.external_source:
        p.ai_status, p.ai_error = "done", None
    db.commit()


# --------------------------------------------------------------------------
# human review of findings
# --------------------------------------------------------------------------
def affects_routing(lat: float, lng: float) -> bool:
    """Is there a mapped way close enough for the router to attach an obstacle to?"""
    return any(g.edges_near(lat, lng, OBSTACLE_SNAP_M) for g in loaded_graphs())


def _target_entrance(db: Session, finding: AIFinding, building: Building) -> Entrance:
    if finding.entrance_id:
        entrance = db.get(Entrance, finding.entrance_id)
        if entrance:
            return entrance
    entrance = db.execute(select(Entrance).where(Entrance.building_id == building.id)
                          .order_by(Entrance.kind != "main", Entrance.created_at)).scalars().first()
    if entrance is None:
        entrance = Entrance(building_id=building.id, name="Вход (по фото)", kind="main",
                            latitude=building.latitude, longitude=building.longitude,
                            accessibility_status=UNCERTAIN, verified=False)
        db.add(entrance); db.flush()
    return entrance


@router.get("/api/admin/findings", tags=["admin"])
def admin_findings(status: str = "pending", admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    stmt = select(AIFinding).where(AIFinding.review_status == status).order_by(AIFinding.analyzed_at.desc())
    out = []
    for f in db.execute(stmt.limit(500)).scalars():
        photo = db.get(Photo, f.photo_id)
        building = db.get(Building, f.building_id) if f.building_id else None
        item = finding_out(f, photo, admin)
        item["building_name"] = building.name if building else None
        out.append(item)
    return out


@router.post("/api/admin/findings/{finding_id}/review", tags=["admin"])
def review_finding(finding_id: str, payload: FindingReviewIn,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    f = db.get(AIFinding, finding_id)
    if f is None:
        raise HTTPException(status_code=404, detail="Вывод AI не найден.")
    if f.review_status != "pending":
        raise HTTPException(status_code=409, detail="Этот вывод уже проверен.")
    photo = db.get(Photo, f.photo_id)
    kind = FEATURES.get(f.feature)
    now = _now()
    routing_effect = None
    if payload.decision == "confirm":
        if payload.value is None:
            raise HTTPException(status_code=422, detail="Укажите, что вы видите на фото: есть или нет.")
        external = photo.external_source if photo else None
        # a street picture shows the camera position, so a person must say explicitly that it blocks the way
        # a panorama looks every way: not even "nothing seen" findings say where on the ground
        panoramic = bool(f.view is not None or (photo and (photo.pano or photo.is_pano)))
        on_path = payload.on_path if payload.on_path is not None else bool(
            photo and not external and not panoramic and photo.element in PATH_ELEMENTS)
        if panoramic and on_path and payload.value == "present" and (
                payload.latitude is None or payload.longitude is None):
            raise HTTPException(status_code=422, detail=(
                "На панораме известно только направление. Укажите координаты самого препятствия."))
        if external and on_path and payload.value == "present" and not policy(external).routing_allowed:
            raise HTTPException(status_code=422, detail=(
                f"{policy(external).label}: условия источника не позволяют использовать снимок для маршрутов. "
                "Подтвердите без метки на пути."))
        building = db.get(Building, f.building_id) if f.building_id else None
        if on_path and payload.value == "present":
            kind_name = payload.obstacle_type or (kind.obstacle_type if kind else None)
            if kind_name not in CATALOG:
                raise HTTPException(status_code=422, detail="Для этого признака выберите тип метки.")
            lat = payload.latitude if payload.latitude is not None else (photo.latitude if photo else None)
            lng = payload.longitude if payload.longitude is not None else (photo.longitude if photo else None)
            if lat is None or lng is None:
                raise HTTPException(status_code=422, detail="Укажите координаты препятствия на пути.")
            info = CATALOG[kind_name]
            obstacle = Obstacle(
                type=kind_name, latitude=lat, longitude=lng, severity=info.severity,
                blocks_wheelchair=info.blocks_wheelchair,
                expires_at=now + timedelta(days=info.ttl_days) if info.ttl_days else None,
                description=(payload.note or f.description or label_of(kind_name))[:500],
                building_id=f.building_id, entrance_id=f.entrance_id, verified=True,
                source=REVIEWED_SOURCE, is_demo=False, reported_by=photo.user_id if photo else None,
                last_confirmed_at=now)
            db.add(obstacle); db.flush()
            f.obstacle_id = obstacle.id
            routing_effect = affects_routing(lat, lng)
        elif not on_path and building is not None and kind and kind.entrance_key:
            entrance = _target_entrance(db, f, building)
            f.entrance_id = entrance.id
            row = db.execute(select(AccessibilityFeature).where(
                AccessibilityFeature.entrance_id == entrance.id,
                AccessibilityFeature.key == kind.entrance_key)).scalars().first()
            value = "true" if payload.value == "present" else "false"
            if row is None:
                row = AccessibilityFeature(entrance_id=entrance.id, building_id=building.id, key=kind.entrance_key)
                db.add(row)
            log_change(db, building_id=building.id, entrance_id=entrance.id, field=f"feature:{kind.entrance_key}",
                       old=row.value, new=value, user_id=admin.id, source="admin")
            row.value, row.verified, row.source = value, True, REVIEWED_SOURCE
        if payload.entrance_status and building is not None:
            entrance = _target_entrance(db, f, building)
            log_change(db, building_id=building.id, entrance_id=entrance.id, field="accessibility_status",
                       old=entrance.accessibility_status, new=payload.entrance_status, user_id=admin.id,
                       source="admin")
            entrance.accessibility_status, entrance.verified = payload.entrance_status, True
        if building is not None:
            building.last_checked_at = now
        f.review_status, f.confirmed_value = "confirmed", payload.value
    else:
        f.review_status = "rejected"
    f.reviewed_by, f.reviewed_at, f.review_note = admin.id, now, payload.note
    log_change(db, building_id=f.building_id, entrance_id=f.entrance_id, field=f"ai_finding:{f.feature}",
               old="pending", new=f"{f.review_status}:{f.confirmed_value or '-'}", user_id=admin.id, source="admin")
    db.commit(); db.refresh(f)
    out = finding_out(f, photo, admin)
    out["affects_routing"] = routing_effect
    return out


# --------------------------------------------------------------------------
# accessibility facts present in OpenStreetMap
# --------------------------------------------------------------------------
_KERB_LABELS = {"lowered": "Бордюр понижен", "flush": "Бордюр вровень", "raised": "Бордюр поднят", "rolled": "Бордюр скруглён"}


@router.get("/api/osm/features", tags=["routes"])
def osm_features():
    """Only what is explicitly tagged in the loaded OpenStreetMap extract; not checked by us."""
    out = []
    for graph in loaded_graphs():
        for node_id, tags in graph.node_tags.items():
            if node_id not in graph.nodes:
                continue
            labels = []
            if tags.get("kerb"):
                labels.append(_KERB_LABELS.get(tags["kerb"], f"Бордюр: {tags['kerb']}"))
            if tags.get("highway") == "crossing":
                labels.append("Пешеходный переход")
            if tags.get("tactile_paving") in ("yes", "no"):
                labels.append("Тактильная плитка: " + ("есть" if tags["tactile_paving"] == "yes" else "нет"))
            if tags.get("wheelchair"):
                labels.append(f"wheelchair={tags['wheelchair']}")
            if labels:
                lat, lng = graph.nodes[node_id]
                out.append({"kind": "node", "id": node_id, "latitude": lat, "longitude": lng, "labels": labels})
        seen: set[int] = set()
        for edge in graph.edges:
            tags = edge.tags
            if edge.way_id in seen:
                continue
            labels = []
            if tags.get("highway") == "steps":
                ramp = tags.get("ramp:wheelchair") or tags.get("ramp")
                labels.append("Лестница")
                labels.append("пандус: " + {"yes": "есть", "no": "нет"}.get(ramp, "нет данных"))
            if tags.get("wheelchair"):
                labels.append(f"wheelchair={tags['wheelchair']}")
            if labels:
                seen.add(edge.way_id)
                (alat, alng), (blat, blng) = graph.nodes[edge.a], graph.nodes[edge.b]
                out.append({"kind": "way", "id": edge.way_id, "latitude": (alat + blat) / 2,
                            "longitude": (alng + blng) / 2, "labels": labels})
    return {"features": out[:2000], "attribution": "© OpenStreetMap contributors (ODbL)",
            "note": "Данные OpenStreetMap не проверялись нами."}
