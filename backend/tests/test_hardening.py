"""Upload, moderation and AI-review protections. All pictures are synthetic and exist only here."""

import io
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image

from app.config import get_settings
from app.imagery.service import _Index, store_images
from app.imagery.sources import ExternalImage
from app.models import AIFinding, Obstacle, Photo
from app.panorama import upload as upload_module

from .test_pano import jpeg, street, textured_sphere, upload  # noqa: F401 (street is a fixture)
from .test_panorama import LAT, LAT_M, LNG, make_route, stations_of

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")


def png_header(width, height):
    """A PNG that only declares its size: enough to be refused before any pixel is decoded."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0")) + chunk(b"IEND", b""))


def test_panorama_body_is_not_read_without_a_login(client):
    for headers in ({}, {"Authorization": "Bearer forged.token.value"}):
        r = client.post("/api/panoramas", headers=headers, content=b"x" * 4096)
        assert r.status_code == 401


def test_oversized_bodies_are_refused_declared_or_chunked(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_file_size_bytes", 1000)
    big = b"x" * (3 * 1024 * 1024)
    assert client.post("/api/auth/login", content=big).status_code == 413
    chunks = (big[i:i + 65536] for i in range(0, len(big), 65536))
    assert client.post("/api/auth/login", content=chunks,
                       headers={"Content-Type": "application/json"}).status_code == 413


def test_only_an_administrator_moderates(client, make_user):
    user = make_user("p@example.com")
    item = upload(client, user, [("a.jpg", jpeg(textured_sphere(2000)))]).json()
    for url, body in ((f"/api/admin/photos/{item['id']}/moderate", {"decision": "approved"}),
                      ("/api/admin/findings/none/review", {"decision": "reject"})):
        assert client.post(url, json=body).status_code == 401
        assert client.post(url, headers=user, json=body).status_code == 403
    other = make_user("q@example.com")
    assert client.patch(f"/api/panoramas/{item['id']}", headers=other, json={"heading": 5}).status_code == 403
    assert client.get(f"/api/photos/{item['id']}/file", headers=other).status_code == 404


@pytest.mark.parametrize("mode,name,data", [
    ("equirect", "bomb.png", png_header(30000, 15000)),
    ("photos", "bomb.png", png_header(12000, 12000)),
    ("equirect", "pano.jpg", b"<?php system($_GET['c']); ?>"),
    ("video", "list.mp4", b"#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1/secret\n"),
    ("video", "page.html", b"\0\0\0\x18ftypisom"),
])
def test_hostile_files_are_refused_and_nothing_is_stored(client, make_user, db_session, mode, name, data):
    files = [(name, data)] * (3 if mode == "photos" else 1)
    r = upload(client, make_user("p@example.com"), files, mode=mode)
    assert r.status_code in (415, 422), r.text
    assert db_session.query(Photo).filter(Photo.pano.is_not(None)).count() == 0
    root = Path(get_settings().photo_storage_dir)
    assert not root.exists() or not any(root.iterdir())


def test_tiff_disguised_as_jpeg_is_refused(client, make_user):
    buf = io.BytesIO()
    Image.new("RGB", (4000, 2000)).save(buf, format="TIFF")
    assert upload(client, make_user("p@example.com"), [("a.jpg", buf.getvalue())]).status_code == 415


def test_a_resaved_or_turned_copy_cannot_move_to_another_place(client, make_user):
    user = make_user("p@example.com")
    sphere = textured_sphere(2200)
    assert upload(client, user, [("a.jpg", jpeg(sphere))], north_m=30).status_code == 201
    buf = io.BytesIO()
    Image.fromarray(np.roll(sphere, 517, axis=1)).resize((2000, 1000)).save(buf, format="JPEG", quality=70)
    again = upload(client, user, [("b.jpg", buf.getvalue())], north_m=400)
    assert again.status_code == 409 and "уже загружена" in again.json()["detail"]
    different = upload(client, user, [("c.jpg", jpeg(sphere[::-1].copy()))], north_m=400)
    assert different.status_code == 201, different.text


def test_unchecked_panoramas_per_user_are_limited(client, make_user, monkeypatch):
    monkeypatch.setattr(upload_module, "MAX_PENDING", 1)
    user = make_user("p@example.com")
    sphere = textured_sphere(2200)
    assert upload(client, user, [("a.jpg", jpeg(sphere))]).status_code == 201
    assert upload(client, user, [("b.jpg", jpeg(sphere[::-1].copy()))]).status_code == 429


def test_a_missing_file_leaves_an_honest_gap(client, db_session, street, make_user):
    user, admin = make_user("p@example.com"), make_user("a@example.com", admin=True)
    item = upload(client, user, [("a.jpg", jpeg(textured_sphere(2000)))]).json()
    client.post(f"/api/admin/photos/{item['id']}/moderate", headers=admin, json={"decision": "approved"})
    route = make_route(db_session, street)
    assert stations_of(client, route)["coverage"]["panorama_points"] == 1
    Path(db_session.get(Photo, item["id"]).storage_path).unlink()
    data = stations_of(client, route)
    assert data["coverage"]["panorama_points"] == 0 and {p["type"] for p in data["walk"]} == {"gap"}
    assert client.get(f"/api/photos/{item['id']}/file").status_code == 404


def test_ai_findings_stay_marks_until_a_person_places_them(client, db_session, street, make_user, monkeypatch):
    from app import main

    class FakeAI:
        calls = 0

        async def analyze_image(self, **kwargs):
            FakeAI.calls += 1
            seen = "detected" if FakeAI.calls <= 2 else "not_detected"
            return {"id": "x", "model": "test", "ai_parsed": True, "result": {"findings": [
                {"feature": "steps", "detection": seen, "confidence": 0.37, "description": "d"}]}}

    monkeypatch.setattr(main, "get_ai_client", lambda: FakeAI())
    user, admin = make_user("p@example.com"), make_user("a@example.com", admin=True)
    item = upload(client, user, [("a.jpg", jpeg(textured_sphere(2200)))]).json()
    client.post(f"/api/admin/photos/{item['id']}/moderate", headers=admin, json={"decision": "approved"})
    before = db_session.query(Obstacle).count()
    r = client.post(f"/api/photos/{item['id']}/analyze", headers=user, json={"consent": True, "unblurred_ack": True})
    assert r.status_code == 200, r.text
    first, second = r.json()["analysis"]["findings"]
    route = make_route(db_session, street)
    walk = stations_of(client, route)["walk"]
    marks = next(p for p in walk if p["type"] == "pano")["ai_marks"]
    assert [(m["confidence"], m["review_status"]) for m in marks] == [(0.37, "pending")] * 2
    assert db_session.query(Obstacle).count() == before

    url = f"/api/admin/findings/{first['id']}/review"
    guess = client.post(url, headers=admin, json={"decision": "confirm", "value": "present", "on_path": True})
    assert guess.status_code == 422 and "направление" in guess.json()["detail"]
    plain = client.post(url, headers=admin, json={"decision": "confirm", "value": "present"})
    assert plain.status_code == 200 and db_session.query(Obstacle).count() == before
    lat, lng = LAT + 38 * LAT_M, LNG
    placed = client.post(f"/api/admin/findings/{second['id']}/review", headers=admin, json={
        "decision": "confirm", "value": "present", "on_path": True, "latitude": lat, "longitude": lng})
    assert placed.status_code == 200, placed.text
    made = db_session.get(Obstacle, db_session.get(AIFinding, second["id"]).obstacle_id)
    assert (made.latitude, made.longitude) == (lat, lng) and db_session.query(Obstacle).count() == before + 1


def test_a_finding_without_a_direction_on_a_panorama_also_needs_coordinates(client, db_session, make_user, monkeypatch):
    from app import main

    class FakeAI:
        async def analyze_image(self, **kwargs):
            return {"id": "x", "model": "test", "ai_parsed": True, "result": {"findings": [
                {"feature": "steps", "detection": "not_detected", "confidence": 0.9, "description": "d"}]}}

    monkeypatch.setattr(main, "get_ai_client", lambda: FakeAI())
    user, admin = make_user("p@example.com"), make_user("a@example.com", admin=True)
    item = upload(client, user, [("a.jpg", jpeg(textured_sphere(2200)))]).json()
    found = client.post(f"/api/photos/{item['id']}/analyze", headers=user, json={"consent": True, "unblurred_ack": True}).json()
    finding = found["analysis"]["findings"][0]
    assert finding["view"] is None
    before = db_session.query(Obstacle).count()
    r = client.post(f"/api/admin/findings/{finding['id']}/review", headers=admin,
                    json={"decision": "confirm", "value": "present", "on_path": True})
    assert r.status_code == 422 and db_session.query(Obstacle).count() == before


def test_a_source_cannot_put_script_or_local_addresses_into_the_page(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "osm_region_bbox", "44.0,65.0,45.0,66.0")

    def image(key, north_m, **over):
        values = dict(source="panoramax", external_id=key, latitude=LAT + north_m * LAT_M, longitude=LNG,
                      source_url="https://example.invalid/p", thumb_url="https://example.invalid/t.jpg",
                      image_url="https://example.invalid/i%27s.jpg", author="a", license="CC0",
                      license_url="https://example.invalid/l")
        values.update(over)
        return ExternalImage(**values)

    stored = store_images(db_session, [
        image("good", 0),
        image("script", 100, thumb_url="javascript:alert(1)"),
        image("quote", 200, image_url='https://example.invalid/"onerror="x'),
        image("local", 300, image_url="file:///etc/passwd"),
        image("licence", 400, license_url="javascript:alert(1)"),
        image("plain", 500, license_url="http://creativecommons.org/licenses/by/4.0/"),
    ], _Index(db_session))
    db_session.commit()
    rows = {p.external_id: p for p in db_session.query(Photo).filter(Photo.external_source == "panoramax")}
    assert stored == 3 and set(rows) == {"good", "licence", "plain"}
    assert rows["licence"].license_url == "https://example.invalid/p"
    assert rows["plain"].license_url == "https://creativecommons.org/licenses/by/4.0/"


def test_a_users_picture_goes_to_the_ai_only_with_the_not_blurred_acknowledgement(client, make_user, monkeypatch):
    from app import main

    sent = []

    class FakeAI:
        async def analyze_image(self, **kwargs):
            sent.append(kwargs["store"])
            return {"id": "x", "model": "test", "ai_parsed": True, "result": {"findings": [
                {"feature": "steps", "detection": "not_detected", "confidence": 0.5, "description": "d"}]}}

    monkeypatch.setattr(main, "get_ai_client", lambda: FakeAI())
    user, admin = make_user("p@example.com"), make_user("a@example.com", admin=True)
    item = upload(client, user, [("a.jpg", jpeg(textured_sphere(2200)))]).json()
    url = f"/api/photos/{item['id']}/analyze"
    r = client.post(url, headers=user, json={"consent": True})
    assert r.status_code == 422 and "не размываются" in r.json()["detail"]
    assert client.post(url, headers=user, json={"unblurred_ack": True}).status_code == 422
    # an administrator may send someone else's picture only after a person has looked at it
    both = {"consent": True, "unblurred_ack": True}
    assert client.post(url, headers=admin, json=both).status_code == 409
    assert sent == []
    client.post(f"/api/admin/photos/{item['id']}/moderate", headers=admin, json={"decision": "approved"})
    assert client.post(url, headers=admin, json=both).status_code == 200
    assert sent and not any(sent)  # the AI service is told not to keep a copy


@pytest.mark.parametrize("kind", ["panorama", "photo"])
def test_a_failed_database_write_leaves_no_file(client, db_session, make_user, monkeypatch, kind):
    user = make_user("p@example.com")
    if kind == "photo":
        place = client.post("/api/places", headers=user,
                            json={"name": "Тестовое место", "latitude": 44.84, "longitude": 65.5}).json()["id"]
    picture = jpeg(textured_sphere(2200))
    real_commit = db_session.commit

    def failing_commit():
        if any(isinstance(o, Photo) for o in db_session.new):
            raise RuntimeError("database is gone")
        real_commit()

    monkeypatch.setattr(db_session, "commit", failing_commit)
    with pytest.raises(RuntimeError):
        if kind == "panorama":
            upload(client, user, [("a.jpg", picture)])
        else:
            client.post(f"/api/buildings/{place}/photos", headers=user,
                        files=[("files", ("a.jpg", picture, "image/jpeg"))])
    root = Path(get_settings().photo_storage_dir)
    assert root.exists() and not any(root.iterdir())


def test_a_rejected_batch_and_a_video_leave_nothing_behind(client, make_user, tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    user = make_user("p@example.com")
    place = client.post("/api/places", headers=user,
                        json={"name": "Тестовое место", "latitude": 44.84, "longitude": 65.5}).json()["id"]
    good = ("files", ("a.jpg", jpeg(textured_sphere(2000)), "image/jpeg"))
    r = client.post(f"/api/buildings/{place}/photos", headers=user,
                    files=[good, ("files", ("b.jpg", b"not an image", "image/jpeg"))])
    assert r.status_code == 415
    broken = b"\0\0\0\x18ftypisom" + b"\0" * 4096
    assert upload(client, user, [("v.mp4", broken)], mode="video").status_code == 422
    root = Path(get_settings().photo_storage_dir)
    assert not any(root.iterdir()) and not any((tmp_path / "tmp").glob("*.mp4"))

