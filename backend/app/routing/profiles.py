"""Mobility profiles: what is usable, how fast, what blocks, what is merely unpleasant.

Three outcomes per way / node:
- unusable: physically or legally not part of this network (never routed);
- blocker: impassable for this profile (only used in the explicit "relaxed" search);
- penalty: passable but avoided when a better option exists.
Missing tags are never read as "accessible": they add a mild penalty and stay `known=False`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..obstacle_catalog import CATALOG, label_of

PROFILES = ("car", "foot", "wheelchair", "reduced_mobility")

WALK_SPEED = {"foot": 1.33, "wheelchair": 0.97, "reduced_mobility": 0.83}  # m/s

PED_HIGHWAYS = {
    "footway", "path", "pedestrian", "steps", "living_street", "residential", "service", "unclassified",
    "tertiary", "tertiary_link", "secondary", "secondary_link", "primary", "primary_link", "trunk",
    "trunk_link", "track", "road", "cycleway", "corridor",
}
CAR_SPEED_KMH = {
    "motorway": 100, "motorway_link": 60, "trunk": 70, "trunk_link": 40, "primary": 55, "primary_link": 35,
    "secondary": 50, "secondary_link": 35, "tertiary": 45, "tertiary_link": 30, "unclassified": 35,
    "residential": 30, "living_street": 10, "service": 15, "road": 25, "track": 12,
}
SIDEWALK_YES = {"both", "left", "right", "yes", "separate"}
SURFACE_PENALTY = {
    "compacted": 1.5, "fine_gravel": 1.8, "paving_stones": 1.0, "sett": 2.0, "cobblestone": 2.5,
    "unhewn_cobblestone": 3.5, "gravel": 3.0, "pebblestone": 3.5, "unpaved": 2.5, "ground": 2.5,
    "dirt": 2.5, "earth": 2.5, "grass": 4.0, "wood": 1.2, "metal": 1.2,
}
BAD_SMOOTHNESS = {"very_bad", "horrible", "very_horrible", "impassable"}
HARD_BARRIERS = {"wall", "fence", "stile", "turnstile", "kissing_gate", "hedge"}

BLOCKER_LABELS = {
    "steps": "лестница без пандуса для коляски",
    "wheelchair_no": "отмечено в OSM как недоступно для коляски",
    "raised_kerb": "высокий бордюр (OSM)",
    "barrier": "физическое ограждение",
    "surface": "непроходимое покрытие",
    "incline": "слишком крутой уклон",
    "major_road": "крупная дорога без тротуара",
}


@dataclass
class Assessment:
    usable: bool = True
    blockers: list[str] = field(default_factory=list)
    penalty: float = 1.0  # multiplier on travel time, always >= 1
    extra_s: float = 0.0  # additive cost used for choosing the path
    delay_s: float = 0.0  # real added time
    speed: float = 1.0
    known: bool = False  # do we actually know something about passability here?


def _incline(value: str | None) -> float | None:
    if not value:
        return None
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*%\s*", value)
    return abs(float(match.group(1))) if match else None


def car_direction_allowed(tags: dict, forward: bool) -> bool:
    oneway = tags.get("oneway")
    if oneway == "-1":
        return not forward
    if oneway in ("yes", "true", "1") or tags.get("junction") == "roundabout" or tags.get("highway") == "motorway":
        return forward or oneway == "no"
    return True


def usable_for(profile: str, tags: dict) -> bool:
    highway = tags.get("highway")
    access = tags.get("access")
    if profile == "car":
        if highway not in CAR_SPEED_KMH:
            return False
        vehicle = tags.get("motor_vehicle") or tags.get("motorcar") or tags.get("vehicle")
        if vehicle == "no" or (access == "no" and vehicle not in ("yes", "destination", "permissive")):
            return False
        return True
    if highway not in PED_HIGHWAYS:
        return False
    foot = tags.get("foot")
    if foot == "no":
        return False
    return not (access in ("no", "private") and foot not in ("yes", "permissive", "designated"))


def assess_way(profile: str, tags: dict) -> Assessment:
    if not usable_for(profile, tags):
        return Assessment(usable=False)
    highway = tags["highway"]
    if profile == "car":
        kmh = CAR_SPEED_KMH[highway]
        maxspeed = tags.get("maxspeed", "")
        if maxspeed.isdigit():
            kmh = min(kmh, int(maxspeed)) or kmh
        result = Assessment(speed=kmh / 3.6, known=True)
        if tags.get("access") in ("private", "destination"):
            result.penalty = 5.0
        if highway == "track":
            result.penalty *= 1.5
        return result

    surface = tags.get("surface")
    wheelchair = tags.get("wheelchair")
    result = Assessment(speed=WALK_SPEED[profile], known=bool(surface or wheelchair))
    sidewalk = tags.get("sidewalk") in SIDEWALK_YES or tags.get("sidewalk:both") == "yes"

    if profile == "foot":
        if highway == "steps":
            result.penalty = 1.4
        elif highway in ("trunk", "trunk_link", "primary", "primary_link") and not sidewalk:
            result.penalty = 2.0
        elif highway in ("secondary", "secondary_link") and not sidewalk:
            result.penalty = 1.4
        return result

    chair = profile == "wheelchair"

    def block(code: str, soft: float) -> None:
        if chair:
            result.blockers.append(code)
        else:
            result.penalty *= soft

    if highway == "steps" and not (chair and tags.get("ramp:wheelchair") == "yes"):
        block("steps", 6.0)
    if wheelchair == "no":
        block("wheelchair_no", 3.0)
    elif wheelchair == "limited":
        result.penalty *= 2.0 if chair else 1.2

    if surface in ("sand", "mud"):
        block("surface", 3.0)
    elif surface in SURFACE_PENALTY:
        factor = SURFACE_PENALTY[surface]
        result.penalty *= factor if chair else 1 + (factor - 1) * 0.4
    elif not surface and wheelchair != "yes":
        result.penalty *= 1.25  # unknown surface

    smoothness = tags.get("smoothness")
    if smoothness in BAD_SMOOTHNESS:
        block("surface", 3.0)
    elif smoothness == "bad":
        result.penalty *= 2.5 if chair else 1.5

    incline = _incline(tags.get("incline"))
    if incline is not None:
        if incline > 10:
            block("incline", 2.5)
        elif incline > 6:
            result.penalty *= 2.5 if chair else 1.5

    if not sidewalk:
        if highway in ("trunk", "trunk_link"):
            block("major_road", 4.0)
        elif highway in ("primary", "primary_link"):
            result.penalty *= 4.0 if chair else 2.0
        elif highway in ("secondary", "secondary_link"):
            result.penalty *= 3.0 if chair else 1.7
        elif highway in ("tertiary", "tertiary_link"):
            result.penalty *= 1.8 if chair else 1.3
        elif highway in ("residential", "unclassified", "service", "road"):
            result.penalty *= 1.3 if chair else 1.1
        elif highway == "track":
            result.penalty *= 2.5 if chair else 1.6
        elif highway == "path" and not surface:
            result.penalty *= 1.5
    return result


def assess_node(profile: str, tags: dict) -> Assessment:
    result = Assessment()
    if not tags:
        return result
    barrier = tags.get("barrier")
    if profile == "car":
        if barrier in ("bollard", "block", "cycle_barrier", "wall", "fence") and tags.get("motor_vehicle") != "yes":
            result.usable = False
        return result
    if tags.get("foot") == "no":
        result.usable = False
        return result
    if barrier in HARD_BARRIERS:
        if profile == "foot":
            result.usable = barrier in ("stile", "turnstile", "kissing_gate")
        else:
            result.blockers.append("barrier")
    if profile == "foot":
        return result
    kerb = tags.get("kerb")
    chair = profile == "wheelchair"
    if tags.get("wheelchair") == "no":
        if chair:
            result.blockers.append("wheelchair_no")
        else:
            result.extra_s += 60
    if kerb == "raised":
        if chair:
            result.blockers.append("raised_kerb")
        else:
            result.extra_s += 60
    elif kerb in ("lowered", "flush", "no"):
        result.known = True
    elif tags.get("highway") == "crossing":
        result.extra_s += 20 if chair else 10  # kerb state unknown
    if tags.get("highway") == "crossing":
        result.delay_s += 10
    return result


@dataclass
class ObstacleInfo:
    id: str
    latitude: float
    longitude: float
    type: str
    blocks_wheelchair: bool
    verified: bool
    is_demo: bool = False
    confirm_count: int = 0
    gone_count: int = 0
    description: str | None = None

    @property
    def trusted(self) -> bool:
        return self.verified and not self.is_demo

    def warning(self) -> str:
        flags = []
        if self.is_demo:
            flags.append("тестовые данные")
        if not self.verified:
            flags.append("не проверено")
            if self.confirm_count:
                flags.append(f"подтверждений пользователей: {self.confirm_count}")
        suffix = f" ({', '.join(flags)})" if flags else ""
        desc = f": {self.description}" if self.description else ""
        return f"На маршруте: {label_of(self.type).lower()}{desc}{suffix}."


def is_barrier_for(profile: str, ob: ObstacleInfo) -> bool:
    """Is this obstacle something the traveller must be told about as a barrier?"""
    kind = CATALOG.get(ob.type)
    if kind and kind.positive:
        return False
    if profile == "car":
        return bool(kind and kind.affects_car)
    if profile == "foot":
        return ob.type in ("road_closed", "construction_barrier", "blocked_sidewalk")
    return ob.blocks_wheelchair


def obstacle_cost(profile: str, ob: ObstacleInfo, strict: bool) -> tuple[bool, float]:
    """Returns (hard_block, additive_cost_seconds)."""
    kind = CATALOG.get(ob.type)
    if kind and kind.positive:
        return False, 0.0
    if not is_barrier_for(profile, ob):
        return False, 30.0 if profile in ("wheelchair", "reduced_mobility") else 0.0
    if ob.trusted:
        if profile == "reduced_mobility" and ob.type != "road_closed":
            return False, 900.0
        return True, 0.0
    if strict and profile in ("wheelchair", "reduced_mobility"):
        return True, 0.0
    cost = 600.0
    if ob.confirm_count >= 2 and ob.confirm_count > ob.gone_count:
        cost = 1500.0
    elif ob.gone_count >= 2 and ob.gone_count > ob.confirm_count:
        cost = 60.0
    return False, cost if profile != "reduced_mobility" else cost / 2
