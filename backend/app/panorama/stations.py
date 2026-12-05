"""Stations of a stored route with the pictures and obstacles that really belong to them.

Honesty:
- A station without a matching picture stays empty: nothing is borrowed because it is nearby.
  Unmatched pictures are only listed (without the image), each with the reason.
- Sources whose terms forbid route guidance never appear here.
- An unverified mark is never presented as a confirmed obstacle.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..features import PATH_ELEMENTS
from ..imagery.service import policy
from ..media import photo_out, photo_path
from ..models import AIFinding, Obstacle, Photo, Route, User
from ..obstacle_catalog import CATALOG, label_of
from ..routing.geo import bearing_deg
from ..routing.service import active_obstacles, loaded_graphs
from .matching import NEAR_M, judge, locate
from .segments import group_pieces, pieces_of
from .access import facts
from .view import is_panoramic
from .walk import build_walk

OBSTACLE_M = 15.0
MAX_PHOTOS = 3
MAX_UNMATCHED = 5
MARGIN_DEG = 0.001

NOTES = (
    "Снимок привязан к участку по координатам и направлению камеры. Человек это соответствие не проверял.",
    "Снимки, которые нельзя привязать, не показываются — только перечислены с причиной.",
    "Отсутствие метки не означает, что препятствий нет.",
)


def _legs(route: Route) -> list[tuple[str, bool, list]]:
    """(instruction, has barrier, geometry) for each part of the way."""
    steps = (route.details or {}).get("steps") or []
    legs = [(s.get("text") or "", bool(s.get("barrier")), s["geometry"]) for s in steps if s.get("geometry")]
    return legs or [("Участок маршрута (подробных инструкций нет)", False, route.geometry or [])]


def _usable(photo: Photo) -> bool:
    if photo.external_source:
        return photo.moderation_status != "rejected" and policy(photo.external_source).routing_allowed
    # Users' pictures appear only after moderation, and only if they show the way itself.
    return (photo.moderation_status == "approved" and photo.element in PATH_ELEMENTS and not photo.is_demo
            and photo_path(photo).is_file())


def _obstacle(o: Obstacle, distance: float) -> dict:
    kind = CATALOG.get(o.type)
    state = "demo" if o.is_demo else "verified" if o.verified else "unverified"
    return {
        "id": o.id, "type": o.type, "label": label_of(o.type), "positive": bool(kind and kind.positive),
        "description": o.description, "latitude": o.latitude, "longitude": o.longitude,
        "verified": o.verified and not o.is_demo, "state": state, "is_demo": o.is_demo,
        "confirm_count": o.confirm_count or 0, "gone_count": o.gone_count or 0,
        "distance_m": round(distance, 1),
    }


def _unmatched(photo: Photo, distance: float, reasons: list[str]) -> dict:
    """Deliberately without the image: an unmatched picture must not stand in for the station."""
    external = bool(photo.external_source)
    return {
        "id": photo.id, "panorama": bool(photo.is_pano), "distance_m": round(distance, 1),
        "source_label": policy(photo.external_source).label if external else "фото пользователя",
        "source_url": photo.source_url if external else None,
        "captured_at": photo.captured_at.date().isoformat() if photo.captured_at else None,
        "reasons": reasons,
    }


def route_stations(db: Session, route: Route, viewer: User | None) -> dict:
    out = {"route_id": route.id, "route_status": route.status, "available": False, "reason": None,
           "stations": [], "walk": [], "coverage": None, "notes": list(NOTES)}
    if route.status == "unavailable":
        out["reason"] = "Маршрут не построен: по прямой линии пройти по участкам нельзя."
        return out

    legs = _legs(route)
    graphs = loaded_graphs()
    pieces = pieces_of([geometry for _, _, geometry in legs], graphs)
    stations: list[dict] = []
    inside: list[list] = []  # pieces of each station
    travelled = 0.0
    for reason, group in group_pieces(pieces):
        points = [group[0].a] + [p.b for p in group]
        place = locate(*points[0], group)
        instruction, barrier, _ = legs[group[0].leg]
        stations.append({
            "seq": len(stations), "from_m": round(travelled, 1), "to_m": round(travelled + place.length_m, 1),
            "length_m": round(place.length_m, 1), "instruction": instruction, "barrier": barrier,
            "starts_at": reason, "kind": group[0].kind, "street": group[0].name,
            "geometry": points, "middle": list(points[len(points) // 2]) if len(points) > 2 else
            [(points[0][0] + points[-1][0]) / 2, (points[0][1] + points[-1][1]) / 2],
            "heading": round(bearing_deg(points[0], points[-1]), 1),
            "status": "none", "photos": [], "unmatched": [], "obstacles": [], "access": facts(group),
        })
        inside.append(group)
        travelled += place.length_m
    if not stations:
        out["reason"] = "У маршрута нет протяжённости."
        return out

    lats = [p[0] for s in stations for p in s["geometry"]]
    lngs = [p[1] for s in stations for p in s["geometry"]]
    photos = [p for p in db.execute(select(Photo).where(
        Photo.latitude.between(min(lats) - MARGIN_DEG, max(lats) + MARGIN_DEG),
        Photo.longitude.between(min(lngs) - MARGIN_DEG, max(lngs) + MARGIN_DEG))).scalars() if _usable(p)]
    route_ways = {p.way_id for p in pieces if p.way_id is not None}
    matched: dict[int, list] = {}
    unmatched: dict[int, list] = {}
    for photo in photos:
        near = []
        for i, group in enumerate(inside):
            where = locate(photo.latitude, photo.longitude, group)
            if where.distance_m <= NEAR_M:
                near.append((where.distance_m, i, where))
        if not near:
            continue
        near.sort(key=lambda item: item[:2])
        findings = list(db.execute(select(AIFinding).where(AIFinding.photo_id == photo.id)).scalars())
        verdicts = [(i, where, *judge(photo, where, inside[i], graphs, route_ways, findings))
                    for _, i, where in near]
        # one picture belongs to at most one station: the closest one it really shows
        accepted = next((v for v in verdicts if v[3] is not None), None)
        if accepted:
            matched.setdefault(accepted[0], []).append((accepted[3], photo))
        else:
            i, where, reasons, _ = verdicts[0]
            unmatched.setdefault(i, []).append(_unmatched(photo, where.distance_m, reasons))
    panoramas = [(stations[i]["from_m"] + match["along_m"], i, match, photo)
                 for i, found in matched.items() for match, photo in found if is_panoramic(photo)]
    for i, found in matched.items():
        found.sort(key=lambda item: (not item[1].is_pano, item[0]["direction"] == "backward", item[0]["distance_m"]))
        for match, photo in found[:MAX_PHOTOS]:
            item = photo_out(db, photo, viewer)
            item.update(match=match, distance_m=match["distance_m"], panorama=bool(photo.is_pano), can_manage=False)
            stations[i]["photos"].append(item)
        stations[i]["status"] = "pano" if found[0][1].is_pano else "photo"
    for i, found in unmatched.items():
        found.sort(key=lambda item: item["distance_m"])
        stations[i]["unmatched"] = found[:MAX_UNMATCHED]

    marks = list(active_obstacles(db))
    for o in marks:
        distance, i = min((locate(o.latitude, o.longitude, group).distance_m, i) for i, group in enumerate(inside))
        if distance <= OBSTACLE_M:
            stations[i]["obstacles"].append(_obstacle(o, distance))

    walk = build_walk(db, stations, inside, panoramas, marks, viewer)
    total = sum(s["length_m"] for s in stations)
    by_status = {k: sum(s["length_m"] for s in stations if s["status"] == k) for k in ("pano", "photo", "none")}
    out.update(available=True, stations=stations, walk=walk, coverage={
        "panorama_points": sum(1 for point in walk if point["type"] == "pano"),
        "total_m": round(total, 1),
        **{f"{k}_m": round(v, 1) for k, v in by_status.items()},
        "stations": len(stations),
        **{f"{k}_stations": sum(s["status"] == k for s in stations) for k in by_status},
        "unmatched_photos": sum(len(v) for v in unmatched.values()),
    })
    if route.status == "external":
        out["notes"].append("Маршрут внешнего сервиса: особенности коляски в нём не учтены.")
    return out
