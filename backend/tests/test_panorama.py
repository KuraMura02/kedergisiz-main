"""Navigator stations on synthetic data (test database only, not real geography)."""

from app.models import Obstacle, Photo, Route
from app.panorama.stations import split_polyline
from app.routing.geo import haversine_m

LAT, LNG = 44.8400, 65.5000
D = 0.001  # ~111 m north


def make_route(db, **over):
    geometry = [[LAT, LNG], [LAT + D, LNG]]
    values = dict(origin_lat=LAT, origin_lng=LNG, destination_lat=LAT + D, destination_lng=LNG,
                  profile="wheelchair", status="ok", geometry=geometry, distance_m=111.0,
                  details={"steps": [{"text": "Прямо", "distance_m": 111.0, "geometry": geometry},
                                     {"text": "Вход", "distance_m": 0.0}]})
    values.update(over)
    route = Route(**values)
    db.add(route); db.commit()
    return route


def external(db, key, north, source="panoramax", pano=True, east=0.0, status="source"):
    photo = Photo(external_source=source, external_id=key, storage_path="", element="street",
                  moderation_status=status, latitude=LAT + north * D, longitude=LNG + east * D,
                  is_pano=pano, thumb_url=f"https://example.invalid/{key}.jpg")
    db.add(photo); db.commit()
    return photo


def stations_of(client, route, **kw):
    r = client.get(f"/api/routes/{route.id}/panoramas", **kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_split_keeps_length_and_limit():
    line = [(LAT, LNG), (LAT + D, LNG), (LAT + D, LNG + D)]
    pieces = split_polyline(line, 30)
    total = sum(haversine_m(*a, *b) for a, b in zip(line, line[1:]))
    assert abs(sum(length for length, _ in pieces) - total) < 0.01
    assert all(length <= 30.01 for length, _ in pieces)
    assert pieces[0][1][0] == line[0] and pieces[-1][1][-1] == line[-1]
    assert all(a[1][-1] == b[1][0] for a, b in zip(pieces, pieces[1:]))
    assert split_polyline([(LAT, LNG), (LAT, LNG)]) == []


def test_empty_route_stays_empty(client, db_session):
    data = stations_of(client, make_route(db_session))
    assert data["available"] and len(data["stations"]) == 4
    assert {s["status"] for s in data["stations"]} == {"none"}
    assert all(s["photos"] == [] for s in data["stations"])
    assert data["coverage"]["pano_m"] == 0 and data["coverage"]["none_stations"] == 4


def test_only_permitted_nearby_pictures_are_attached(client, db_session):
    route = make_route(db_session)
    near = external(db_session, "near", 0.1)
    flat = external(db_session, "flat", 0.4, source="commons", pano=False)
    external(db_session, "far", 0.6, east=0.5)  # ~40 m aside
    external(db_session, "forbidden", 0.9, source="mapillary")  # no route guidance allowed
    external(db_session, "hidden", 0.9, status="rejected")
    db_session.add(Photo(storage_path="x.jpg", element="sidewalk", moderation_status="pending",
                         latitude=LAT + 0.9 * D, longitude=LNG))
    db_session.commit()
    data = stations_of(client, route)
    shown = [p["id"] for s in data["stations"] for p in s["photos"]]
    assert sorted(shown) == sorted([near.id, flat.id])
    assert [s["status"] for s in data["stations"]] == ["pano", "photo", "none", "none"]


def test_obstacle_belongs_to_one_station(client, db_session):
    db_session.add(Obstacle(latitude=LAT + 0.6 * D, longitude=LNG, type="high_kerb", verified=False))
    db_session.commit()
    data = stations_of(client, make_route(db_session))
    found = [(s["seq"], o["label"], o["verified"]) for s in data["stations"] for o in s["obstacles"]
             if o["type"] == "high_kerb"]
    assert found == [(2, "Высокий бордюр", False)]


def test_straight_line_is_not_walkable(client, db_session):
    data = stations_of(client, make_route(db_session, status="unavailable", details={}))
    assert not data["available"] and data["stations"] == [] and data["reason"]


def test_private_route_stays_private(client, db_session, make_user):
    owner, other = make_user("owner@example.com"), make_user("other@example.com")
    user_id = client.get("/api/auth/me", headers=owner).json()["id"]
    route = make_route(db_session, user_id=user_id)
    assert client.get(f"/api/routes/{route.id}/panoramas").status_code == 404
    assert client.get(f"/api/routes/{route.id}/panoramas", headers=other).status_code == 404
    assert stations_of(client, route, headers=owner)["available"]


def test_config_gives_no_google_key(client):
    assert "google_maps_api_key" not in client.get("/api/config").json()
