"""Removing places and the old demonstration data without losing real user content."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .models import (
    AIAnalysis,
    AIFinding,
    AccessibilityChange,
    AccessibilityFeature,
    Building,
    Entrance,
    Inspection,
    Obstacle,
    ObstacleConfirmation,
    Organization,
    Photo,
    Report,
    Route,
    SavedPlace,
)

logger = logging.getLogger("kedergisiz.maintenance")


def delete_building(db: Session, building: Building) -> None:
    """Delete a place and its own descriptions. Photos, reports and non-demo marks are kept, detached."""
    entrance_ids = list(db.execute(select(Entrance.id).where(Entrance.building_id == building.id)).scalars())
    for model in (Photo, AIFinding, AIAnalysis, Report, Obstacle, Inspection, AccessibilityChange):
        if entrance_ids:
            db.execute(update(model).where(model.entrance_id.in_(entrance_ids)).values(entrance_id=None))
        db.execute(update(model).where(model.building_id == building.id).values(building_id=None))
    db.execute(update(Route).where(Route.destination_building_id == building.id)
               .values(destination_building_id=None, chosen_entrance_id=None))
    db.execute(delete(SavedPlace).where(SavedPlace.building_id == building.id))
    db.execute(delete(AccessibilityFeature).where(AccessibilityFeature.building_id == building.id))
    if entrance_ids:
        db.execute(delete(AccessibilityFeature).where(AccessibilityFeature.entrance_id.in_(entrance_ids)))
        db.execute(delete(Entrance).where(Entrance.id.in_(entrance_ids)))
    db.flush()
    db.expire(building)
    db.delete(building)
    db.flush()


def _backup_sqlite(db: Session) -> Path | None:
    url = db.get_bind().url
    if not url.drivername.startswith("sqlite") or not url.database or not Path(url.database).is_file():
        return None
    source = Path(url.database)
    target = source.with_name(f"{source.stem}.before-demo-removal-{datetime.now():%Y%m%d-%H%M%S}.db")
    shutil.copy2(source, target)
    return target


def purge_demo_data(db: Session) -> dict:
    """Delete rows marked is_demo. A local SQLite database is copied first."""
    buildings = list(db.execute(select(Building).where(Building.is_demo.is_(True))).scalars())
    obstacles = list(db.execute(select(Obstacle).where(Obstacle.is_demo.is_(True))).scalars())
    reports = list(db.execute(select(Report).where(Report.is_demo.is_(True))).scalars())
    if not (buildings or obstacles or reports):
        return {}
    backup = _backup_sqlite(db)
    for o in obstacles:
        db.execute(delete(ObstacleConfirmation).where(ObstacleConfirmation.obstacle_id == o.id))
        db.delete(o)
    for r in reports:
        db.delete(r)
    db.flush()
    organizations = {b.organization_id for b in buildings if b.organization_id}
    for b in buildings:
        delete_building(db, b)
    for org_id in organizations:
        if not db.execute(select(Building.id).where(Building.organization_id == org_id)).first():
            db.execute(delete(Organization).where(Organization.id == org_id))
    db.commit()
    return {"buildings": len(buildings), "obstacles": len(obstacles), "reports": len(reports),
            "backup": str(backup) if backup else None}
