"""Collection of external photos. Sources and AI are stubbed with the response shapes of the real APIs."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.imagery import service
from app.imagery.sources import (Commons, KartaView, Mapillary, Panoramax, Source, SourceError, TileResult,
                                 ExternalImage, allowed_image_url, grid)
from app.models import AIFinding, Building, ImageryTile, Obstacle, Photo
from tests.conftest import make_jpeg
from tests.test_photos import StubAI, new_place

LAT, LNG = 44.8440, 65.5060


def image(ext="1", source="kartaview", lat=LAT, lng=LNG, heading=90.0, minutes=0):
    return ExternalImage(
        source=source, external_id=ext, latitude=lat, longitude=lng,
        source_url="https://kartaview.org/details/1/1", thumb_url="https://cdn.kartaview.org/t.jpg",
        image_url="https://cdn.kartaview.org/i.jpg", author="someone", license="CC BY-SA 4.0",
        license_url="https://creativecommons.org/licenses/by-sa/4.0/",
        captured_at=datetime(2025, 5, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes), heading=heading)


class FakeSource(Source):
    pause_s = 0

    def __init__(self, images=(), name="kartaview", fail=False):
        self.name, self.images, self.fail, self.calls = name, list(images), fail, 0

    def tiles(self, bbox):
        return grid(self.name, bbox, 50_000)  # one tile for the whole city

    def fetch(self, tile):
        self.calls += 1
        if self.fail:
            raise SourceError("HTTP 500")
        return TileResult(list(self.images))


@pytest.fixture()
def factory(db_session):
    return sessionmaker(bind=db_session.get_bind(), expire_on_commit=False, future=True)


def external(db):
    return db.query(Photo).filter(Photo.external_source.is_not(None))


def test_repeated_scan_adds_no_duplicates_and_respects_cache(db_session, factory):
    src = FakeSource([
        image("1"), image("2", lat=LAT + 0.00002),  # 2 m further, same direction and day
        image("3", lat=LAT + 0.001),
        image("4", lat=10.0),  # outside the city
    ])
    first = service.scan(factory, sources=[src])
    assert first["sources"]["kartaview"]["added"] == 2
    assert service.scan(factory, sources=[src])["sources"]["kartaview"] == {} and src.calls == 1  # cached
    again = service.scan(factory, sources=[src], force=True)
    assert again["sources"]["kartaview"]["added"] == 0 and external(db_session).count() == 2
    photo = external(db_session).first()
    assert photo.building_id is None and photo.storage_path == "" and photo.element == "street"
    # the same shot published by another service
    other = FakeSource([image("x", source="panoramax")], name="panoramax")
    assert service.scan(factory, sources=[other])["sources"]["panoramax"]["added"] == 0


def test_failed_source_is_not_reported_as_empty(db_session, factory):
    broken, empty = FakeSource(fail=True), FakeSource(name="panoramax")
    service.scan(factory, sources=[broken])
    assert db_session.query(ImageryTile).one().status == "error"
    assert service.coverage(db_session, [broken])["summary"] == {"unchecked": service.coverage(
        db_session, [broken])["summary"]["unchecked"]}
    service.scan(factory, sources=[empty])
    assert "partial" in service.coverage(db_session, [broken, empty])["summary"]
    assert set(service.coverage(db_session, [empty])["summary"]) == {"empty"}


def test_mapillary_without_token_is_skipped(factory):
    source = Mapillary(httpx.Client(), None)
    out = service.scan(factory, sources=[source])
    assert "MAPILLARY_ACCESS_TOKEN" in out["sources"]["mapillary"]["skipped"]


def test_parsers_follow_real_response_shapes():
    client = httpx.Client()
    kv = KartaView(client).parse({
        "id": "9", "lat": "44.84", "lng": "65.50", "sequenceId": "7", "sequenceIndex": "3",
        "imageLthUrl": "https://cdn.kartaview.org/a", "imageProcUrl": "https://cdn.kartaview.org/b",
        "shotDate": "2017-05-09 15:43:07.000", "heading": "12", "gpsAccuracy": "5.0000", "projection": "PLANE",
        "visibility": "public", "status": "active", "user": None})
    assert kv.captured_at.year == 2017 and kv.accuracy_m == 5 and kv.source_url.endswith("/7/3")
    px = Panoramax(client).parse({
        "id": "u", "geometry": {"coordinates": [65.5, 44.84]},
        "properties": {"datetime": "2024-01-02T03:04:05Z", "license": "CC-BY-SA-4.0"},
        "assets": {"thumb": {"href": "https://panoramax.example/t.jpg"}, "sd": {"href": "https://panoramax.example/s.jpg"}},
        "providers": [{"name": "A"}], "links": []})
    assert (px.latitude, px.longitude, px.author) == (44.84, 65.5, "A")
    commons = Commons(client)
    page = {"imageinfo": [{"mime": "image/jpeg", "thumburl": "https://upload.wikimedia.org/t.jpg",
                           "descriptionurl": "https://commons.wikimedia.org/wiki/File:A.jpg",
                           "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"},
                                           "Artist": {"value": "<a href='x'>Автор</a>"}}}]}
    point = {"pageid": 1, "lat": 44.84, "lon": 65.5, "title": "File:A.jpg"}
    assert commons.parse(point, page).author == "Автор"
    page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-NC 4.0"
    assert commons.parse(point, page) is None


def test_mapillary_token_travels_in_a_header():
    seen = {}

    def handler(request):
        seen["auth"], seen["url"] = request.headers.get("authorization"), str(request.url)
        return httpx.Response(200, json={"data": [{
            "id": "5", "computed_geometry": {"coordinates": [65.5, 44.84]}, "captured_at": 1_700_000_000_000,
            "thumb_256_url": "https://x.fbcdn.net/t.jpg", "creator": {"username": "m"}}]})

    source = Mapillary(httpx.Client(transport=httpx.MockTransport(handler)), "secret-token")
    result = source.fetch(source.tiles((44.84, 65.50, 44.85, 65.51))[0])
    assert result.images[0].author == "m"
    assert seen["auth"] == "OAuth secret-token" and "secret-token" not in seen["url"]


def test_only_provider_hosts_are_downloaded():
    assert allowed_image_url("kartaview", "https://cdn.kartaview.org/x")
    assert allowed_image_url("commons", "https://thumb.wikimedia.org/wikipedia/commons/thumb/a.jpg")
    for bad in ("http://cdn.kartaview.org/x", "https://127.0.0.1/x", "https://kartaview.org.evil.example/x"):
        assert not allowed_image_url("kartaview", bad)


def test_automatic_analysis_review_and_routing_rules(client, make_user, db_session, factory, monkeypatch):
    stub_calls = []

    class Stub(StubAI):
        async def analyze_image(self, **kw):
            stub_calls.append((kw["element"], kw.get("store")))
            return await super().analyze_image(**{k: v for k, v in kw.items() if k != "store"})

    monkeypatch.setattr("app.main.get_ai_client", lambda: Stub())
    monkeypatch.setattr(service, "fetch_for_analysis", lambda photo: make_jpeg())
    monkeypatch.setattr(service, "DOWNLOAD_PAUSE_S", 0)
    monkeypatch.setattr(get_settings(), "mapillary_ai_enabled", True)
    monkeypatch.setattr(get_settings(), "imagery_ai_daily_limit", 2)
    service.scan(factory, sources=[FakeSource([
        image("a"), image("b", lat=LAT + 0.0001, heading=100.0, minutes=1),  # 11 m: same view, not paid twice
        image("c", lat=LAT + 0.002, minutes=2)])])
    service.scan(factory, sources=[FakeSource([image("m", source="mapillary", lat=LAT - 0.002, minutes=-5)],
                                              name="mapillary")])
    assert service.analyze_pending(factory)["analysed"] == 2
    assert stub_calls == [("street", False), ("street", False)]
    assert service.analyze_pending(factory)["reason"] == "дневной лимит AI-анализа исчерпан"
    monkeypatch.setattr(get_settings(), "imagery_ai_daily_limit", 10)
    assert service.analyze_pending(factory)["analysed"] == 1  # only the Mapillary one is left
    db_session.expire_all()

    listed = client.get("/api/imagery/photos", params={"feature": "sidewalk_damage"}).json()["photos"]
    assert len(listed) == 3 and {p["state"] for p in listed} == {"ai_pending"}
    assert client.get("/api/imagery/photos", params={"analysed": False}).json()["photos"][0]["state"] == "not_analysed"

    admin, user = make_user("adm@example.com", True), make_user("u@example.com")
    place = new_place(client, user)
    card = client.get(f"/api/buildings/{place}").json()
    assert card["photos"] == [] and card["evidence"] == "none"  # nearby is not evidence
    near = card["nearby_street_photos"]
    assert near and near[0]["external"]["author"] == "someone" and near[0]["building_id"] is None

    def damage(source):
        return db_session.query(AIFinding).join(Photo, Photo.id == AIFinding.photo_id).filter(
            Photo.external_source == source, AIFinding.feature == "sidewalk_damage").first()

    before = db_session.query(Obstacle).count()
    url = f"/api/admin/findings/{damage('mapillary').id}/review"
    refused = client.post(url, headers=admin, json={"decision": "confirm", "value": "present", "on_path": True})
    assert refused.status_code == 422 and "маршрут" in refused.json()["detail"]
    kv = damage("kartaview")
    # without an explicit on_path a street picture never blocks anything
    assert client.post(f"/api/admin/findings/{kv.id}/review", headers=admin,
                       json={"decision": "confirm", "value": "present"}).status_code == 200
    assert db_session.query(Obstacle).count() == before
    other = db_session.query(AIFinding).join(Photo, Photo.id == AIFinding.photo_id).filter(
        Photo.external_source == "kartaview", AIFinding.feature == "sidewalk_damage",
        AIFinding.review_status == "pending").first()
    done = client.post(f"/api/admin/findings/{other.id}/review", headers=admin,
                       json={"decision": "confirm", "value": "present", "on_path": True})
    assert done.status_code == 200 and done.json()["obstacle_id"]

    # hiding an external photo keeps it from coming back
    pid = listed[0]["id"]
    assert client.delete(f"/api/photos/{pid}", headers=user).status_code == 403
    assert client.delete(f"/api/photos/{pid}", headers=admin).json()["hidden"] is True
    assert client.get(f"/api/imagery/photos/{pid}").status_code == 404
    count = external(db_session).count()
    service.scan(factory, sources=[FakeSource([image("a"), image("c", lat=LAT + 0.002, minutes=2)])], force=True)
    assert external(db_session).count() == count
    assert db_session.query(Building).filter(Building.id == place).one().accessibility_status == "uncertain"


def test_status_and_scan_permissions(client, make_user):
    body = client.get("/api/imagery/status").json()
    mapillary = next(s for s in body["sources"] if s["source"] == "mapillary")
    assert mapillary["available"] is False and mapillary["routing_allowed"] is False
    assert client.post("/api/admin/imagery/scan", headers=make_user("u@example.com")).status_code == 403
    assert client.get("/api/imagery/coverage").json()["summary"]["unchecked"] > 100


def test_migrations_upgrade_a_database_the_app_created(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    from sqlalchemy import create_engine, inspect, text

    from app.db import Base

    url = f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)  # no alembic_version table, like an existing local database
    run = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[1], env={**os.environ, "DATABASE_URL": url})
    assert run.returncode == 0, run.stderr[-2000:]
    with engine.connect() as conn:
        assert conn.execute(text("select version_num from alembic_version")).scalar() == "0004_external_imagery"
    assert "external_source" in {c["name"] for c in inspect(engine).get_columns("photos")}
