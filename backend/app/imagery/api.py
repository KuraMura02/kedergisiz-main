"""HTTP API of the photo layer. Map requests read our database only — never the sources."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..features import FEATURES
from ..media import photo_out
from ..models import AIFinding, Photo, User
from ..security import get_optional_user, require_admin
from . import service

router = APIRouter(tags=["imagery"])


@router.get("/api/imagery/photos")
def list_photos(
    source: str | None = None,
    feature: str | None = None,
    analysed: bool | None = None,
    south: float | None = None, west: float | None = None, north: float | None = None, east: float | None = None,
    limit: int = Query(default=2000, ge=1, le=5000),
    db: Session = Depends(get_db),
):
    stmt = select(Photo).where(Photo.external_source.is_not(None), Photo.moderation_status != "rejected")
    if source:
        stmt = stmt.where(Photo.external_source == source)
    if analysed is not None:
        stmt = stmt.where(Photo.ai_status == "done" if analysed else Photo.ai_status.is_(None))
    if None not in (south, west, north, east):
        stmt = stmt.where(Photo.latitude.between(south, north), Photo.longitude.between(west, east))
    if feature:
        if feature not in FEATURES:
            raise HTTPException(status_code=422, detail="Неизвестный признак.")
        # seen by AI and not refuted by a person
        stmt = stmt.where(Photo.id.in_(select(AIFinding.photo_id).where(
            AIFinding.feature == feature,
            ((AIFinding.review_status == "pending") & (AIFinding.detection == "detected"))
            | ((AIFinding.review_status == "confirmed") & (AIFinding.confirmed_value == "present")))))
    rows = list(db.execute(stmt.order_by(Photo.ai_status.is_(None), Photo.captured_at.desc()).limit(limit + 1)).scalars())
    truncated, rows = len(rows) > limit, rows[:limit]
    found: dict[str, list] = {}
    ids = [p.id for p in rows]
    for start in range(0, len(ids), 500):
        for f in db.execute(select(AIFinding).where(AIFinding.photo_id.in_(ids[start:start + 500]))).scalars():
            found.setdefault(f.photo_id, []).append(f)

    def item(p: Photo) -> dict:
        findings = found.get(p.id, [])
        confirmed = [f.feature for f in findings if f.review_status == "confirmed" and f.confirmed_value == "present"]
        pending = [f.feature for f in findings if f.review_status == "pending" and f.detection == "detected"]
        state = ("confirmed" if any(f.review_status == "confirmed" for f in findings)
                 else "ai_pending" if pending else "analysed" if p.ai_status == "done" else "not_analysed")
        return {"id": p.id, "source": p.external_source, "latitude": p.latitude, "longitude": p.longitude,
                "captured_at": service.aware(p.captured_at), "state": state, "confirmed": confirmed,
                "pending": pending, "street": p.street_name}

    return {"photos": [item(p) for p in rows], "truncated": truncated}


@router.get("/api/imagery/photos/{photo_id}")
def photo_detail(photo_id: str, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    p = db.get(Photo, photo_id)
    if p is None or p.external_source is None or (p.moderation_status == "rejected"
                                                 and not (user and user.role == "admin")):
        raise HTTPException(status_code=404, detail="Фото не найдено.")
    service.refresh_external(db, p)
    return photo_out(db, p, user)


@router.get("/api/imagery/coverage")
def coverage(db: Session = Depends(get_db)):
    with service.http_client() as client:
        return service.coverage(db, service.sources_for(client))


@router.get("/api/imagery/status")
def status(db: Session = Depends(get_db)):
    return service.status(db)


@router.post("/api/admin/imagery/scan", status_code=202)
def start_scan(force: bool = False, admin: User = Depends(require_admin)):
    if service.scan_lock.locked():
        raise HTTPException(status_code=409, detail="Сканирование уже идёт.")
    threading.Thread(target=service.scan, args=(SessionLocal,), kwargs={"force": force}, daemon=True).start()
    return {"started": True}


@router.post("/api/admin/imagery/analyze", status_code=202)
def start_analysis(limit: int = Query(default=5, ge=1, le=100), admin: User = Depends(require_admin)):
    if service.ai_lock.locked():
        raise HTTPException(status_code=409, detail="Анализ уже идёт.")
    threading.Thread(target=service.analyze_pending, args=(SessionLocal,), kwargs={"limit": limit}, daemon=True).start()
    return {"started": True}
