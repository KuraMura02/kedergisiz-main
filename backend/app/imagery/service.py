"""Collects external photos, keeps them without duplicates, runs AI where permitted.

Honesty rules:
* a photo taken near a building is a *street* photo, never proof about that building;
* AI output stays `pending` until a person reviews it;
* an area is "no photos" only after the source was actually asked.
"""

from __future__ import annotations

import asyncio
import io
import logging
import threading
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
from PIL import Image
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..ai_client import AIServiceError, AIServiceUnavailable
from ..config import get_settings
from ..models import AIAnalysis, ImageryTile, Photo
from ..routing import loaded_graphs
from ..routing.geo import bearing_deg, haversine_m
from .sources import (ExternalImage, Mapillary, Source, SourceBusy, SourceError, Tile, build_sources,
                      download_image, policy_for)

logger = logging.getLogger("kedergisiz.imagery")

STREET_MATCH_M = 30.0
DUPLICATE_M = 8.0  # frames closer than this, same direction and day, add nothing
AI_SPACING_M = 30.0
URL_TTL = timedelta(hours=6)
DOWNLOAD_PAUSE_S = 3.0  # between pictures, to stay a polite client
ERROR_RETRY = timedelta(hours=1)
_BIN = 0.0002  # ~20 m

scan_lock = threading.Lock()
ai_lock = threading.Lock()
progress: dict = {"running": False, "source": None, "done": 0, "total": 0, "finished_at": None, "message": None}


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def city_bbox() -> tuple[float, float, float, float]:
    s, w, n, e = (float(x) for x in get_settings().osm_region_bbox.split(","))
    return s, w, n, e


def http_client() -> httpx.Client:
    return httpx.Client(timeout=45, headers={"User-Agent": get_settings().imagery_user_agent})


def sources_for(client: httpx.Client) -> list[Source]:
    s = get_settings()
    names = [x.strip() for x in s.imagery_sources.split(",") if x.strip()]
    return build_sources(names, client, s.mapillary_access_token)


def policy(source: str):
    return policy_for(source, mapillary_ai=get_settings().mapillary_ai_enabled)


# --------------------------------------------------------------------------
# collecting
# --------------------------------------------------------------------------
def match_street(lat: float, lng: float) -> tuple[str | None, float | None]:
    """Nearest mapped way. This places a photo on a street, nothing more."""
    best = None
    for graph in loaded_graphs():
        near = graph.edges_near(lat, lng, STREET_MATCH_M)
        if near and (best is None or near[0][0] < best[0]):
            distance, index = near[0][0], near[0][1]
            named = next((graph.edges[i].tags.get("name") for d, i, _, _ in near
                          if d <= distance + 10 and graph.edges[i].tags.get("name")), None)
            best = (distance, named or "улица без названия в OSM")
    return (best[1], round(best[0], 1)) if best else (None, None)


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


