"""Cut a stored route into stations and attach real pictures and obstacles to each.

Honesty:
- A station without a picture stays empty: nothing is borrowed from a neighbouring street.
- Pictures are matched by distance only (not yet to a way), so they are "taken nearby",
  never proof about this stretch.
- Sources whose terms forbid route guidance never appear here.
"""

from __future__ import annotations

import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..features import PATH_ELEMENTS
from ..imagery.service import policy
from ..media import photo_out
from ..models import Obstacle, Photo, Route, User
from ..obstacle_catalog import CATALOG, label_of
from ..routing.geo import bearing_deg, haversine_m, project_on_segment
from ..routing.service import active_obstacles

STATION_M = 30.0
PANO_M = 10.0
PHOTO_M = 15.0
OBSTACLE_M = 15.0
MAX_PHOTOS = 3
MARGIN_DEG = 0.001

NOTES = (
    "Снимки подобраны только по расстоянию до линии маршрута и могут не показывать этот участок.",
    "Отсутствие метки не означает, что препятствий нет.",
)


def split_polyline(points: list, max_m: float = STATION_M) -> list[tuple[float, list]]:
    """[(length_m, points)] pieces of equal length, none longer than `max_m`."""
    points = [tuple(p) for p in points]
    lengths = [haversine_m(*a, *b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total <= 0:
        return []
    count = max(1, math.ceil(total / max_m - 1e-9))
    size = total / count
    pieces, current, done = [], [points[0]], 0.0
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        while len(pieces) < count - 1 and length > 0 and done + length >= size * (len(pieces) + 1):
            t = (size * (len(pieces) + 1) - done) / length
            cut = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            current.append(cut)
            pieces.append((size, current))
            current = [cut]
        done += length
        current.append(b)
    pieces.append((size, current))
    return pieces


def _legs(route: Route) -> list[tuple[str, bool, list]]:
    """(instruction, has barrier, geometry) for each part of the way."""
    steps = (route.details or {}).get("steps") or []
    legs = [(s.get("text") or "", bool(s.get("barrier")), s["geometry"]) for s in steps if s.get("geometry")]
    return legs or [("Участок маршрута (подробных инструкций нет)", False, route.geometry or [])]


def _nearest(stations: list[dict], lat: float, lng: float) -> tuple[float, int]:
    best = (float("inf"), -1)
    for i, station in enumerate(stations):
        line = station["geometry"]
        d = min(project_on_segment(lat, lng, a, b)[0] for a, b in zip(line, line[1:]))
        if d < best[0]:
            best = (d, i)
    return best


def _usable(photo: Photo) -> bool:
    if photo.external_source:
        return photo.moderation_status != "rejected" and policy(photo.external_source).routing_allowed
    # Users' pictures appear only after moderation, and only if they show the way itself.
    return photo.moderation_status == "approved" and photo.element in PATH_ELEMENTS and not photo.is_demo


def _obstacle(o: Obstacle, distance: float) -> dict:
    kind = CATALOG.get(o.type)
    return {
        "id": o.id, "type": o.type, "label": label_of(o.type), "positive": bool(kind and kind.positive),
        "description": o.description, "latitude": o.latitude, "longitude": o.longitude,
        "verified": o.verified, "is_demo": o.is_demo, "confirm_count": o.confirm_count or 0,
        "gone_count": o.gone_count or 0, "distance_m": round(distance, 1),
    }


def route_stations(db: Session, route: Route, viewer: User | None) -> dict:
    out = {"route_id": route.id, "route_status": route.status, "available": False, "reason": None,
           "stations": [], "coverage": None, "notes": list(NOTES)}
    if route.status == "unavailable":
        out["reason"] = "Маршрут не построен: по прямой линии пройти по участкам нельзя."
        return out

    stations: list[dict] = []
    travelled = 0.0
    for instruction, barrier, geometry in _legs(route):
        for length, points in split_polyline(geometry):
            stations.append({
                "seq": len(stations), "from_m": round(travelled, 1), "to_m": round(travelled + length, 1),
                "length_m": round(length, 1), "instruction": instruction, "barrier": barrier,
                "geometry": points, "heading": round(bearing_deg(points[0], points[-1]), 1),
                "status": "none", "photos": [], "obstacles": [],
            })
            travelled += length
    if not stations:
        out["reason"] = "У маршрута нет протяжённости."
        return out
    for station in stations:
        middle = split_polyline(station["geometry"], station["length_m"] / 2 + 0.01)
        station["middle"] = list(middle[0][1][-1])

    lats = [p[0] for s in stations for p in s["geometry"]]
    lngs = [p[1] for s in stations for p in s["geometry"]]
    photos = db.execute(select(Photo).where(
        Photo.latitude.between(min(lats) - MARGIN_DEG, max(lats) + MARGIN_DEG),
        Photo.longitude.between(min(lngs) - MARGIN_DEG, max(lngs) + MARGIN_DEG))).scalars()
    matched: dict[int, list] = {}
    for photo in photos:
        if not _usable(photo):
            continue
        distance, index = _nearest(stations, photo.latitude, photo.longitude)
        if distance <= PHOTO_M:
            matched.setdefault(index, []).append((bool(photo.is_pano) and distance <= PANO_M, distance, photo))
    for index, found in matched.items():
        found.sort(key=lambda item: (not item[0], item[1]))
        for pano, distance, photo in found[:MAX_PHOTOS]:
            item = photo_out(db, photo, viewer)
            item.update(distance_m=round(distance, 1), panorama=pano, can_manage=False)
            stations[index]["photos"].append(item)
        stations[index]["status"] = "pano" if found[0][0] else "photo"

    for o in active_obstacles(db):
        distance, index = _nearest(stations, o.latitude, o.longitude)
        if distance <= OBSTACLE_M:
            stations[index]["obstacles"].append(_obstacle(o, distance))

    total = sum(s["length_m"] for s in stations)
    by_status = {k: sum(s["length_m"] for s in stations if s["status"] == k) for k in ("pano", "photo", "none")}
    out.update(available=True, stations=stations, coverage={
        "total_m": round(total, 1),
        **{f"{k}_m": round(v, 1) for k, v in by_status.items()},
        "stations": len(stations),
        **{f"{k}_stations": sum(s["status"] == k for s in stations) for k in by_status},
    })
    if route.status == "external":
        out["notes"].append("Маршрут внешнего сервиса: особенности коляски в нём не учтены.")
    return out
