"""Visible accessibility features the AI may report for a photo, and how a human-confirmed
finding maps onto an entrance feature or a street obstacle.

Keys must match `FINDING_FEATURES` in the Inclusive Hub Maps service.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    label: str
    positive: bool = False  # helpful infrastructure rather than a barrier
    entrance_key: str | None = None  # AccessibilityFeature.key when confirmed at an entrance
    obstacle_type: str | None = None  # obstacle_catalog type when confirmed present on a path


FEATURES: dict[str, Feature] = {
    "steps": Feature("Ступени", entrance_key="stairs", obstacle_type="steps"),
    "ramp": Feature("Пандус", positive=True, entrance_key="ramp", obstacle_type="ramp"),
    "handrails": Feature("Поручни", positive=True, entrance_key="handrails"),
    "high_kerb": Feature("Высокий бордюр без понижения", entrance_key="high_kerb", obstacle_type="high_kerb"),
    "kerb_lowering": Feature("Понижение бордюра", positive=True, entrance_key="kerb_lowered",
                             obstacle_type="kerb_lowered_crossing"),
    "sidewalk_damage": Feature("Повреждения тротуара", obstacle_type="damaged_sidewalk"),
    "path_obstacle": Feature("Препятствие на пути", entrance_key="entrance_obstructed",
                             obstacle_type="blocked_sidewalk"),
    "narrow_passage": Feature("Узкий проход", entrance_key="narrow_passage", obstacle_type="narrow_passage"),
    "high_threshold": Feature("Высокий порог", entrance_key="high_threshold", obstacle_type="other"),
    "crossing": Feature("Пешеходный переход", positive=True),
    "tactile_paving": Feature("Тактильная плитка", positive=True, entrance_key="tactile_paving"),
    "sidewalk": Feature("Тротуар", positive=True),
    "entrance": Feature("Вход в здание", positive=True),
}

# What the photo shows. Path elements may become obstacles that routes avoid;
# entrance elements describe an entrance and never block the street outside it.
ELEMENTS: dict[str, str] = {
    "entrance": "Вход",
    "ramp": "Пандус",
    "sidewalk": "Тротуар",
    "crossing": "Переход",
    "interior": "Помещение",
    "street": "Снимок улицы",
    "other": "Другое",
}
PATH_ELEMENTS = {"sidewalk", "crossing", "street"}
# On a general street picture only these say something about the way itself.
STREET_WARNING_FEATURES = {"high_kerb", "sidewalk_damage", "path_obstacle", "narrow_passage"}

DETECTIONS = ("detected", "not_detected", "unknown")
DETECTION_LABELS = {"detected": "Обнаружено", "not_detected": "На фото не видно", "unknown": "Неизвестно"}
