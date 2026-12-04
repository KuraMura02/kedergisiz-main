"""Catalog of obstacle / feature types: single source of truth for API, routing and UI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ObstacleType:
    label: str
    blocks_wheelchair: bool = True
    severity: str = "medium"  # high | medium | low
    ttl_days: int | None = None  # temporary obstacles expire unless re-confirmed
    affects_car: bool = False
    positive: bool = False  # helpful infrastructure, not a barrier


CATALOG: dict[str, ObstacleType] = {
    "steps": ObstacleType("Ступени", severity="high"),
    "stairs_without_ramp": ObstacleType("Лестница без пандуса", severity="high"),
    "broken_ramp": ObstacleType("Сломанный пандус", severity="high"),
    "high_kerb": ObstacleType("Высокий бордюр", severity="high"),
    "crossing_without_kerb_lowering": ObstacleType("Переход без пониженного бордюра", severity="high"),
    "blocked_crossing": ObstacleType("Заблокированный переход", severity="high", ttl_days=14),
    "damaged_sidewalk": ObstacleType("Повреждённый тротуар"),
    "inaccessible_sidewalk": ObstacleType("Непроходимый тротуар", severity="high"),
    "blocked_sidewalk": ObstacleType("Тротуар перекрыт", ttl_days=14),
    "construction_barrier": ObstacleType("Строительные работы", ttl_days=30, affects_car=True),
    "road_closed": ObstacleType("Дорога закрыта", severity="high", ttl_days=14, affects_car=True),
    "parked_car": ObstacleType("Машина перекрывает проход", ttl_days=1),
    "snow_or_ice": ObstacleType("Снег или лёд", ttl_days=3),
    "flooding": ObstacleType("Лужа / подтопление", ttl_days=3),
    "sand_or_mud": ObstacleType("Песок или грязь", ttl_days=14),
    "steep_slope": ObstacleType("Крутой уклон"),
    "narrow_passage": ObstacleType("Узкий проход"),
    "broken_elevator": ObstacleType("Сломанный лифт", severity="high", ttl_days=30),
    "blocked_entrance": ObstacleType("Заблокирован вход", severity="high", ttl_days=7),
    "other": ObstacleType("Другое препятствие", blocks_wheelchair=False, severity="low", ttl_days=30),
    "kerb_lowered_crossing": ObstacleType("Переход с пониженным бордюром", blocks_wheelchair=False,
                                          severity="low", positive=True),
    "ramp": ObstacleType("Пандус", blocks_wheelchair=False, severity="low", positive=True),
}


def label_of(kind: str) -> str:
    item = CATALOG.get(kind)
    return item.label if item else kind