class _Index:
    """Spatial index of known external photos, for duplicate detection."""

    def __init__(self, db: Session) -> None:
        self.ids: set[tuple[str, str]] = set()
        self.cells: dict[tuple[int, int], list[tuple]] = {}
        rows = db.execute(select(Photo.external_source, Photo.external_id, Photo.latitude, Photo.longitude,
                                 Photo.heading, Photo.captured_at).where(Photo.external_source.is_not(None)))
        for source, ext, lat, lng, heading, taken in rows:
            self.add(source, ext, lat, lng, heading, aware(taken))

    def add(self, source, ext, lat, lng, heading, taken) -> None:
        self.ids.add((source, ext))
        self.cells.setdefault((int(lat // _BIN), int(lng // _BIN)), []).append((source, lat, lng, heading, taken))

    def duplicate(self, image: ExternalImage) -> bool:
        if (image.source, image.external_id) in self.ids:
            return True
        cy, cx = int(image.latitude // _BIN), int(image.longitude // _BIN)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for source, lat, lng, heading, taken in self.cells.get((cy + dy, cx + dx), ()):
                    if image.captured_at is None or taken is None:
                        continue
                    distance = haversine_m(image.latitude, image.longitude, lat, lng)
                    seconds = abs((image.captured_at - taken).total_seconds())
                    if source != image.source:  # the same shot published on two services
                        if distance <= 3 and seconds <= 2:
                            return True
                    elif (image.source != "commons" and distance <= DUPLICATE_M and seconds < 86400
                          and image.heading is not None and heading is not None
                          and _angle(image.heading, heading) < 30):
                        return True
        return False


def _web(url: str | None) -> bool:
    return bool(url) and url.startswith("https://") and not any(c in url for c in "\"'<> \\")


def store_images(db: Session, images: list[ExternalImage], index: _Index) -> int:
    south, west, north, east = city_bbox()
    added = 0
    for image in images:
        if image.heading is not None and (image.source, image.external_id) in index.ids:
            # Known picture: fill in a camera direction we did not read before.
            db.execute(update(Photo).where(Photo.external_source == image.source, Photo.external_id == image.external_id,
                                           Photo.heading.is_(None)).values(heading=image.heading))
        if not all(_web(u) for u in (image.source_url, image.thumb_url, image.image_url)):
            continue  # a source (any federated server) must not put script or local addresses into the page
        if image.license_url and image.license_url.startswith("http://"):
            image = replace(image, license_url="https://" + image.license_url[len("http://"):])
        if not _web(image.license_url):
            image = replace(image, license_url=image.source_url)
        if not (south <= image.latitude <= north and west <= image.longitude <= east) or index.duplicate(image):
            continue
        street, distance = match_street(image.latitude, image.longitude)
        db.add(Photo(
            building_id=None, entrance_id=None, user_id=None, storage_path="", is_demo=False,
            caption=image.title, source=policy(image.source).label, exif_stripped=False,
            element="other" if image.source == "commons" else "street",
            latitude=image.latitude, longitude=image.longitude, moderation_status="source",
            external_source=image.source, external_id=image.external_id, source_url=image.source_url,
            thumb_url=image.thumb_url, image_url=image.image_url, author=image.author[:255],
            license=image.license[:64], license_url=image.license_url, captured_at=image.captured_at,
            heading=image.heading, is_pano=image.is_pano, position_accuracy_m=image.accuracy_m,
            street_name=street, street_distance_m=distance, urls_refreshed_at=now()))
        index.add(image.source, image.external_id, image.latitude, image.longitude, image.heading, image.captured_at)
        added += 1
    return added


def _stale(row: ImageryTile | None, refresh: timedelta) -> bool:
    if row is None:
        return True
    age = now() - aware(row.checked_at)
    return age >= (refresh if row.status == "ok" else ERROR_RETRY)


def scan(session_factory, *, force: bool = False, only: str | None = None, sources: list[Source] | None = None,
         stop: threading.Event | None = None, max_tiles: int | None = None) -> dict:
    """Query every tile of every source that is due. Safe to run repeatedly."""
    if not scan_lock.acquire(blocking=False):
        return {"started": False, "reason": "сканирование уже идёт"}
    summary: dict = {"started": True, "sources": {}}
    client = None
    try:
        if sources is None:
            client = http_client()
            sources = sources_for(client)
        refresh = timedelta(days=get_settings().imagery_refresh_days)
        bbox = city_bbox()
        progress.update(running=True, done=0, total=0, message=None)
        with session_factory() as db:
            index = _Index(db)
            for source in sources:
                if only and source.name != only:
                    continue
                stats = Counter()
                if not source.available:
                    summary["sources"][source.name] = {"skipped": source.unavailable_reason()}
                    continue
                due = [t for t in source.tiles(bbox)
                       if force or _stale(db.get(ImageryTile, f"{t.source}:{t.key}"), refresh)]
                due = due[:max_tiles] if max_tiles else due
                progress.update(source=source.name, done=0, total=len(due))
                failures = 0
                for tile in due:
                    if (stop is not None and stop.is_set()) or failures >= 5:
                        break
                    ok = _scan_tile(db, source, tile, index, stats)
                    failures = 0 if ok else failures + 1
                    progress["done"] += 1
                    if stop is not None:
                        stop.wait(source.pause_s)
                    else:
                        threading.Event().wait(source.pause_s)
                if failures >= 5:
                    stats["stopped_after_errors"] = 1
                summary["sources"][source.name] = dict(stats)
                logger.info("Imagery scan %s: %s", source.name, dict(stats))
        return summary
    finally:
        progress.update(running=False, source=None, finished_at=now().isoformat())
        if client is not None:
            client.close()
        scan_lock.release()


def _scan_tile(db: Session, source: Source, tile: Tile, index: _Index, stats: Counter) -> bool:
    key = f"{tile.source}:{tile.key}"
    row = db.get(ImageryTile, key)
    if row is None:
        row = ImageryTile(id=key, source=tile.source, south=tile.south, west=tile.west,
                          north=tile.north, east=tile.east, found=0, imported=0)
    try:
        result = source.fetch(tile)
    except (SourceError, KeyError, TypeError, ValueError) as exc:
        row.status, row.error, row.checked_at = "error", str(exc)[:500], now()
        db.add(row); db.commit()
        stats["errors"] += 1
        progress["message"] = row.error
        return False
    added = store_images(db, result.images, index)
    row.status, row.error, row.checked_at = "ok", None, now()
    row.found, row.imported, row.truncated = len(result.images), (row.imported or 0) + added, result.truncated
    db.add(row); db.commit()
    stats.update(tiles=1, found=len(result.images), added=added)
    return True


# --------------------------------------------------------------------------
# previews and the provider's own recognition
# --------------------------------------------------------------------------
def refresh_external(db: Session, photo: Photo) -> None:
    """Renew expiring Mapillary links and fetch Mapillary's detections once."""
    if photo.external_source != "mapillary":
        return
    with http_client() as client:
        source = Mapillary(client, get_settings().mapillary_access_token)
        if not source.available:
            return
        try:
            if photo.urls_refreshed_at is None or now() - aware(photo.urls_refreshed_at) > URL_TTL:
                thumb, image = source.refresh_urls(photo.external_id)
                if thumb:
                    photo.thumb_url, photo.image_url, photo.urls_refreshed_at = thumb, image or thumb, now()
            if photo.external_labels is None:
                photo.external_labels = source.detections(photo.external_id)
            db.commit()
        except SourceError as exc:
            logger.warning("Mapillary refresh failed: %s", exc)


def fetch_for_analysis(photo: Photo) -> bytes:
    """Download one picture into memory and re-encode it (drops metadata)."""
    settings = get_settings()
    with http_client() as client:
        if photo.external_source == "mapillary":
            source = Mapillary(client, settings.mapillary_access_token)
            _, url = source.refresh_urls(photo.external_id)
            url = url or photo.image_url
        else:
            url = photo.image_url
        data = download_image(client, photo.external_source, url, settings.max_file_size_bytes)
    try:
        img = Image.open(io.BytesIO(data)); img.load()
        img = img.convert("RGB")
        side = settings.pano_max_width if photo.is_pano else settings.max_image_dimension
        img.thumbnail((side, side))
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise SourceError(f"{photo.external_source}: not a readable image") from exc
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=85)
    return out.getvalue()


# --------------------------------------------------------------------------
# automatic AI analysis
# --------------------------------------------------------------------------
def analysed_today(db: Session) -> int:
    """AI requests spent today on external pictures (a panorama costs one per flat view)."""
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    results = db.execute(select(AIAnalysis.result).join(Photo, Photo.id == AIAnalysis.photo_id)
                         .where(Photo.external_source.is_not(None), AIAnalysis.created_at >= start)).scalars()
    return sum(int((r or {}).get("views") or 1) for r in results)


def analysis_queue(db: Session, limit: int) -> list[Photo]:
    """Newest permitted photos, spread out so neighbouring frames are not paid for twice."""
    allowed = [name for name in ("kartaview", "panoramax", "commons", "mapillary") if policy(name).ai_allowed]
    taken = list(db.execute(select(Photo.latitude, Photo.longitude, Photo.heading)
                            .where(Photo.external_source.is_not(None), Photo.ai_status == "done")))
    waiting = db.execute(select(Photo).where(
        Photo.external_source.in_(allowed), Photo.ai_status.is_(None), Photo.moderation_status != "rejected")
        .order_by(Photo.captured_at.desc()).limit(5000)).scalars()
    queue: list[Photo] = []
    for photo in waiting:
        if len(queue) >= limit:
            break
        if photo.external_source != "commons" and any(
                haversine_m(photo.latitude, photo.longitude, lat, lng) < AI_SPACING_M
                and (heading is None or photo.heading is None or _angle(heading, photo.heading) < 60)
                for lat, lng, heading in taken):
            continue
        queue.append(photo)
        taken.append((photo.latitude, photo.longitude, photo.heading))
    return queue


def analyze_pending(session_factory, limit: int | None = None, stop: threading.Event | None = None) -> dict:
    from ..media import run_analysis  # media imports this module

    settings = get_settings()
    if not ai_lock.acquire(blocking=False):
        return {"analysed": 0, "reason": "анализ уже идёт"}
    done = failed = busy = 0
    reason = None
    try:
        with session_factory() as db:
            left = settings.imagery_ai_daily_limit - analysed_today(db)
            if limit is not None:
                left = min(left, limit)
            if left <= 0:
                return {"analysed": 0, "reason": "дневной лимит AI-анализа исчерпан"}
            for number, photo in enumerate(analysis_queue(db, left)):
                if stop is not None and stop.is_set():
                    break
                cost = 4 if photo.is_pano else 1
                if cost > left:
                    continue
                left -= cost
                if number:
                    (stop or threading.Event()).wait(DOWNLOAD_PAUSE_S)
                try:
                    asyncio.run(run_analysis(db, photo, fetch_for_analysis(photo), user_id=None))
                    done += 1
                except AIServiceUnavailable as exc:
                    reason = f"AI недоступен: {str(exc)[:200]}"
                    break
                except SourceBusy as exc:  # not marked failed: it stays in the queue
                    reason = f"источник просит подождать: {str(exc)[:200]}"
                    busy += 1
                    if busy >= 3:
                        break
                except (AIServiceError, SourceError) as exc:
                    db.rollback()
                    photo.ai_status, photo.ai_error = "failed", str(exc)[:500]
                    db.commit()
                    failed += 1
        return {"analysed": done, "failed": failed, "reason": reason}
    finally:
        ai_lock.release()


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------
def coverage(db: Session, sources: list[Source]) -> dict:
    """~1 km display cells: where photos exist, where sources were asked and found none."""
    s, w, n, e = city_bbox()
    dlat, dlng = 0.01, 0.014
    tiles = list(db.execute(select(ImageryTile)).scalars())
    counts: Counter = Counter()
    for source, lat, lng in db.execute(select(Photo.external_source, Photo.latitude, Photo.longitude).where(
            Photo.external_source.is_not(None), Photo.moderation_status != "rejected")):
        counts[(int((lat - s) / dlat), int((lng - w) / dlng), source)] += 1
    names = [x.name for x in sources]
    cells = []
    row = 0
    while s + row * dlat < n - 1e-9:
        col = 0
        while w + col * dlng < e - 1e-9:
            south, west = s + row * dlat, w + col * dlng
            north, east = min(south + dlat, n), min(west + dlng, e)
            lat, lng = (south + north) / 2, (west + east) / 2
            checked = sorted({t.source for t in tiles if t.status == "ok" and t.source in names
                              and t.south <= lat < t.north and t.west <= lng < t.east})
            by_source = {name: counts[(row, col, name)] for name in names if counts[(row, col, name)]}
            state = ("photos" if by_source else "unchecked" if not checked
                     else "empty" if len(checked) == len(names) else "partial")
            cells.append({"bounds": [[round(south, 5), round(west, 5)], [round(north, 5), round(east, 5)]],
                          "state": state, "photos": by_source, "checked": checked})
            col += 1
        row += 1
    return {"cells": cells, "summary": dict(Counter(c["state"] for c in cells))}


def status(db: Session) -> dict:
    s = get_settings()
    bbox = city_bbox()
    out = []
    with http_client() as client:
        for source in sources_for(client):
            rows = list(db.execute(select(ImageryTile).where(ImageryTile.source == source.name)).scalars())
            ok = [r for r in rows if r.status == "ok"]
            errors = [r for r in rows if r.status == "error"]
            photos = db.execute(select(func.count()).select_from(Photo).where(
                Photo.external_source == source.name, Photo.moderation_status != "rejected")).scalar_one()
            analysed = db.execute(select(func.count()).select_from(Photo).where(
                Photo.external_source == source.name, Photo.ai_status == "done")).scalar_one()
            p = policy(source.name)
            out.append({
                "source": source.name, "label": p.label, "available": source.available,
                "unavailable_reason": source.unavailable_reason(), "ai_allowed": p.ai_allowed,
                "routing_allowed": p.routing_allowed, "terms_url": p.terms_url, "note": p.note,
                "tiles_total": len(source.tiles(bbox)), "tiles_checked": len(ok), "tiles_failed": len(errors),
                "tiles_truncated": sum(1 for r in ok if r.truncated),
                "last_checked_at": max((aware(r.checked_at) for r in ok), default=None),
                "last_error": errors[-1].error if errors else None, "photos": photos, "analysed": analysed})
    return {"sources": out, "scan": dict(progress), "bbox": list(bbox),
            "auto_scan": s.imagery_auto_scan, "auto_analyze": s.imagery_auto_analyze,
            "ai_daily_limit": s.imagery_ai_daily_limit, "ai_used_today": analysed_today(db),
            "refresh_days": s.imagery_refresh_days}


def street_photos_near(db: Session, lat: float, lng: float, radius_m: float = 60.0, limit: int = 8) -> list[tuple]:
    """[(distance_m, camera_faces_point | None, photo)] — context around a place, not proof about it."""
    dlat, dlng = radius_m / 111_000, radius_m / 70_000
    rows = db.execute(select(Photo).where(
        Photo.external_source.is_not(None), Photo.moderation_status != "rejected",
        Photo.latitude.between(lat - dlat, lat + dlat), Photo.longitude.between(lng - dlng, lng + dlng))).scalars()
    out = []
    for photo in rows:
        distance = haversine_m(lat, lng, photo.latitude, photo.longitude)
        if distance > radius_m:
            continue
        faces = None
        if photo.heading is not None and not photo.is_pano:
            faces = _angle(photo.heading, bearing_deg((photo.latitude, photo.longitude), (lat, lng))) <= 50
        out.append((round(distance), faces, photo))
    out.sort(key=lambda item: (item[2].ai_status != "done", item[0]))
    return out[:limit]


# --------------------------------------------------------------------------
# background worker
# --------------------------------------------------------------------------
class Worker:
    def __init__(self, session_factory) -> None:
        self.session_factory = session_factory
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="imagery", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _run(self) -> None:
        self.stop_event.wait(5)
        while not self.stop_event.is_set():
            settings = get_settings()
            retry_soon = False
            try:
                scan(self.session_factory, stop=self.stop_event)
                if settings.imagery_auto_analyze:
                    result = analyze_pending(self.session_factory, stop=self.stop_event)
                    reason = result.get("reason") or ""
                    retry_soon = reason.startswith(("AI недоступен", "источник просит"))
                    if result.get("analysed") or result.get("failed") or result.get("reason"):
                        logger.info("Imagery AI: %s", result)
            except Exception:  # the site must keep working whatever a source returns
                logger.exception("Imagery worker cycle failed")
            hours = 0.25 if retry_soon else max(0.25, settings.imagery_scan_interval_hours)
            self.stop_event.wait(hours * 3600)
