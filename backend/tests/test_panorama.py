"""Navigator stations on synthetic data (test database and graph only, not real geography)."""

import pytest

from app.imagery.sources import Commons
from app.models import AIAnalysis, AIFinding, Obstacle, Photo, Route
from app.panorama import stations as stations_module
from app.panorama.segments import group_pieces, pieces_of
from app.routing.geo import haversine_m
from app.routing.graph import build_graph

LAT, LNG = 44.8400, 65.5000
D = 0.001  # ~111 m north, ~79 m east
LAT_M, LNG_M = D / 111.2, D / 78.9  # one metre


def graph(parallel_at_m=None):
    """A long straight street north (nodes 1-2-3, side street at 2), then a turn east to 4."""
    pts = {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (200, 80), 5: (100, -50)}
    ways = [{"type": "way", "id": 10, "nodes": [1, 2, 3, 4], "tags": {"highway": "footway", "name": "Тестовая"}},
            {"type": "way", "id": 11, "nodes": [2, 5], "tags": {"highway": "residential"}}]
    if parallel_at_m is not None:
        pts.update({6: (0, parallel_at_m), 7: (100, parallel_at_m)})
        ways.append({"type": "way", "id": 12, "nodes": [6, 7], "tags": {"highway": "residential"}})
    nodes = [{"type": "node", "id": i, "lat": LAT + y * LAT_M, "lon": LNG + x * LNG_M} for i, (y, x) in pts.items()]
    return build_graph({"elements": nodes + ways})


def point(g, node):
    return list(g.nodes[node])


@pytest.fixture()
def street(monkeypatch):
    g = graph()
    monkeypatch.setattr(stations_module, "loaded_graphs", lambda: [g])
    return g


def make_route(db, g, **over):
    geometry = [point(g, n) for n in (1, 2, 3, 4)]
    values = dict(origin_lat=geometry[0][0], origin_lng=geometry[0][1], destination_lat=geometry[-1][0],
                  destination_lng=geometry[-1][1], profile="wheelchair", status="ok", geometry=geometry,
                  distance_m=280.0, details={"steps": [{"text": "Прямо", "distance_m": 280.0, "geometry": geometry},
                                                       {"text": "Вход", "distance_m": 0.0}]})
    values.update(over)
    route = Route(**values)
    db.add(route); db.commit()
    return route


def photo(db, key, north_m, east_m=2.0, heading=0.0, source="kartaview", pano=False, **over):
    values = dict(external_source=source, external_id=key, storage_path="", element="street",
                  moderation_status="source", latitude=LAT + north_m * LAT_M, longitude=LNG + east_m * LNG_M,
                  heading=heading, is_pano=pano, thumb_url=f"https://example.invalid/{key}.jpg",
                  source_url=f"https://example.invalid/page/{key}")
    values.update(over)
    item = Photo(**values)
    db.add(item); db.commit()
    return item


def finding(db, p, feature="sidewalk", review="pending", value=None):
    analysis = AIAnalysis(photo_id=p.id, result={})
    db.add(analysis); db.flush()
    db.add(AIFinding(analysis_id=analysis.id, photo_id=p.id, feature=feature, detection="detected",
                     confidence=0.8, review_status=review, confirmed_value=value))
    db.commit()


def stations_of(client, route, **kw):
    r = client.get(f"/api/routes/{route.id}/panoramas", **kw)
    assert r.status_code == 200, r.text
    return r.json()


def shown(data):
    return {p["id"]: (s["seq"], p["match"]["direction"]) for s in data["stations"] for p in s["photos"]}


def reasons(data, p):
    return " | ".join(r for s in data["stations"] for u in s["unmatched"] if u["id"] == p.id for r in u["reasons"])


