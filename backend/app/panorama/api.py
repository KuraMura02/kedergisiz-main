"""HTTP API of the panorama navigator."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Route, User
from ..security import get_optional_user
from .stations import route_stations

router = APIRouter(tags=["panorama"])


@router.get("/api/routes/{route_id}/panoramas")
def panoramas(route_id: str, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    route = db.get(Route, route_id)
    # The same rule as for reading the route itself: private routes stay private.
    if route is None or (route.user_id and not (user and (user.role == "admin" or user.id == route.user_id))):
        raise HTTPException(status_code=404, detail="Маршрут не найден.")
    return route_stations(db, route, user)
