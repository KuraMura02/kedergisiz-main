"""Our own panoramas: a ready 360° picture, or one built from photos or a video clip.

Nothing is bound to the map on a guess: the author must place the camera point and confirm it,
and the picture stays invisible to others until an administrator approves it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import os
import tempfile
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..media import is_owner_or_admin, log_change, photo_out
from ..models import Photo, User
from ..photos import PhotoValidationError, check_image, write_or_remove
from ..ratelimit import rate_limit
from ..security import get_current_user, get_optional_user
from . import duplicates, stitch
from .view import FULL_DEG

router = APIRouter(tags=["panorama"])

LICENSES = {
    "cc-by-sa": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    "cc-by": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
    "cc0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
}
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v"}
MAX_PENDING = 20  # unchecked panoramas one user may hold: each is a large file
MAX_PANO_PIXELS = 90_000_000
_stitch_lock = threading.Lock()  # stitching is heavy: one at a time


def _ready_panorama(data: bytes, max_width: int) -> tuple[bytes, dict]:
    """A full equirectangular picture exactly as a 360° camera writes it (2:1)."""
    try:
        check_image(data, MAX_PANO_PIXELS)
        img = Image.open(io.BytesIO(data))
        width, height = img.size
        if width < 2000 or abs(width / height - 2) > 0.02:
            raise HTTPException(status_code=415, detail=(
                "Это не полная 360°-панорама: нужна равнопромежуточная картинка с пропорцией 2:1 "
                "шириной от 2000 пикселей. Обычные фото можно склеить в режиме «из фотографий»."))
        img = img.convert("RGB")
    except PhotoValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=415, detail="Файл не является изображением.") from exc
    if img.width > max_width:
        img = img.resize((max_width, max_width // 2), Image.LANCZOS)
    img.info.clear()
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=87)  # re-encoded: no EXIF, no GPS, no serial numbers
    return buf.getvalue(), {"haov": 360.0, "vaov": 180.0, "voffset": 0.0, "method": "camera360", "frames": 1}


def _built(result: stitch.Stitched, method: str) -> tuple[bytes, dict]:
    return stitch.encode(result), {"haov": result.haov, "vaov": result.vaov, "voffset": result.voffset,
                                   "method": method, "frames": result.used, "frames_given": result.given}


def _from_video(data: bytes, suffix: str) -> tuple[bytes, dict]:
    handle, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(data)
        return _built(stitch.stitch(stitch.video_frames(path)), "stitched_video")
    finally:
        Path(path).unlink(missing_ok=True)


def _process(mode: str, files: list[tuple[str, bytes]], max_width: int) -> tuple[bytes, dict]:
    if mode == "equirect":
        return _ready_panorama(files[0][1], max_width)
    if not _stitch_lock.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Сейчас склеивается другая панорама. Повторите через минуту.")
    try:
        if mode == "video":
            return _from_video(files[0][1], Path(files[0][0]).suffix.lower())
        return _built(stitch.stitch(stitch.decode([data for _, data in files])), "stitched_photos")
    except stitch.StitchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except stitch.StitchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        _stitch_lock.release()


@router.post("/api/panoramas", status_code=201, dependencies=[Depends(rate_limit("pano", 6))])
async def upload_panorama(
    files: list[UploadFile] = File(...),
    mode: str = Form(...),
    latitude: float = Form(..., ge=-90, le=90),
    longitude: float = Form(..., ge=-180, le=180),
    position_confirmed: bool = Form(False),
    rights_confirmed: bool = Form(False),
    privacy_confirmed: bool = Form(False),
    license: str = Form("cc-by-sa"),
    heading: float | None = Form(None, ge=0, lt=360),
    captured_on: date | None = Form(None),
    caption: str | None = Form(None, max_length=300),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    if mode not in ("equirect", "photos", "video"):
        raise HTTPException(status_code=422, detail="mode: equirect, photos или video.")
    if not position_confirmed:
        raise HTTPException(status_code=422, detail="Подтвердите точку съёмки на карте.")
    if not rights_confirmed:
        raise HTTPException(status_code=422, detail="Подтвердите, что это ваша съёмка или у вас есть право её публиковать.")
    if not privacy_confirmed:
        raise HTTPException(status_code=422, detail="Подтвердите, что крупных лиц, номеров и документов в кадре нет.")
    if license not in LICENSES:
        raise HTTPException(status_code=422, detail="Неизвестная лицензия.")
    settings = get_settings()
    if mode in ("equirect", "video") and len(files) != 1:
        raise HTTPException(status_code=422, detail="Нужен ровно один файл.")
    if mode == "photos" and not 3 <= len(files) <= stitch.MAX_FRAMES:
        raise HTTPException(status_code=422, detail=f"Нужно от 3 до {stitch.MAX_FRAMES} фотографий.")
    if user.role != "admin" and db.execute(select(func.count()).select_from(Photo).where(
            Photo.user_id == user.id, Photo.pano.is_not(None), Photo.moderation_status == "pending")).scalar() >= MAX_PENDING:
        raise HTTPException(status_code=429, detail=(
            f"У вас уже {MAX_PENDING} панорам ждут проверки. Дождитесь модерации."))
    per_file = {"equirect": settings.pano_max_file_bytes, "photos": settings.max_file_size_bytes,
                "video": settings.pano_max_set_bytes}[mode]
    loaded, total = [], 0
    for item in files:
        data = await item.read(per_file + 1)
        total += len(data)
        if not data or len(data) > per_file or total > settings.pano_max_set_bytes:
            raise HTTPException(status_code=413, detail="Файл пустой или слишком большой.")
        loaded.append((item.filename or "", data))
    if mode == "video" and (Path(loaded[0][0]).suffix.lower() not in VIDEO_SUFFIXES
                            or not stitch.is_video(loaded[0][1])):
        raise HTTPException(status_code=415, detail="Нужно видео MP4, MOV или WEBM.")

    picture, geometry = await asyncio.to_thread(_process, mode, loaded, settings.pano_max_width)
    digest = hashlib.sha256(picture).hexdigest()
    mark = duplicates.signature(picture)
    # one picture shows one place: neither the same file nor a re-saved or rotated copy is bound again
    known = db.execute(select(Photo.content_sha256, Photo.pano).where(
        Photo.pano.is_not(None), Photo.moderation_status != "rejected")).all()
    if any(sha == digest or duplicates.same_picture(mark, (info or {}).get("signature")) for sha, info in known):
        raise HTTPException(status_code=409, detail=(
            "Эта панорама уже загружена. Одно и то же изображение нельзя привязать к другой точке."))
    if mark:
        geometry["signature"] = base64.b64encode(mark).decode("ascii")
    root = Path(settings.photo_storage_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{uuid.uuid4().hex}.jpg"
    write_or_remove(path, picture)
    name, url = LICENSES[license]
    photo = Photo(
        user_id=user.id, storage_path=str(path), caption=caption, source="user", exif_stripped=True, is_demo=False,
        element="street", latitude=latitude, longitude=longitude, moderation_status="pending",
        content_sha256=digest, is_pano=geometry["haov"] >= FULL_DEG,
        pano=geometry, heading=heading, author="участник KEDERGIZIS", license=name, license_url=url,
        captured_at=datetime(captured_on.year, captured_on.month, captured_on.day, tzinfo=timezone.utc)
        if captured_on else None)
    try:
        db.add(photo); db.commit()
    except BaseException:
        path.unlink(missing_ok=True)  # no record, no file
        raise
    db.refresh(photo)
    return photo_out(db, photo, user)


def _own_panorama(db: Session, photo_id: str) -> Photo:
    photo = db.get(Photo, photo_id)
    if photo is None or not (photo.pano or photo.is_pano):
        raise HTTPException(status_code=404, detail="Панорама не найдена.")
    return photo


@router.get("/api/panoramas/{photo_id}")
def get_panorama(photo_id: str, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    photo = _own_panorama(db, photo_id)
    allowed = is_owner_or_admin(user, photo.user_id)
    if (photo.moderation_status == "rejected" and not (user and user.role == "admin")) or (
            not photo.external_source and photo.moderation_status != "approved" and not allowed):
        raise HTTPException(status_code=404, detail="Панорама не найдена.")
    return photo_out(db, photo, user)


class HeadingIn(BaseModel):
    heading: float = Field(ge=0, lt=360)


@router.patch("/api/panoramas/{photo_id}")
def set_heading(photo_id: str, payload: HeadingIn, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """Which compass direction the centre of our picture looks at."""
    photo = _own_panorama(db, photo_id)
    if photo.external_source:
        raise HTTPException(status_code=409, detail="Данные внешнего источника не меняются.")
    if not is_owner_or_admin(user, photo.user_id):
        raise HTTPException(status_code=403, detail="Изменить может только автор или администратор.")
    log_change(db, building_id=photo.building_id, entrance_id=None, field=f"pano_heading:{photo.id}",
               old=photo.heading, new=round(payload.heading, 1), user_id=user.id, source=user.role)
    photo.heading = round(payload.heading, 1)
    if user.role != "admin" and photo.moderation_status == "approved":
        photo.moderation_status = "pending"  # a changed binding is checked again
    db.commit(); db.refresh(photo)
    return photo_out(db, photo, user)
