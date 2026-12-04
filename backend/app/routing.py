"""Accessible routing (§4, §5). Mobility-aware, HONEST.

What we account for where data exists:
- ramps (panadurs), steps, sidewalk state, accessible crossings, kerb lowering,
  wheelchair-approach to building, alternative accessible entrances.

Base street path comes from OSRM foot routing (no API key); on any failure we
fall back to a straight line. Neither OSRM nor a straight line verifies
accessibility — our DB overlay adds known obstacles / verified features.

Honesty:
- We NEVER invent accessibility of roads, sidewalks or crossings.
- `fully_verified` is true only if base path + relevant DB data are verified;
  otherwise we say route is not fully verified.
- Demo data is marked; synthetic demo segments are labeled.
- `accessible` tri-state: true|false|unknown. `accessibility_score` is an
  ESTIMATE from available data, not a guarantee.

Google Routes API could replace/augment OSRM when GOOGLE_MAPS_API_KEY is set;
we deliberately do NOT harvest Street View images for analysis (Google ToS).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    ACCESSIBLE,
    INACCESSIBLE,
    PARTIALLY_ACCESSIBLE,
    UNCERTAIN,
    Building,
    Entrance,
    Obstacle,
    Route,
    RouteSegment,
)

EARTH_M = 6_371_000.0

# Obstacle types that block a wheelchair on footways; positive infra marked blocks_wheelchair=False.
POSITIVE_CROSSING = "kerb_lowered_crossing"
POSITIVE_RAMP = "ramp"
POSITIVE_ALT_ENTRANCE = "alternative_entrance"

# Obstacle types impacting crossing/sidewalk
CROSSING_BLOCK = {"blocked_crossing", "crossing_without_kerb_lowering", "high_kerb", "broken_crossing"}
SIDEWALK_BAD = {"damaged_sidewalk", "inaccessible_sidewalk", "blocked_sidewalk", "construction_barrier"}


@dataclass
class RouteResult:
    geometry: list[list[float]]  # [[lat,lng],...]
    distance_m: float
    duration_s: float | None
    base_provider: str
    segments_raw: list[dict] = field(default_factory=list)


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_M * math.asin(math.sqrt(a))


async def base_route(origin: tuple[float, float], dest: tuple[float, float]) -> RouteResult:
    """OSRM foot base path; fallback straight line. Never claims accessibility."""
    settings = get_settings()
    o_lat, o_lng = origin
    d_lat, d_lng = dest
    straight = haversine_m(o_lat, o_lng, d_lat, d_lng)
    if settings.osrm_enabled:
        url = (f"{settings.osrm_base_url}/route/v1/foot/"
               f"{o_lng},{o_lat};{d_lng},{d_lat}")
        try:
            async with httpx.AsyncClient(timeout=settings.osrm_timeout_seconds) as client:
                resp = await client.get(url, params={
                    "overview": "full", "geometries": "geojson", "steps": "true",
                })
            if resp.status_code == 200:
                data = resp.json()
                routes = data.get("routes") or []
                if routes:
                    r = routes[0]
                    coords = ((r.get("geometry") or {}).get("coordinates")) or []
                    geometry = [[c[1], c[0]] for c in coords] or [[o_lat, o_lng], [d_lat, d_lng]]
                    steps = []
                    for leg in r.get("legs") or []:
                        for s in leg.get("steps") or []:
                            loc = s.get("location") or [o_lng, o_lat]
                            steps.append({
                                "distance_m": float(s.get("distance", 0.0)),
                                "instruction": (s.get("maneuver") or {}).get("type", ""),
                                "name": s.get("name") or "",
                                "to_lng": loc[0], "to_lat": loc[1],
                            })
                    return RouteResult(
                        geometry=geometry,
                        distance_m=float(r.get("distance", straight)),
                        duration_s=float(r.get("duration")) if r.get("duration") is not None else None,
                        base_provider="osrm-foot",
                        segments_raw=steps,
                    )
        except (httpx.HTTPError, ValueError, KeyError):
            pass  # fall through to straight line; still honest
    return RouteResult(
        geometry=[[o_lat, o_lng], [d_lat, d_lng]],
        distance_m=straight,
        duration_s=None,
        base_provider="straight-line",
        segments_raw=[],
    )


def _min_dist_to_geometry(lat: float, lng: float, geometry: list[list[float]]) -> float:
    """Approx distance from point to polyline (sampled vertices + segment checks)."""
    best = float("inf")
    pts = geometry if geometry else []
    for i in range(len(pts)):
        a = pts[i]
        best = min(best, haversine_m(lat, lng, a[0], a[1]))
        if i + 1 < len(pts):
            b = pts[i + 1]
            # midpoint sample
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            best = min(best, haversine_m(lat, lng, mid[0], mid[1]))
    return best


def choose_entrance(db: Session, building: Building | None, origin: tuple[float, float]) -> Entrance | None:
    """Prefer accessible verified alternative entrance for wheelchair users (§4, §6)."""
    if building is None:
        return None
    entrances = list(db.execute(
        select(Entrance).where(Entrance.building_id == building.id)
    ).scalars())
    if not entrances:
        return None

    def has_coords(e: Entrance) -> bool:
        return e.latitude is not None and e.longitude is not None

    def rank(e: Entrance):
        acc = e.accessibility_status
        acc_score = {ACCESSIBLE: 3, PARTIALLY_ACCESSIBLE: 2, UNCERTAIN: 1, INACCESSIBLE: 0}.get(acc, 1)
        verified = 1 if e.verified else 0
        # distance from origin (closer better) as tie-break
        dist = haversine_m(origin[0], origin[1], e.latitude, e.longitude) if has_coords(e) else 1e9
        return (acc_score, verified, -dist)

    main_acc = next((e for e in entrances if e.kind == "main"), None)
    accessible_alts = [e for e in entrances if e.kind != "main"
                       and e.accessibility_status == ACCESSIBLE and has_coords(e)]
    # If main is inaccessible but an accessible alternative exists -> prefer alternative (§4)
    if main_acc is not None and main_acc.accessibility_status == INACCESSIBLE and accessible_alts:
        return sorted(accessible_alts, key=rank, reverse=True)[0]
    return sorted(entrances, key=rank, reverse=True)[0]


async def build_accessible_route(
    db: Session,
    *,
    origin: tuple[float, float],
    origin_name: str | None,
    destination: tuple[float, float],
    destination_name: str | None,
    destination_building_id: str | None,
    profile: str,
    user_id: str | None,
) -> Route:
    settings = get_settings()
    building: Building | None = None
    if destination_building_id:
        building = db.get(Building, destination_building_id)

    # Entrance choice (alternative accessible entrance logic, §4/§6)
    chosen = choose_entrance(db, building, origin)
    if chosen and chosen.latitude is not None and chosen.longitude is not None:
        routed_dest = (chosen.latitude, chosen.longitude)
    elif building is not None:
        routed_dest = (building.latitude, building.longitude)
    else:
        routed_dest = destination

    base = await base_route(origin, routed_dest)

    # ---- overlay our accessibility DB onto the path ----
    warnings: list[str] = []
    geometry = base.geometry
    obstacle_ids: list[str] = []
    blocking = 0
    known_positive_crossing_near_block = False

    # bounding box margin ~ 60 m
    margin = 0.001
    lat_min = min(p[0] for p in geometry) - margin
    lat_max = max(p[0] for p in geometry) + margin
    lng_min = min(p[1] for p in geometry) - margin
    lng_max = max(p[1] for p in geometry) + margin

    obstacles = list(db.execute(
        select(Obstacle).where(
            Obstacle.resolved_at.is_(None),
            Obstacle.latitude.between(lat_min, lat_max),
            Obstacle.longitude.between(lng_min, lng_max),
        )
    ).scalars())

    on_path: list[Obstacle] = []
    positive_crossings: list[Obstacle] = []
    for ob in obstacles:
        d = _min_dist_to_geometry(ob.latitude, ob.longitude, geometry)
        if d <= 35.0:
            on_path.append(ob)
            obstacle_ids.append(ob.id)
            if ob.type in (POSITIVE_CROSSING,) and not ob.blocks_wheelchair:
                positive_crossings.append(ob)

    blocking_on_path = [o for o in on_path if o.blocks_wheelchair]
    for ob in blocking_on_path:
        blocking += 1
        warnings.append(_obstacle_warning(ob))

    # §4 example: crossing without kerb lowering + known kerb-lowered alternative nearby
    has_bad_crossing = any(o.type in CROSSING_BLOCK for o in blocking_on_path)
    alt_crossing = next((o for o in positive_crossings), None) or next(
        (o for o in obstacles
         if o.type == POSITIVE_CROSSING and not o.blocks_wheelchair
         and _min_dist_to_geometry(o.latitude, o.longitude, geometry) <= 120.0), None)
    if has_bad_crossing and alt_crossing is not None:
        known_positive_crossing_near_block = True
        d = _min_dist_to_geometry(alt_crossing.latitude, alt_crossing.longitude, geometry)
        warnings.append(
            "На прямом пути есть пешеходный переход без пониженного бордюра; "
            f"рядом (~{int(d)} м) есть переход с подтверждённым пониженным бордюром — "
            "рекомендуется выбрать его (данные могут быть тестовыми)."
        )
    elif has_bad_crossing:
        warnings.append(
            "На пути есть пешеходный переход без пониженного бордюра. "
            "Альтернативный переход со съездом в наших данных не подтверждён — проверьте на месте."
        )

    # sidewalk state
    bad_sidewalk = [o for o in blocking_on_path if o.type in SIDEWALK_BAD]
    if bad_sidewalk:
        warnings.append("На участках тротуара есть повреждения/препятствия (см. маркеры); проверьте проход.")

    # steps/ramps on path
    steps_on_path = [o for o in blocking_on_path if o.type in {"steps", "stairs", "stairs_without_ramp"}]
    if steps_on_path:
        warnings.append("На пути есть ступени без подтверждённого пандуса; проверьте альтернативный вход/переход.")

    # ---- entrance info ----
    entrance_warnings = _entrance_warnings(chosen, building)
    warnings.extend(entrance_warnings)

    # ---- segments ----
    segments: list[RouteSegment] = []
    if base.segments_raw:
        prev = geometry[0] if geometry else list(origin)
        for i, s in enumerate(base.segments_raw):
            to = (s.get("to_lat", prev[0]), s.get("to_lng", prev[1]))
            seg_obstacles = [o for o in on_path
                             if _min_dist_to_geometry(o.latitude, o.longitude, [list(prev), list(to)]) <= 35.0]
            seg_blocking = any(o.blocks_wheelchair for o in seg_obstacles)
            segments.append(RouteSegment(
                sequence=i,
                from_lat=prev[0], from_lng=prev[1], to_lat=to[0], to_lng=to[1],
                distance_m=float(s.get("distance_m", 0.0)),
                instruction=(s.get("name") or s.get("instruction") or None),
                has_ramp="unknown", has_steps=("true" if seg_blocking and any(o.type in {"steps", "stairs"} for o in seg_obstacles) else "unknown"),
                kerb_lowered="unknown",
                surface_ok=("false" if any(o.type in SIDEWALK_BAD for o in seg_obstacles) else "unknown"),
                crossing_type=("without_kerb_lowering" if any(o.type in CROSSING_BLOCK for o in seg_obstacles) else None),
                accessible=("false" if seg_blocking else "unknown"),
                verified=False,  # base street data not human-verified by us
                notes=None,
                obstacle_ids=[o.id for o in seg_obstacles],
            ))
            prev = list(to)
    else:
        segments.append(RouteSegment(
            sequence=0,
            from_lat=origin[0], from_lng=origin[1], to_lat=routed_dest[0], to_lng=routed_dest[1],
            distance_m=base.distance_m, instruction="Прямой путь (маршрутизатор недоступен)",
            has_ramp="unknown", has_steps="unknown", kerb_lowered="unknown", surface_ok="unknown",
            accessible="unknown", verified=False,
            obstacle_ids=obstacle_ids,
        ))

    # final segment to entrance/building
    segments.append(RouteSegment(
        sequence=len(segments),
        from_lat=geometry[-1][0] if geometry else routed_dest[0],
        from_lng=geometry[-1][1] if geometry else routed_dest[1],
        to_lat=routed_dest[0], to_lng=routed_dest[1], distance_m=0.0,
        instruction=_entrance_instruction(chosen, building),
        has_ramp=_feature_tri(chosen, "ramp"),
        has_steps=_feature_tri(chosen, "stairs"),
        kerb_lowered=_feature_tri(chosen, "kerb_lowered"),
        surface_ok="unknown",
        accessible=_acc_tri(chosen),
        verified=bool(chosen.verified) if chosen else False,
        notes=None, obstacle_ids=[],
    ))

    # ---- honest verdicts ----
    if blocking > 0:
        accessible = "false" if any(o.blocks_wheelchair for o in blocking_on_path) else "unknown"
    elif chosen is not None and chosen.accessibility_status == INACCESSIBLE:
        accessible = "false"
    elif chosen is not None and chosen.accessibility_status == ACCESSIBLE and chosen.verified and not blocking:
        accessible = "true"
    else:
        accessible = "unknown"

    # fully_verified: base path can't be verified by us + everything else verified
    fully_verified = (
        blocking == 0
        and base.base_provider == "osrm-foot"
        and all(s.verified for s in segments)
        and (chosen is None or chosen.verified)
        and not any(o.verified is False for o in on_path)
    )
    # Reality check: we never mark whole street route fully verified without human data.
    fully_verified = bool(fully_verified) and blocking == 0

    if not fully_verified:
        warnings.append(
            "Маршрут не проверен полностью. Состояние тротуаров, бордюров и переходов "
            "на участках без подтверждённых данных неизвестно — проверьте перед выездом."
        )

    # accessibility score: ESTIMATE from available data, never a guarantee
    score = 1.0
    if base.base_provider == "straight-line":
        score -= 0.2
    score -= 0.15 * min(blocking, 4)
    if not fully_verified:
        score -= 0.1
    if chosen is not None:
        if chosen.accessibility_status == INACCESSIBLE:
            score -= 0.4
        elif chosen.accessibility_status in (UNCERTAIN,):
            score -= 0.1
        if chosen.accessibility_status == ACCESSIBLE and chosen.verified:
            score += 0.05
    score = max(0.0, min(1.0, round(score, 2)))

    summary = _summary(chosen, building, blocking, fully_verified, known_positive_crossing_near_block)

    route = Route(
        user_id=user_id,
        origin_lat=origin[0], origin_lng=origin[1], origin_name=origin_name,
        destination_building_id=building.id if building else None,
        destination_name=destination_name or (building.name if building else None),
        destination_lat=routed_dest[0], destination_lng=routed_dest[1],
        chosen_entrance_id=chosen.id if chosen else None,
        profile=profile,
        accessible=accessible,
        fully_verified=fully_verified,
        accessibility_score=score,
        distance_m=base.distance_m,
        duration_s=base.duration_s,
        summary=summary,
        warnings=warnings,
        geometry=[list(p) for p in geometry],
        base_provider=base.base_provider,
        segments=segments,
    )
    db.add(route)
    db.commit()
    db.refresh(route)
    return route


def _acc_tri(e: Entrance | None) -> str:
    if e is None:
        return "unknown"
    return {"accessible": "true", "inaccessible": "false"}.get(e.accessibility_status, "unknown")


def _feature_tri(e: Entrance | None, key: str) -> str:
    if e is None:
        return "unknown"
    for f in e.features:
        if f.key == key:
            return f.value if f.value in ("true", "false", "unknown") else "unknown"
    return "unknown"


def _entrance_instruction(chosen: Entrance | None, building: Building | None) -> str | None:
    if chosen is None:
        return None
    parts = []
    if chosen.kind != "main":
        parts.append(f"Выбран альтернативный вход «{chosen.name}».")
    if chosen.instructions:
        parts.append(chosen.instructions)
    if chosen.requires_call:
        parts.append("Может потребоваться звонок охране/в службу поддержки.")
    if chosen.requires_assistance:
        parts.append("Может потребоваться помощь сотрудника для открытия двери.")
    return " ".join(parts) or None


def _entrance_warnings(chosen: Entrance | None, building: Building | None) -> list[str]:
    out: list[str] = []
    if building is None:
        return out
    if chosen is None:
        out.append("Входы здания не описаны в данных; подъезд к зданию не проверен.")
        return out
    if chosen.accessibility_status == INACCESSIBLE:
        out.append(f"Вход «{chosen.name}» помечен как недоступный.")
    elif chosen.accessibility_status == UNCERTAIN:
        out.append(f"Доступность входа «{chosen.name}» не подтверждена.")
    if not chosen.verified:
        out.append("Данные о входе не прошли человеческую проверку.")
    # alternative note
    if chosen.kind != "main":
        out.append(f"Используется альтернативный вход «{chosen.name}». {chosen.instructions or ''}".strip())
    return out


def _obstacle_warning(ob: Obstacle) -> str:
    label = {
        "steps": "ступени", "stairs": "лестница", "stairs_without_ramp": "лестница без пандуса",
        "broken_ramp": "сломанный пандус", "high_kerb": "высокий бордюр",
        "blocked_crossing": "заблокированный переход", "crossing_without_kerb_lowering": "переход без пониженного бордюра",
        "damaged_sidewalk": "повреждённый тротуар", "inaccessible_sidewalk": "недоступный тротуар",
        "blocked_sidewalk": "перекрытый тротуар", "construction_barrier": "строительные барьеры",
        "blocked_entrance": "заблокированный вход", "broken_elevator": "сломанный лифт",
        "no_handrail": "отсутствие поручня", "steep_slope": "крутой уклон",
    }.get(ob.type, ob.type)
    src = " (тестовые данные)" if ob.is_demo else ""
    ver = "" if ob.verified else " (не проверено)"
    desc = f": {ob.description}" if ob.description else ""
    return f"На маршруте: {label}{desc}{src}{ver}."


def _summary(chosen, building, blocking, fully_verified, alt_crossing) -> str:
    bits = []
    if building is not None:
        bits.append(f"До здания «{building.name}».")
    if chosen is not None:
        bits.append(f"Вход: «{chosen.name}» ({chosen.accessibility_status}).")
    if blocking:
        bits.append(f"Известных блокирующих препятствий на пути: {blocking}.")
    if alt_crossing:
        bits.append("Рекомендуется переход с пониженным бордюром.")
    if not fully_verified:
        bits.append("Маршрут не проверен полностью.")
    return " ".join(bits)