def test_stations_follow_geometry_not_fixed_length(client, db_session, street):
    data = stations_of(client, make_route(db_session, street))
    got = data["stations"]
    assert [round(s["length_m"]) for s in got] == [100, 100, 80]
    assert [s["starts_at"] for s in got] == ["начало маршрута", "перекрёсток или примыкание", "поворот"]
    joined = got[0]["geometry"] + [pt for s in got[1:] for pt in s["geometry"][1:]]
    assert joined == [point(street, n) for n in (1, 2, 3, 4)]
    assert all(a["geometry"][-1] == b["geometry"][0] and a["to_m"] == b["from_m"] for a, b in zip(got, got[1:]))


def test_steps_and_instruction_steps_start_new_stations():
    g = graph()
    legs = [[point(g, 1), point(g, 2)], [point(g, 2), point(g, 3)]]
    groups = group_pieces(pieces_of(legs, [g]))
    assert [reason for reason, _ in groups] == ["начало маршрута", "новый шаг инструкции"]
    assert all(p.way_id == 10 for _, group in groups for p in group)


def test_picture_needs_position_and_direction(client, db_session, street):
    route = make_route(db_session, street)
    ahead = photo(db_session, "ahead", 30, heading=5)
    back = photo(db_session, "back", 170, heading=182)
    sideways = photo(db_session, "side", 50, heading=90)
    unknown = photo(db_session, "unknown", 60, heading=None)
    beyond = photo(db_session, "beyond", -4, heading=180)  # before the start, looking away
    aside = photo(db_session, "aside", 40, east_m=18, heading=0)
    vague = photo(db_session, "vague", 45, heading=0, position_accuracy_m=40.0)
    data = stations_of(client, route)
    assert shown(data) == {ahead.id: (0, "forward"), back.id: (1, "backward")}
    assert "смотрит в сторону" in reasons(data, sideways)
    assert "направление камеры неизвестно" in reasons(data, unknown)
    assert "за пределы участка" in reasons(data, beyond)
    assert "дальше 10 м" in reasons(data, aside)
    assert "неточны" in reasons(data, vague)
    listed = [u for s in data["stations"] for u in s["unmatched"]]
    assert listed and all("url" not in u and "thumb_url" not in u and u["distance_m"] >= 0 for u in listed)
    assert all(u["source_label"] and u["source_url"] for u in listed)
    assert data["coverage"]["unmatched_photos"] == 5 and data["coverage"]["none_stations"] == 1


def test_panorama_and_ordinary_photo_are_different(client, db_session, street):
    route = make_route(db_session, street)
    pano = photo(db_session, "pano", 30, heading=None, pano=True, source="panoramax")
    flat = photo(db_session, "flat", 130, heading=0)
    data = stations_of(client, route)
    assert shown(data) == {pano.id: (0, "360"), flat.id: (1, "forward")}
    assert [s["status"] for s in data["stations"]] == ["pano", "photo", "none"]
    assert data["coverage"]["pano_stations"] == 1 and data["coverage"]["photo_stations"] == 1


def test_parallel_way_makes_a_picture_ambiguous(client, db_session, monkeypatch):
    g = graph(parallel_at_m=5)
    monkeypatch.setattr(stations_module, "loaded_graphs", lambda: [g])
    p = photo(db_session, "between", 30, east_m=3, heading=0)
    data = stations_of(client, make_route(db_session, g))
    assert shown(data) == {} and "другая линия" in reasons(data, p)


def test_without_street_data_nothing_is_attached(client, db_session, monkeypatch):
    g = graph()
    route = make_route(db_session, g)
    p = photo(db_session, "p", 30)
    monkeypatch.setattr(stations_module, "loaded_graphs", lambda: [])
    data = stations_of(client, route)
    assert shown(data) == {} and "не сопоставлен" in reasons(data, p)


