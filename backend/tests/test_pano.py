"""Panoramas: upload, stitching, projections, walking a route, detours. All pictures here are
synthetic and exist only inside the tests."""

import io

import pytest
from PIL import Image

from app.models import AIFinding, Obstacle, Photo
from app.panorama import projection, stitch
from app.panorama import stations as stations_module
from app.routing import service as routing_service
from app.routing.engine import find_path
from app.routing.graph import build_graph

from .test_panorama import LAT, LAT_M, LNG, LNG_M, graph, make_route, photo, point, stations_of

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")


@pytest.fixture()
def street(monkeypatch):
    g = graph()
    monkeypatch.setattr(stations_module, "loaded_graphs", lambda: [g])
    return g


def textured_sphere(width=2048):
    """A synthetic equirectangular scene with plenty of unique detail."""
    rng = np.random.default_rng(7)
    image = cv2.resize(rng.integers(0, 255, (128, 256, 3), np.uint8), (width, width // 2),
                       interpolation=cv2.INTER_CUBIC)
    for _ in range(1500):
        x, y = int(rng.integers(0, width)), int(rng.integers(width // 8, width * 3 // 8))
        color = tuple(int(c) for c in rng.integers(0, 255, 3))
        cv2.circle(image, (x, y), int(rng.integers(3, 14)), color, -1)
        cv2.putText(image, str(int(rng.integers(0, 999))), (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)
    return image


def jpeg(array) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(array).save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def turn(sphere, yaws, fov=65):
    return [projection.perspective(sphere, yaw, 0, fov=fov, size=900)[0] for yaw in yaws]


def form(north_m=30, **over):
    data = dict(mode="equirect", latitude=str(LAT + north_m * LAT_M), longitude=str(LNG + 2 * LNG_M),
                position_confirmed="true", rights_confirmed="true", privacy_confirmed="true", heading="0")
    data.update(over)
    return data


def upload(client, headers, files, **over):
    return client.post("/api/panoramas", headers=headers, data=form(**over),
                       files=[("files", (name, data, "application/octet-stream")) for name, data in files])


def test_upload_needs_confirmations_and_a_real_sphere(client, make_user):
    user = make_user("p@example.com")
    ok = jpeg(np.full((1100, 2200, 3), 90, np.uint8))
    for field in ("position_confirmed", "rights_confirmed", "privacy_confirmed"):
        assert upload(client, user, [("a.jpg", ok)], **{field: "false"}).status_code == 422
    flat = jpeg(np.full((1500, 2000, 3), 90, np.uint8))
    r = upload(client, user, [("a.jpg", flat)])
    assert r.status_code == 415 and "2:1" in r.json()["detail"]
    assert client.post("/api/panoramas", data=form(), files=[("files", ("a.jpg", ok))]).status_code == 401


def test_own_panorama_joins_the_route_only_after_approval(client, db_session, street, make_user):
    user, admin = make_user("p@example.com"), make_user("a@example.com", admin=True)
    r = upload(client, user, [("a.jpg", jpeg(np.full((2250, 4500, 3), 90, np.uint8)))])
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["pano"]["full"] and item["pano"]["method"] == "camera360" and item["moderation_status"] == "pending"
    stored = Image.open(db_session.get(Photo, item["id"]).storage_path)
    assert stored.size == (4096, 2048) and not stored.getexif()
    assert client.get(f"/api/panoramas/{item['id']}").status_code == 404  # others do not see it yet
    route = make_route(db_session, street)
    assert stations_of(client, route)["coverage"]["panorama_points"] == 0
    assert client.post(f"/api/admin/photos/{item['id']}/moderate", headers=admin,
                       json={"decision": "approved"}).status_code == 200
    db_session.add(Obstacle(latitude=LAT + 45 * LAT_M, longitude=LNG, type="high_kerb"))
    db_session.commit()
    data = stations_of(client, route)
    walk = data["walk"]
    assert [p["type"] for p in walk] == ["pano", "gap", "gap"] and data["coverage"]["panorama_points"] == 1
    first = walk[0]
    assert first["photo"]["id"] == item["id"] and first["url"].endswith("/file") and first["view"]["north"] == 0
    mark = first["hotspots"][0]
    assert mark["state"] == "unverified" and 340 < mark["bearing"] or mark["bearing"] < 20
    assert all(s["access"] for s in data["stations"])
    # changing the direction by the author sends it back to moderation
    r = client.patch(f"/api/panoramas/{item['id']}", headers=user, json={"heading": 90})
    assert r.status_code == 200 and r.json()["moderation_status"] == "pending"


def test_walk_orders_points_and_never_repeats_a_picture(client, db_session, street):
    route = make_route(db_session, street)
    ids = [photo(db_session, f"p{north}", north, heading=0, pano=True, source="panoramax",
                 image_url=f"https://example.invalid/{north}.jpg").id for north in (70, 20, 22, 150)]
    walk = stations_of(client, route)["walk"]
    shown = [p["photo"]["id"] for p in walk if p["type"] == "pano"]
    assert shown == [ids[1], ids[0], ids[3]]  # by distance along the route; the 2 m neighbour is skipped
    assert [p["at_m"] for p in walk] == sorted(p["at_m"] for p in walk)


def test_projection_looks_in_the_stated_direction():
    sphere = np.zeros((512, 1024, 3), np.uint8)
    sphere[:, 740:800] = (255, 0, 0)  # centred 90° right of the middle
    right, covered = projection.perspective(sphere, 90, 0, size=101)
    ahead, _ = projection.perspective(sphere, 0, 0, size=101)
    assert covered == 1 and right[50, 50, 0] > 200 and ahead[50, 50, 0] < 50
    views = projection.split(jpeg(sphere), {"haov": 360, "vaov": 180, "voffset": 0})
    assert [v["yaw"] for v, _ in views] == [0, 90, 180, -90]
    partial = projection.split(jpeg(sphere), {"haov": 150, "vaov": 60, "voffset": 0})
    assert [v["yaw"] for v, _ in partial] == [-37.5, 37.5]


def test_stitching_measures_the_real_coverage():
    sphere = textured_sphere()
    full = stitch.stitch(turn(sphere, range(0, 360, 30)))
    assert full.haov == 360 and full.used == 12 and 40 < full.vaov < 80 and abs(full.voffset) < 8
    half = stitch.stitch(turn(sphere, range(0, 150, 30)))
    assert 150 < half.haov < 215
    with pytest.raises(stitch.StitchError):
        stitch.stitch([np.zeros((600, 800, 3), np.uint8)] * 4)
    with pytest.raises(stitch.StitchError):
        stitch.stitch(turn(sphere, [0, 30]))


def test_frames_that_match_very_well_are_not_dropped():
    sphere = textured_sphere()
    frames = turn(sphere, range(0, 360, 36), fov=75)  # exact rotations: OpenCV used to discard most
    result = stitch.stitch(frames)
    assert result.used == 10 and result.haov == 360


def test_a_camera_that_hardly_turned_is_not_a_panorama():
    sphere = textured_sphere()
    with pytest.raises(stitch.StitchError):
        stitch.stitch(turn(sphere, [0, 2, 4], fov=20))


def test_video_of_a_turning_camera_becomes_a_panorama(tmp_path):
    sphere = textured_sphere()
    path = str(tmp_path / "turn.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 15, (640, 640))
    for yaw in range(0, 180, 2):
        writer.write(projection.perspective(sphere, yaw, 0, fov=65, size=640)[0])
    writer.release()
    result = stitch.stitch(stitch.video_frames(path))
    assert 200 < result.haov < 290
    still = str(tmp_path / "still.avi")
    writer = cv2.VideoWriter(still, cv2.VideoWriter_fourcc(*"MJPG"), 15, (640, 640))
    for _ in range(60):
        writer.write(projection.perspective(sphere, 0, 0, size=640)[0])
    writer.release()
    with pytest.raises(stitch.StitchError):
        stitch.video_frames(still)


def test_partial_upload_is_not_called_360(client, make_user):
    user = make_user("p@example.com")
    frames = [(f"{i}.jpg", jpeg(f)) for i, f in enumerate(turn(textured_sphere(), range(0, 120, 30)))]
    r = upload(client, user, frames, mode="photos")
    assert r.status_code == 201, r.text
    got = r.json()["pano"]
    assert not got["full"] and 100 < got["haov"] < 190 and got["method"] == "stitched_photos"


def test_ai_sees_flat_views_and_findings_keep_direction(client, db_session, make_user, monkeypatch):
    from app import main
    sent = []

    class FakeAI:
        async def analyze_image(self, *, data, filename, content_type, element="other", store=True):
            image = Image.open(io.BytesIO(data))
            sent.append((image.size, store))
            seen = "detected" if len(sent) == 2 else "not_detected"
            return {"id": "x", "model": "test", "ai_parsed": True, "result": {"findings": [
                {"feature": "steps", "detection": seen, "confidence": 0.7, "description": "d"}]}}

    monkeypatch.setattr(main, "get_ai_client", lambda: FakeAI())
    user = make_user("p@example.com")
    item = upload(client, user, [("a.jpg", jpeg(np.full((1100, 2200, 3), 90, np.uint8)))]).json()
    r = client.post(f"/api/photos/{item['id']}/analyze", headers=user, json={"consent": True, "unblurred_ack": True})
    assert r.status_code == 200, r.text
    assert sent == [((1024, 1024), False)] * 4
    found = r.json()["analysis"]["findings"]
    assert len(found) == 1 and found[0]["view"]["yaw"] == 90 and found[0]["review_status"] == "pending"
    assert db_session.query(AIFinding).count() == 1


def test_detour_avoids_the_place_or_says_there_is_none(client, monkeypatch):
    pts = {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (100, 60)}
    nodes = [{"type": "node", "id": i, "lat": LAT + y * LAT_M, "lon": LNG + x * LNG_M} for i, (y, x) in pts.items()]
    ways = [{"type": "way", "id": 1, "nodes": [1, 2, 3], "tags": {"highway": "footway"}},
            {"type": "way", "id": 2, "nodes": [1, 4, 3], "tags": {"highway": "footway"}}]
    g = build_graph({"elements": nodes + ways})
    a, b, middle = point(g, 1), point(g, 3), (LAT + 50 * LAT_M, LNG)
    direct = find_path(g, "wheelchair", tuple(a), tuple(b))
    round_way = find_path(g, "wheelchair", tuple(a), tuple(b), avoid=[middle])
    assert round_way.distance_m > direct.distance_m + 20
    monkeypatch.setattr(routing_service, "loaded_graphs", lambda: [g])
    body = {"origin": {"lat": a[0], "lng": a[1]}, "destination": {"lat": b[0], "lng": b[1]}, "profile": "wheelchair"}
    ok = client.post("/api/routes", json={**body, "avoid": [{"lat": middle[0], "lng": middle[1]}]})
    assert ok.status_code == 200 and ok.json()["distance_m"] > direct.distance_m + 20
    both = [{"lat": middle[0], "lng": middle[1]},
            {"lat": LAT + 100 * LAT_M, "lng": LNG + 60 * LNG_M}]
    assert client.post("/api/routes", json={**body, "avoid": both}).status_code == 409


def test_tiles_stay_inside_the_area_and_full_answers_are_split():
    from app.imagery.sources import Panoramax, Tile, grid

    south, west, north, east = bbox = (48.58, 7.744, 48.587, 7.758)
    for t in grid("panoramax", bbox, 4500.0):
        assert south <= t.south < t.north <= north and west <= t.west < t.east <= east

    asked = []

    class Dense(Panoramax):
        limit, pause_s = 2, 0

        def _json(self, url, params, **kwargs):
            asked.append(params["bbox"])
            return {"features": [{}, {}] if len(asked) == 1 else []}

    result = Dense(client=None).fetch(Tile("panoramax", "0x0", *bbox))
    assert len(asked) == 5 and not result.truncated


def test_the_same_panorama_cannot_be_bound_to_a_second_place(client, make_user):
    user_headers = make_user("p@example.com")
    files = [("pano.jpg", jpeg(textured_sphere(2000)))]
    first = upload(client, user_headers, files, north_m=30)
    assert first.status_code == 201, first.text
    again = upload(client, user_headers, files, north_m=300)
    assert again.status_code == 409 and "уже загружена" in again.json()["detail"]


def test_a_short_station_with_a_panorama_is_not_reported_as_empty_and_own_wins(db_session, street):
    from app.panorama.walk import build_walk

    def pano(source):
        p = Photo(storage_path="x.jpg", latitude=LAT, longitude=LNG, source="user", element="street", is_pano=True,
                  moderation_status="approved", external_source=source,
                  external_id=source and "e1", image_url=source and "https://panoramax.example/a.jpg")
        db_session.add(p)
        db_session.commit()
        return p

    from app.panorama.segments import Piece
    group = [Piece((LAT, LNG), (LAT + 4 * LAT_M, LNG), 0, 1, "тротуар", None, False)]
    stations = [{"from_m": 0.0, "length_m": 4.0}, {"from_m": 4.0, "length_m": 4.0}]
    match = {"distance_m": 0.0}
    external, own, later = pano("panoramax"), pano(None), pano(None)
    found = [(1.0, 0, match, external), (2.0, 0, match, own), (4.5, 1, match, later)]
    walk = build_walk(db_session, stations, [group, group], found, [], None)
    assert [p["type"] for p in walk] == ["pano", "pano"]
    assert [p["photo"]["id"] for p in walk] == [own.id, later.id]
