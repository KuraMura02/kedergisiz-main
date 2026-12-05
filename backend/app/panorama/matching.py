"""Decide whether a picture really shows a station. Being near the route is never enough.

A picture is attached only when all of this holds:
- the camera stood within MAX_M of the station (and its stated accuracy does not spoil that);
- no other parallel way is about as close, so we know which way it was taken on;
- for an ordinary photo the camera direction is known and looks along the station;
  a 360° panorama sees every direction;
- a picture that is not from a street survey must also show a piece of the way
  (seen by AI and not rejected, or confirmed by a person).
This is computed from metadata. It is not a human check, and the interface says so.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import AIFinding, Photo
from ..routing.geo import bearing_deg, haversine_m, project_on_segment
from ..routing.graph import Graph
from .segments import Piece, angle_between, axis_angle

NEAR_M = 25.0  # farther pictures are not even mentioned
MAX_M = 10.0
MAX_WITH_ACCURACY_M = 15.0
VIEW_DEG = 35.0
VISIBLE_M = 5.0
OTHER_WAY_MARGIN_M = 3.0
PARALLEL_DEG = 25.0
STREET_SURVEYS = ("kartaview", "panoramax", "mapillary")
WAY_FEATURES = ("sidewalk", "crossing", "steps", "kerb_lowering", "high_kerb", "sidewalk_damage")


@dataclass
class Position:
    distance_m: float
    bearing: float  # of the nearest piece, in the direction of travel
    along_m: float  # from the start of the station
    length_m: float


def locate(lat: float, lng: float, pieces: list[Piece]) -> Position:
    best, travelled = None, 0.0
    for piece in pieces:
        length = haversine_m(*piece.a, *piece.b)
        distance, t, _ = project_on_segment(lat, lng, piece.a, piece.b)
        if best is None or distance < best[0]:
            best = (distance, bearing_deg(piece.a, piece.b), travelled + t * length)
        travelled += length
    return Position(best[0], best[1], best[2], travelled)


def shows_way(findings: list[AIFinding]) -> bool:
    return any(f.feature in WAY_FEATURES and (
        (f.review_status == "pending" and f.detection == "detected")
        or (f.review_status == "confirmed" and f.confirmed_value == "present")) for f in findings)


def other_way_near(graphs: list[Graph], photo: Photo, where: Position, route_ways: set) -> bool:
    """Is there a parallel way outside the route about as close to the camera?"""
    for graph in graphs:
        for distance, index, _, _ in graph.edges_near(photo.latitude, photo.longitude,
                                                      where.distance_m + OTHER_WAY_MARGIN_M):
            edge = graph.edges[index]
            if edge.way_id in route_ways:
                continue
            if axis_angle(where.bearing, bearing_deg(graph.nodes[edge.a], graph.nodes[edge.b])) <= PARALLEL_DEG:
                return True
    return False


def judge(photo: Photo, where: Position, pieces: list[Piece], graphs: list[Graph], route_ways: set,
          findings: list[AIFinding]) -> tuple[list[str], dict | None]:
    """(reasons against, match description). The match is given only when there are no reasons."""
    reasons: list[str] = []
    if where.distance_m > MAX_M:
        reasons.append(f"дальше {round(MAX_M)} м от участка")
    accuracy = photo.position_accuracy_m or None  # rows stored earlier may hold 0 for "not reported"
    if accuracy is not None and where.distance_m + accuracy > MAX_WITH_ACCURACY_M:
        reasons.append(f"координаты неточны (±{round(accuracy)} м)")
    if any(p.way_id is None for p in pieces):
        reasons.append("участок не сопоставлен с линией OSM")
    elif other_way_near(graphs, photo, where, route_ways):
        reasons.append("рядом проходит другая линия: нельзя понять, какая из них снята")

    direction, angle = "360", None
    if not photo.is_pano:
        if photo.heading is None:
            reasons.append("направление камеры неизвестно")
            direction = None
        else:
            angle = angle_between(photo.heading, where.bearing)
            visible = min(VISIBLE_M, where.length_m / 2)
            # a stitched wide picture covers more than one lens: its measured width counts
            half = max(VIEW_DEG, float((photo.pano or {}).get("haov", 0)) / 2 - 10)
            if angle <= min(half, 90):
                direction, ahead = "forward", where.length_m - where.along_m
            elif angle >= 180 - half:
                direction, ahead = "backward", where.along_m
            else:
                direction, ahead = None, None
                reasons.append(f"камера смотрит в сторону (под углом {round(angle)}° к участку)")
            if ahead is not None and ahead < visible:
                reasons.append("камера смотрит за пределы участка")
    if photo.external_source not in STREET_SURVEYS and photo.external_source and not shows_way(findings):
        reasons.append("это не уличная съёмка, и что на снимке виден путь, не подтверждено")
    if reasons:
        return reasons, None
    return [], {"direction": direction, "angle_deg": None if angle is None else round(angle),
                "along_m": round(where.along_m, 1), "distance_m": round(where.distance_m, 1),
                "accuracy_m": accuracy, "human_checked": False}