def test_non_survey_picture_needs_evidence_of_the_way(client, db_session, street):
    route = make_route(db_session, street)
    bare = photo(db_session, "bare", 30, source="commons")
    seen = photo(db_session, "seen", 130, source="commons")
    refuted = photo(db_session, "refuted", 60, source="commons")
    finding(db_session, seen)
    finding(db_session, refuted, review="rejected")
    data = stations_of(client, route)
    assert list(shown(data)) == [seen.id]
    assert "не уличная съёмка" in reasons(data, bare) and "не уличная съёмка" in reasons(data, refuted)
    item = data["stations"][1]["photos"][0]
    assert item["external"]["page_url"].endswith("/seen") and item["match"]["human_checked"] is False
    found = item["analysis"]["findings"]
    assert found and all(f["photo_id"] == seen.id and f["review_status"] == "pending" for f in found)


def test_forbidden_hidden_and_unmoderated_never_appear(client, db_session, street):
    route = make_route(db_session, street)
    photo(db_session, "mly", 30, source="mapillary")
    photo(db_session, "hidden", 40, moderation_status="rejected")
    db_session.add(Photo(storage_path="x.jpg", element="sidewalk", moderation_status="pending",
                         latitude=LAT + 50 * LAT_M, longitude=LNG))
    db_session.commit()
    data = stations_of(client, route)
    assert shown(data) == {} and not any(s["unmatched"] for s in data["stations"])


def test_unverified_mark_is_not_confirmed(client, db_session, street):
    for north, verified, demo in ((20, False, False), (120, True, False), (180, True, True)):
        db_session.add(Obstacle(latitude=LAT + north * LAT_M, longitude=LNG, type="high_kerb",
                                verified=verified, is_demo=demo, confirm_count=3))
    db_session.commit()
    data = stations_of(client, make_route(db_session, street))
    marks = sorted((round(o["latitude"], 5), o["state"], o["verified"]) for s in data["stations"]
                   for o in s["obstacles"] if o["type"] == "high_kerb")
    assert [m[1:] for m in marks] == [("unverified", False), ("verified", True), ("demo", False)]


def test_straight_line_is_not_walkable(client, db_session, street):
    data = stations_of(client, make_route(db_session, street, status="unavailable", details={}))
    assert not data["available"] and data["stations"] == [] and data["reason"]


def test_private_route_stays_private(client, db_session, street, make_user):
    owner, other = make_user("owner@example.com"), make_user("other@example.com")
    user_id = client.get("/api/auth/me", headers=owner).json()["id"]
    route = make_route(db_session, street, user_id=user_id)
    assert client.get(f"/api/routes/{route.id}/panoramas").status_code == 404
    assert client.get(f"/api/routes/{route.id}/panoramas", headers=other).status_code == 404
    assert stations_of(client, route, headers=owner)["available"]


def test_camera_direction_is_read_only_from_true_north():
    def parse(**meta):
        page = {"imageinfo": [{"mime": "image/jpeg", "thumburl": "u", "descriptionurl": "d",
                               "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}},
                               "commonmetadata": [{"name": k, "value": v} for k, v in meta.items()]}]}
        point_ = {"pageid": 1, "lat": LAT, "lon": LNG, "title": "File:x.jpg"}
        return Commons.parse(Commons.__new__(Commons), point_, page).heading

    assert parse(GPSImgDirection="185206/5781", GPSImgDirectionRef="T") == pytest.approx(32.04, abs=0.01)
    assert parse(GPSImgDirection="90", GPSImgDirectionRef="M") is None
    assert parse(GPSImgDirection="1/0", GPSImgDirectionRef="T") is None
    assert parse() is None


def test_config_gives_no_google_key(client):
    assert "google_maps_api_key" not in client.get("/api/config").json()


def test_zero_accuracy_means_not_reported(client, db_session, street):
    route = make_route(db_session, street)
    p = photo(db_session, "zero", 30, heading=0, position_accuracy_m=0.0)
    item = stations_of(client, route)["stations"][0]["photos"][0]
    assert item["id"] == p.id and item["match"]["accuracy_m"] is None and item["external"]["position_accuracy_m"] is None
