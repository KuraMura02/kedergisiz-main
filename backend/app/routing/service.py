"""Route orchestration: entrance choice → local graph router → honest fallbacks → persistence.

Honesty:
- Street data from OpenStreetMap is not human-verified by us, so a street route is never
  reported as accessible=true or fully_verified=true.
- External services do not model wheelchairs; their result is labelled `external`.
- A straight line is labelled `unavailable`: it is not a route.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path as FsPath

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..config import get_settings
from ..models import ACCESSIBLE, INACCESSIBLE, PARTIALLY_ACCESSIBLE, Building, Entrance, Obstacle, Route, RouteSegment
from ..obstacle_catalog import label_of
from .engine import OutOfCoverage, Path, find_path
from .geo import distance_to_polyline_m, haversine_m
from .graph import Graph, registry
from .instructions import build_steps
from .profiles import BLOCKER_LABELS, ObstacleInfo, assess_way, is_barrier_for

logger = logging.getLogger("kedergisiz.routing")

MOBILITY = ("wheelchair", "reduced_mobility")
USER_AGENT = "kedergisiz-routing/1.0"


# ---------------- data access ----------------
def active_obstacles(db: Session) -> list[Obstacle]:
    now = datetime.now(timezone.utc)
    return list(db.execute(select(Obstacle).where(
        Obstacle.resolved_at.is_(None),
        or_(Obstacle.expires_at.is_(None), Obstacle.expires_at > now),
    )).scalars())


def _info(o: Obstacle) -> ObstacleInfo:
    return ObstacleInfo(
        id=o.id, latitude=o.latitude, longitude=o.longitude, type=o.type,
        blocks_wheelchair=o.blocks_wheelchair, verified=o.verified, is_demo=o.is_demo,
        confirm_count=o.confirm_count or 0, gone_count=o.gone_count or 0, description=o.description,
    )


def data_dir() -> FsPath:
    path = FsPath(get_settings().osm_data_dir)
    return path if path.is_absolute() else FsPath(__file__).resolve().parents[2] / path


def loaded_graphs() -> list[Graph]:
    return registry.graphs(data_dir())


# ---------------- entrance choice ----------------
def choose_entrance(db: Session, building: Building | None, origin: tuple[float, float],
                    profile: str = "wheelchair") -> Entrance | None:
    """Verified facts outrank unverified claims; inaccessible entrances come last."""
    if building is None:
        return None
    entrances = list(db.execute(select(Entrance).where(Entrance.building_id == building.id)).scalars())
    if not entrances:
        return None
    if profile not in MOBILITY:
        return next((e for e in entrances if e.kind == "main"), entrances[0])

    def rank(e: Entrance):
        if e.accessibility_status == ACCESSIBLE:
            tier = 5 if e.verified else 3
        elif e.accessibility_status == PARTIALLY_ACCESSIBLE:
            tier = 4 if e.verified else 2.5
        elif e.accessibility_status == INACCESSIBLE:
            tier = 0 if e.verified else 1
        else:
            tier = 2
        has_coords = e.latitude is not None and e.longitude is not None
        distance = haversine_m(*origin, e.latitude, e.longitude) if has_coords else 1e9
        return (tier, has_coords, e.kind == "main", -distance)

    return max(entrances, key=rank)


# ---------------- external fallback ----------------
async def _external_route(profile: str, origin, destination) -> dict | None:
    settings = get_settings()
    if not settings.external_routing_enabled:
        return None
    mode = "car" if profile == "car" else "foot"
    base = settings.external_routing_url.rstrip("/")
    url = (f"{base}/routed-{mode}/route/v1/{'driving' if mode == 'car' else 'foot'}/"
           f"{origin[1]},{origin[0]};{destination[1]},{destination[0]}")
    try:
        async with httpx.AsyncClient(timeout=settings.external_routing_timeout_seconds,
                                     headers={"User-Agent": USER_AGENT}) as client:
            resp = await client.get(url, params={"overview": "full", "geometries": "geojson", "steps": "true"})
        resp.raise_for_status()
        route = resp.json()["routes"][0]
        geometry = [[c[1], c[0]] for c in route["geometry"]["coordinates"]]
        steps = []
        for leg in route.get("legs", []):
            for s in leg.get("steps", []):
                distance = float(s.get("distance", 0))
                if distance <= 0:
                    continue
                loc = (s.get("maneuver") or {}).get("location") or [origin[1], origin[0]]
                name = f"«{s['name']}»" if s.get("name") else "участок без названия"
                steps.append({"text": f"Следуйте: {name}, {round(distance)} м.", "distance_m": distance,
                              "lat": loc[1], "lng": loc[0]})
        return {"geometry": geometry, "distance_m": float(route["distance"]),
                "duration_s": float(route["duration"]), "steps": steps}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("External routing failed: %s", type(exc).__name__)
        return None


# ---------------- helpers ----------------
class NoDetour(Exception):
    """The street data offers no way round the places the traveller wants to avoid."""


def _local_route(profile, origin, destination, obstacles, strict, avoid=()) -> tuple[Graph, Path, Path | None] | str:
    """Returns (graph, path, plain_foot_path) or a reason string why local routing is impossible."""
    graphs = [g for g in loaded_graphs() if g.contains(*origin) and g.contains(*destination)]
    if not graphs:
        return "Локальные данные OSM для этого района не загружены."
    for graph in graphs:
        try:
            path = find_path(graph, profile, origin, destination, obstacles, strict=strict, avoid=list(avoid))
        except OutOfCoverage:
            continue
        if path is None:
            continue
        foot = None
        if profile in MOBILITY:
            foot = find_path(graph, "foot", origin, destination, [])
        return graph, path, foot
    return "Точки слишком далеко от известных дорог или между ними нет связи в данных OSM."


def _comparison(profile: str, path: Path, foot: Path | None, obstacles: list[ObstacleInfo]) -> dict | None:
    if foot is None:
        return None
    chosen_ways = {t.way_id for t in path.traversals}
    met = {o.id for t in path.traversals for o in t.obstacles}
    avoided: list[str] = []

    def add(text: str) -> None:
        if text not in avoided:
            avoided.append(text)

    for t in foot.traversals:
        if t.way_id not in chosen_ways:
            for code in assess_way(profile, t.tags).blockers:
                add(BLOCKER_LABELS.get(code, code))
    for ob in obstacles:
        if ob.id not in met and is_barrier_for(profile, ob) and \
                distance_to_polyline_m(ob.latitude, ob.longitude, foot.geometry) <= 15:
            add(label_of(ob.type).lower() + ("" if ob.verified and not ob.is_demo else " (не проверено)"))
    return {"foot_distance_m": round(foot.distance_m, 1),
            "extra_m": round(path.distance_m - foot.distance_m, 1), "avoided": avoided}


def _tri(entrance: Entrance | None, key: str) -> str:
    if entrance is None:
        return "unknown"
    for f in entrance.features:
        if f.key == key:
            return f.value if f.value in ("true", "false", "unknown") else "unknown"
    return "unknown"


def _entrance_warnings(chosen: Entrance | None, building: Building | None) -> list[str]:
    if building is None:
        return []
    if chosen is None:
        return ["Входы здания не описаны в данных; подъезд к зданию не проверен."]
    out = []
    if chosen.accessibility_status == INACCESSIBLE:
        out.append(f"Вход «{chosen.name}» помечен как недоступный.")
    elif chosen.accessibility_status != ACCESSIBLE:
        out.append(f"Доступность входа «{chosen.name}» подтверждена не полностью.")
    if not chosen.verified:
        out.append("Данные о входе не прошли человеческую проверку.")
    if chosen.kind != "main":
        out.append(f"Используется альтернативный вход «{chosen.name}». {chosen.instructions or ''}".strip())
    return out


def _entrance_instruction(chosen: Entrance | None) -> str | None:
    if chosen is None:
        return None
    parts = [f"Вход: «{chosen.name}»."]
    if chosen.instructions:
        parts.append(chosen.instructions)
    if chosen.requires_call:
        parts.append("Может потребоваться звонок охране или в службу поддержки.")
    if chosen.requires_assistance:
        parts.append("Может потребоваться помощь сотрудника.")
    return " ".join(parts)[:500]


def _path_segments(path: Path, profile: str) -> tuple[list[RouteSegment], list[dict]]:
    segments, steps = [], []
    for i, step in enumerate(build_steps(path, profile)):
        first, last = step.traversals[0], step.traversals[-1]
        obstacles = {o.id: o for t in step.traversals for o in t.obstacles}
        blockers = {c for t in step.traversals for c in t.blockers}
        surfaces = {t.tags.get("surface") for t in step.traversals}
        kerbs = {t.kerb for t in step.traversals if t.crossing}
        barrier = bool(blockers) or any(is_barrier_for(profile, o) for o in obstacles.values())
        segments.append(RouteSegment(
            sequence=i, from_lat=first.coords[0][0], from_lng=first.coords[0][1],
            to_lat=last.coords[1][0], to_lng=last.coords[1][1], distance_m=round(step.distance_m, 1),
            instruction=step.text[:500],
            has_ramp="unknown",
            has_steps="true" if any(t.tags.get("highway") == "steps" for t in step.traversals) else "unknown",
            kerb_lowered="false" if "raised" in kerbs else "true" if kerbs and kerbs <= {"lowered", "flush"} else "unknown",
            surface_ok="false" if "surface" in blockers else "unknown",
            crossing_type="crossing" if any(t.crossing for t in step.traversals) else None,
            accessible="false" if barrier and profile in MOBILITY else "unknown",
            verified=False,
            notes=("покрытие: " + ", ".join(sorted(s for s in surfaces if s))) if any(surfaces) else None,
            obstacle_ids=list(obstacles),
        ))
        steps.append({"text": step.text, "distance_m": round(step.distance_m, 1),
                      "lat": first.coords[0][0], "lng": first.coords[0][1],
                      "known": all(t.known for t in step.traversals), "barrier": barrier,
                      "geometry": [list(first.coords[0])] + [list(t.coords[1]) for t in step.traversals]})
    return segments, steps


# ---------------- main entry ----------------
async def build_accessible_route(
    db: Session, *, origin: tuple[float, float], origin_name: str | None, destination: tuple[float, float],
    destination_name: str | None, destination_building_id: str | None, profile: str, user_id: str | None,
    strict: bool = False, avoid: list[tuple[float, float]] | None = None,
) -> Route:
    building = db.get(Building, destination_building_id) if destination_building_id else None
    chosen = choose_entrance(db, building, origin, profile)
    if chosen and chosen.latitude is not None and chosen.longitude is not None:
        target = (chosen.latitude, chosen.longitude)
    elif building is not None:
        target = (building.latitude, building.longitude)
    else:
        target = destination

    obstacles = [_info(o) for o in active_obstacles(db)]
    mobility = profile in MOBILITY
    warnings: list[str] = []
    reasons: list[str] = []
    comparison = None
    coverage: float | None = None

    local = await run_in_threadpool(_local_route, profile, origin, target, obstacles, strict, avoid or ())
    if avoid and isinstance(local, str):  # an outside service or a straight line cannot promise a detour
        raise NoDetour("Обход по данным OpenStreetMap не найден.")
    if not isinstance(local, str):
        graph, path, foot = local
        geometry = path.geometry
        distance, duration = path.distance_m, path.duration_s
        provider = "local-osm"
        coverage = round(path.coverage, 3)
        segments, steps = _path_segments(path, profile)
        met = {o.id: o for t in path.traversals for o in t.obstacles}
        on_path = [o for o in met.values() if is_barrier_for(profile, o)]
        hard = sorted({c for t in path.traversals for c in t.blockers if not c.startswith("obstacle:")})
        status = "has_barriers" if path.relaxed or on_path else "ok"
        warnings += [o.warning() for o in on_path]
        warnings += [f"На маршруте: {BLOCKER_LABELS.get(c, c)}." for c in hard]
        if path.relaxed:
            reasons.append("Путь без известных барьеров не найден. Показан вариант с наименьшими препятствиями.")
        comparison = _comparison(profile, path, foot, obstacles)
        if comparison and comparison["avoided"]:
            reasons.append("Обход по сравнению с обычным пешим путём: " + ", ".join(comparison["avoided"]) + ".")
        if mobility:
            reasons.append(f"Данные о покрытии или доступности известны для {round(coverage * 100)}% пути.")
        for point, gap in (("старта", path.snap_start_m), ("финиша", path.snap_goal_m)):
            if gap > 30:
                warnings.append(f"От точки {point} до ближайшей известной дороги ~{round(gap)} м — этот отрезок не построен.")
        if graph.timestamp:
            reasons.append(f"Дорожные данные OpenStreetMap от {graph.timestamp[:10]}.")
        accessible = "false" if mobility and (hard or any(o.trusted for o in on_path)) else "unknown"
    else:
        warnings.append(local)
        external = await _external_route(profile, origin, target)
        if external:
            geometry, distance, duration = external["geometry"], external["distance_m"], external["duration_s"]
            provider, status, steps = "fossgis-" + ("car" if profile == "car" else "foot"), "external", external["steps"]
            if mobility:
                warnings.append("Маршрут построен обычным пешим сервисом: ступени, бордюры и покрытие для коляски НЕ учтены.")
        else:
            distance, duration = haversine_m(*origin, *target), None
            geometry, provider, status, steps = [list(origin), list(target)], "straight-line", "unavailable", []
            warnings.append("Маршрут построить не удалось. Показана прямая линия — по ней нельзя двигаться как по маршруту.")
        near = [o for o in obstacles if is_barrier_for(profile, o)
                and distance_to_polyline_m(o.latitude, o.longitude, geometry) <= 25]
        warnings += [o.warning() for o in near]
        met = {o.id: o for o in near}
        on_path = near
        accessible = "false" if mobility and any(o.trusted for o in near) else "unknown"
        segments = [RouteSegment(
            sequence=0, from_lat=origin[0], from_lng=origin[1], to_lat=target[0], to_lng=target[1],
            distance_m=round(distance, 1),
            instruction="Прямая линия (не маршрут)" if status == "unavailable" else "Маршрут внешнего сервиса",
            has_ramp="unknown", has_steps="unknown", kerb_lowered="unknown", surface_ok="unknown",
            accessible=accessible, verified=False, obstacle_ids=list(met),
        )]

    if mobility:
        warnings += _entrance_warnings(chosen, building)
        if chosen is not None and chosen.accessibility_status == INACCESSIBLE:
            accessible = "false"
    if chosen is not None:
        segments.append(RouteSegment(
            sequence=len(segments), from_lat=target[0], from_lng=target[1], to_lat=target[0], to_lng=target[1],
            distance_m=0.0, instruction=_entrance_instruction(chosen),
            has_ramp=_tri(chosen, "ramp"), has_steps=_tri(chosen, "stairs"), kerb_lowered=_tri(chosen, "kerb_lowered"),
            surface_ok="unknown",
            accessible={ACCESSIBLE: "true", INACCESSIBLE: "false"}.get(chosen.accessibility_status, "unknown"),
            verified=chosen.verified, obstacle_ids=[],
        ))
        if mobility:
            steps = [*steps, {"text": _entrance_instruction(chosen), "distance_m": 0.0, "lat": target[0], "lng": target[1]}]

    fully_verified = False  # street data is never fully human-verified
    warnings.append("Маршрут не проверен полностью: на участках без подтверждённых данных состояние "
                    "тротуаров, бордюров и переходов неизвестно.")

    score = None
    if mobility:
        score = 0.3 + 0.5 * (coverage or 0.0) - 0.15 * min(len(on_path), 3)
        if status in ("has_barriers", "unavailable"):
            score -= 0.2
        if chosen is not None and chosen.accessibility_status == INACCESSIBLE:
            score -= 0.3
        score = round(max(0.0, min(1.0, score)), 2)

    summary = []
    if building is not None:
        summary.append(f"До здания «{building.name}».")
    if chosen is not None:
        summary.append(f"Вход: «{chosen.name}».")
    summary.append({"ok": "Известных непреодолимых препятствий на пути нет.",
                    "has_barriers": "На пути есть препятствия — см. список.",
                    "external": "Использован внешний сервис без учёта особенностей коляски.",
                    "unavailable": "Маршрут недоступен."}[status])

    route = Route(
        user_id=user_id, origin_lat=origin[0], origin_lng=origin[1], origin_name=origin_name,
        destination_building_id=building.id if building else None,
        destination_name=destination_name or (building.name if building else None),
        destination_lat=target[0], destination_lng=target[1], chosen_entrance_id=chosen.id if chosen else None,
        profile=profile, accessible=accessible, fully_verified=fully_verified, accessibility_score=score,
        distance_m=round(distance, 1), duration_s=round(duration, 1) if duration is not None else None,
        summary=" ".join(summary), warnings=list(dict.fromkeys(warnings)), geometry=[list(p) for p in geometry],
        base_provider=provider, segments=segments, status=status,
        details={"data_coverage": coverage, "reasons": reasons, "steps": steps, "comparison": comparison,
                 "avoid": [list(p) for p in avoid or []],
                 "barriers": [{"id": o.id, "type": o.type, "label": label_of(o.type), "lat": o.latitude,
                               "lng": o.longitude, "verified": o.verified, "is_demo": o.is_demo} for o in on_path]},
    )
    db.add(route)
    db.commit()
    db.refresh(route)
    return route
