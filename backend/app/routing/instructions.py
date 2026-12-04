"""Turn-by-turn text in Russian. The text list is the accessible equivalent of the map line."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..obstacle_catalog import label_of
from .engine import Path, Traversal
from .geo import bearing_deg
from .profiles import BLOCKER_LABELS

KIND_RU = {
    "footway": "пешеходной дорожке", "path": "тропе", "pedestrian": "пешеходной зоне", "steps": "лестнице",
    "living_street": "жилой зоне", "residential": "улице без названия", "service": "проезду",
    "track": "грунтовой дороге", "cycleway": "велодорожке", "corridor": "переходу внутри здания",
}
COMPASS = ["север", "северо-восток", "восток", "юго-восток", "юг", "юго-запад", "запад", "северо-запад"]


@dataclass
class Step:
    name: str
    traversals: list[Traversal] = field(default_factory=list)
    text: str = ""

    @property
    def distance_m(self) -> float:
        return sum(t.length for t in self.traversals)


def _way_name(t: Traversal) -> str:
    if t.tags.get("highway") == "steps":
        return "по лестнице"
    if t.tags.get("footway") == "crossing":
        return "по пешеходному переходу"
    name = t.tags.get("name:ru") or t.tags.get("name")
    if name:
        return f"по «{name}»"
    return "по " + KIND_RU.get(t.tags.get("highway", ""), "дороге без названия")


def _turn(delta: float) -> str:
    delta = (delta + 540) % 360 - 180
    if abs(delta) < 30:
        return "Продолжайте прямо"
    side = "направо" if delta > 0 else "налево"
    if abs(delta) < 60:
        return f"Плавно поверните {side}"
    if abs(delta) > 150:
        return "Развернитесь"
    return f"Поверните {side}"


def _barrier_texts(step: Step, profile: str) -> list[str]:
    codes, obstacles = [], {}
    for t in step.traversals:
        for code in t.blockers:
            if not code.startswith("obstacle:") and code not in codes:
                codes.append(code)
        for ob in t.obstacles:
            obstacles[ob.id] = ob
    notes = [f"барьер: {BLOCKER_LABELS.get(c, c)}" for c in codes]
    for ob in obstacles.values():
        label = label_of(ob.type).lower()
        notes.append(label + ("" if ob.verified and not ob.is_demo else " (не проверено)"))
    if profile in ("wheelchair", "reduced_mobility"):
        crossings = [t for t in step.traversals if t.crossing]
        if crossings and not any(t.kerb in ("lowered", "flush", "no") for t in crossings):
            notes.append("переход: состояние бордюра неизвестно")
    return notes


def build_steps(path: Path, profile: str) -> list[Step]:
    steps: list[Step] = []
    for t in path.traversals:
        name = _way_name(t)
        if steps and steps[-1].name == name:
            steps[-1].traversals.append(t)
        else:
            steps.append(Step(name=name, traversals=[t]))
    previous: Step | None = None
    for step in steps:
        first = step.traversals[0]
        heading = bearing_deg(*first.coords)
        if previous is None:
            lead = f"Начните движение на {COMPASS[int((heading + 22.5) // 45) % 8]}"
        else:
            lead = _turn(heading - bearing_deg(*previous.traversals[-1].coords))
        text = f"{lead} {step.name}, {max(1, round(step.distance_m))} м."
        notes = _barrier_texts(step, profile)
        if notes:
            text += " Внимание — " + "; ".join(notes) + "."
        step.text = text
        previous = step
    return steps
