"""Small geodesy helpers (city scale; equirectangular projection is accurate enough)."""

from __future__ import annotations

import math

EARTH_M = 6_371_000.0


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_M * math.asin(math.sqrt(a))


def project_on_segment(lat: float, lng: float, a: tuple[float, float], b: tuple[float, float]):
    """Returns (distance_m, t in [0,1], (lat, lng) of the closest point)."""
    k = math.cos(math.radians(lat))
    ax, ay = (a[1] - lng) * k, a[0] - lat
    bx, by = (b[1] - lng) * k, b[0] - lat
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    t = 0.0 if length_sq == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length_sq))
    point = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return haversine_m(lat, lng, point[0], point[1]), t, point


def distance_to_polyline_m(lat: float, lng: float, line: list) -> float:
    if not line:
        return float("inf")
    if len(line) == 1:
        return haversine_m(lat, lng, line[0][0], line[0][1])
    return min(project_on_segment(lat, lng, line[i], line[i + 1])[0] for i in range(len(line) - 1))


def bearing_deg(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360
