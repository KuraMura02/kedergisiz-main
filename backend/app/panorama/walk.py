"""The route as consecutive geographic points a person walks through in the viewer.

A point is either a real panorama bound to that place, or an honest gap. Pictures are never
repeated and never moved: a point stands where its camera stood, projected on its own station.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..features import FEATURES
from ..media import photo_out, photo_url
from ..models import AIFinding, Obstacle, Photo, User
from ..obstacle_catalog import CATALOG, label_of
from ..routing.geo import bearing_deg, haversine_m
from .segments import Piece
from .view import geometry_of

SPACING_M = 4.0  # nearer neighbours add nothing to a walk
HOTSPOT_M = 30.0


def _place(group: list[Piece], along: float) -> tuple[tuple, float]:
    """(point on the route, bearing of travel) at `along` metres from the start of a station."""
    travelled = 0.0
    for piece in group:
        length = haversine_m(*piece.a, *piece.b)
        if along <= travelled + length or piece is group[-1]:
            t = 0.0 if not length else max(0.0, min(1.0, (along - travelled) / length))
            point = (piece.a[0] + (piece.b[0] - piece.a[0]) * t, piece.a[1] + (piece.b[1] - piece.a[1]) * t)
            return point, bearing_deg(piece.a, piece.b)
        travelled += length
    raise ValueError("empty station")


def _hotspots(photo: Photo, marks: list[Obstacle]) -> list[dict]:
    here = (photo.latitude, photo.longitude)
    out = []
    for o in marks:
        distance = haversine_m(*here, o.latitude, o.longitude)
        if distance > HOTSPOT_M:
            continue
        kind = CATALOG.get(o.type)
        out.append({"id": o.id, "label": label_of(o.type), "positive": bool(kind and kind.positive),
                    "state": "demo" if o.is_demo else "verified" if o.verified else "unverified",
                    "latitude": o.latitude, "longitude": o.longitude, "distance_m": round(distance, 1),
                    "bearing": round(bearing_deg(here, (o.latitude, o.longitude)), 1)})
    return sorted(out, key=lambda item: item["distance_m"])


def _ai_marks(db: Session, photo: Photo) -> list[dict]:
    """Directions in which the model saw something; the exact spot and distance are unknown."""
    rows = db.execute(select(AIFinding).where(AIFinding.photo_id == photo.id,
                                              AIFinding.review_status != "rejected")).scalars()
    return [{"id": f.id, "feature": f.feature, "label": FEATURES[f.feature].label,
             "positive": FEATURES[f.feature].positive, "yaw": f.view["yaw"], "pitch": f.view["pitch"],
             "confidence": f.confidence, "review_status": f.review_status, "confirmed_value": f.confirmed_value,
             "description": f.description}
            for f in rows if f.view and f.detection == "detected" and f.feature in FEATURES]


def build_walk(db: Session, stations: list[dict], inside: list[list], panoramas: list[tuple],
               marks: list[Obstacle], viewer: User | None) -> list[dict]:
    by_station: dict[int, list] = {}
    for at, i, match, photo in sorted(panoramas, key=lambda item: (item[0], item[3].id)):
        by_station.setdefault(i, []).append((at, match, photo))
    points: list[dict] = []
    for i, station in enumerate(stations):
        # spacing thins pictures inside a station only: a station that has one is never shown as empty
        chosen: list[tuple] = []
        for at, match, photo in by_station.get(i, []):
            url = photo.image_url if photo.external_source else photo_url(photo, viewer)
            if not url:
                continue
            if chosen and at - chosen[-1][0] < SPACING_M:
                if chosen[-1][2].external_source and not photo.external_source:
                    chosen[-1] = (at, match, photo, url)  # our own checked picture wins over a neighbour
                continue
            chosen.append((at, match, photo, url))
        for at, match, photo, url in chosen:
            _, travel = _place(inside[i], at - station["from_m"])
            item = photo_out(db, photo, viewer)
            item.update(match=match, distance_m=match["distance_m"], panorama=bool(photo.is_pano), can_manage=False)
            points.append({
                "type": "pano", "station": i, "at_m": round(at, 1), "lat": photo.latitude, "lng": photo.longitude,
                "travel_bearing": round(travel, 1), "url": url, "view": geometry_of(photo), "photo": item,
                "hotspots": _hotspots(photo, marks), "ai_marks": _ai_marks(db, photo)})
        if not chosen:
            point, travel = _place(inside[i], station["length_m"] / 2)
            points.append({"type": "gap", "station": i,
                           "at_m": round(station["from_m"] + station["length_m"] / 2, 1),
                           "lat": point[0], "lng": point[1], "travel_bearing": round(travel, 1)})
    return points
