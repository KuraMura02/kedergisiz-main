"""Seed DEMONSTRATION data for Kyzylorda (§15).

EVERYTHING here is synthetic test data: is_demo=true, verified=false,
source='тестовые демонстрационные данные'. NO real phone numbers, NO invented
official contacts, NO invented verified accessibility. Real confirmation must
come from users / organizations / admin review.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    INACCESSIBLE,
    PARTIALLY_ACCESSIBLE,
    UNCERTAIN,
    ACCESSIBLE,
    AccessibilityFeature,
    Building,
    Entrance,
    Obstacle,
    Organization,
)

DEMO_SOURCE = "тестовые демонстрационные данные"
CENTER = (44.8427, 65.5036)  # Kyzylorda
# Earlier versions used 45.8801, 63.8717 (~170 km away). Demo rows are shifted by this offset.
_OLD_CENTER = (45.8801, 63.8717)


def _at(lat: float, lng: float) -> tuple[float, float]:
    return (round(lat - _OLD_CENTER[0] + CENTER[0], 6), round(lng - _OLD_CENTER[1] + CENTER[1], 6))


def relocate_old_demo_data(db: Session) -> int:
    """Move previously seeded *demo* rows to the real city. Real data is never touched."""
    moved = 0
    demo_buildings = db.execute(select(Building).where(Building.is_demo.is_(True), Building.latitude > 45.5,
                                                       Building.longitude < 64.5)).scalars().all()
    rows = list(demo_buildings)
    for b in demo_buildings:
        rows += db.execute(select(Entrance).where(Entrance.building_id == b.id, Entrance.latitude > 45.5,
                                                  Entrance.longitude < 64.5)).scalars().all()
    rows += db.execute(select(Obstacle).where(Obstacle.is_demo.is_(True), Obstacle.latitude > 45.5,
                                              Obstacle.longitude < 64.5)).scalars().all()
    for row in rows:
        row.latitude, row.longitude = _at(row.latitude, row.longitude)
        moved += 1
    db.commit()
    return moved


def seed_demo_data(db: Session) -> None:
    if db.execute(select(Building).limit(1)).first():
        return  # already seeded

    org = Organization(
        name="Демо-организация (тестовые данные)",
        contact_phone=None, contact_email=None, website=None, address=None,
        is_verified=False,
    )
    db.add(org)
    db.flush()

    def building(name, lat, lng, status, category, address, **kw):
        b = Building(
            organization_id=org.id, name=name, address=address, latitude=lat, longitude=lng,
            category=category, accessibility_status=status, verified=False,
            verification_source=DEMO_SOURCE, last_checked_at=datetime.now(timezone.utc),
            is_demo=True, contact_phone=None, **kw,
        )
        db.add(b); db.flush()
        return b

    def entrance(b, name, kind, lat, lng, status, instructions=None, requires_call=False,
                 requires_assistance=False, features=()):
        e = Entrance(building_id=b.id, name=name, kind=kind, latitude=lat, longitude=lng,
                     accessibility_status=status, verified=False, instructions=instructions,
                     requires_call=requires_call, requires_assistance=requires_assistance)
        db.add(e); db.flush()
        for key, value, note in features:
            db.add(AccessibilityFeature(entrance_id=e.id, building_id=b.id, key=key, value=value,
                                        note=note, source=DEMO_SOURCE, verified=False))
        return e

    # --- 1. Clinic (§4 scenario): inaccessible main + accessible alternative ---
    clinic = building("Демо-поликлиника (тест)", 44.8458, 65.5084, PARTIALLY_ACCESSIBLE,
                      "healthcare", "Кызылорда, демо-адрес 1")
    entrance(clinic, "Главный вход", "main", 44.8458, 65.5084, INACCESSIBLE,
             instructions="Лестница без видимого пандуса.", features=(
                 ("stairs", "true", "лестница"), ("ramp", "false", None),
                 ("handrails", "unknown", None), ("high_threshold", "unknown", None)))
    entrance(clinic, "Боковой вход с пандусом", "alternative", 44.8456, 65.5088, ACCESSIBLE,
             instructions="Подойдите к боковому входу со стороны двора. Пандус. "
                          "Для открытия двери может потребоваться помощь сотрудника.",
             requires_call=True, requires_assistance=True, features=(
                 ("ramp", "true", "пандус"), ("stairs", "false", None),
                 ("kerb_lowered", "unknown", None), ("handrails", "unknown", None)))
    db.add(Obstacle(building_id=clinic.id, latitude=44.8458, longitude=65.5084, type="stairs_without_ramp",
                    severity="high", description="Тестовые данные: лестница без пандуса у главного входа.",
                    blocks_wheelchair=True, verified=False, source=DEMO_SOURCE, is_demo=True))

    # --- 2. Culture center / hall ---
    b2 = building("Демо-дворец культуры (тест)", 44.8417, 65.5017, PARTIALLY_ACCESSIBLE,
                  "culture", "Кызылорда, демо-адрес 2")
    entrance(b2, "Главный вход", "main", 44.8417, 65.5017, PARTIALLY_ACCESSIBLE,
             features=(("ramp", "true", "пандус"), ("stairs", "true", "входные ступени обходимы пандусом"),
                       ("handrails", "unknown", None), ("high_threshold", "unknown", None)))

    # --- 3. University ---
    b3 = building("Демо-университет (тест)", 44.8374, 65.5129, UNCERTAIN,
                  "education", "Кызылорда, демо-адрес 3")
    entrance(b3, "Главный вход", "main", 44.8374, 65.5129, UNCERTAIN, features=())

    # --- 4. Shop ---
    b4 = building("Демо-магазин (тест)", 44.8451, 65.5041, ACCESSIBLE,
                  "retail", "Кызылорда, демо-адрес 4")
    entrance(b4, "Вход", "main", 44.8451, 65.5041, ACCESSIBLE, features=(
        ("ramp", "true", None), ("stairs", "false", None), ("kerb_lowered", "unknown", None),
        ("high_threshold", "unknown", None), ("handrails", "unknown", None)))

    # --- 5. Unknown object ---
    b5 = building("Демо-объект без данных (тест)", 44.8389, 65.5063, UNCERTAIN,
                  "other", "Кызылорда, демо-адрес 5")
    entrance(b5, "Вход (данные отсутствуют)", "main", 44.8389, 65.5063, UNCERTAIN, features=())

    # --- §4 crossing scenario near clinic: blocking + kerb-lowered alternative ---
    db.add(Obstacle(latitude=44.8452, longitude=65.5078, type="crossing_without_kerb_lowering",
                    severity="high", description="Тестовые данные: переход без пониженного бордюра.",
                    blocks_wheelchair=True, verified=False, source=DEMO_SOURCE, is_demo=True))
    db.add(Obstacle(latitude=44.845, longitude=65.5082, type="kerb_lowered_crossing",
                    severity="low", description="Тестовые данные: переход с подтверждённым пониженным бордюром.",
                    blocks_wheelchair=False, verified=False, source=DEMO_SOURCE, is_demo=True))
    db.add(Obstacle(latitude=44.8444, longitude=65.5055, type="damaged_sidewalk",
                    severity="medium", description="Тестовые данные: повреждённый тротуар.",
                    blocks_wheelchair=True, verified=False, source=DEMO_SOURCE, is_demo=True))

    db.commit()
