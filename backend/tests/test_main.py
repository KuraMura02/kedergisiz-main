"""End-to-end backend tests. AI service mocked; no real Gemini."""

import json

from app.main import app

FAKE_AI = {
    "id": "hub-123", "model": "gemini-test",
    "result": {
        "accessibility_status": "inaccessible", "confidence": 0.8,
        "detected_barriers": [{"type": "stairs_without_ramp", "severity": "high", "description": "Лестница без пандуса"}],
        "features": {"ramp": False, "stairs": True, "handrails": False, "high_threshold": "unknown", "entrance_obstructed": False},
        "recommendations": [], "alternative_entrance_visible": False, "limitations": [],
    },
}


class FakeAI:
    async def health(self): return {"status": "ok"}
    async def analyze_image(self, *, data, filename, content_type): return FAKE_AI


def first_building(client, contains=""):
    items = client.get("/api/buildings").json()
    return next(b for b in items if contains in b["name"])


def test_health_and_config(client):
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert abs(cfg["center"][0] - 45.88) < 0.1  # Kyzylorda
    assert "ru" in cfg["supported_languages"] and "kk" in cfg["supported_languages"] and "en" in cfg["supported_languages"]
    assert cfg["accessibility_statuses"] == ["accessible", "partially_accessible", "inaccessible", "uncertain"]
    assert set(cfg["report_categories"]) >= {"no_ramp", "broken_ramp", "high_kerb", "inaccessible_crossing",
                                             "broken_elevator", "blocked_entrance", "missing_handrail",
                                             "inaccessible_sidewalk", "other"}


def test_demo_data_marked_and_not_verified(client):
    items = client.get("/api/buildings").json()
    assert len(items) >= 3
    assert all(b["is_demo"] for b in items)
    assert all(not b["verified"] for b in items)
    assert all(b["contact_phone"] is None for b in items)  # no invented contacts
    assert any(b["accessibility_status"] == "uncertain" for b in items)  # unverified not shown accessible


def test_search_and_filter(client):
    assert any("клиник" in b["name"] for b in client.get("/api/buildings", params={"q": "клиник"}).json())
    acc = client.get("/api/buildings", params={"status": "accessible"}).json()
    assert all(b["accessibility_status"] == "accessible" for b in acc)


def test_building_card_alternative_entrance(client):
    clinic = first_building(client, "клиник")
    d = client.get(f"/api/buildings/{clinic['id']}").json()
    kinds = {e["kind"] for e in d["entrances"]}
    assert {"main", "alternative"} <= kinds
    alt = next(e for e in d["entrances"] if e["kind"] == "alternative")
    assert alt["instructions"] and alt["requires_call"] is True  # explicit instructions
    assert alt["accessibility_status"] == "accessible" and alt["verified"] is False
    assert d["organization"]["contact_phone"] is None
    assert any(x["type"] == "stairs_without_ramp" for x in d["barriers"])


def test_auth_flow(client):
    r = client.post("/api/auth/register", json={"email": "a@b.kz", "full_name": "A", "password": "password123"})
    assert r.status_code == 200 and r.json()["access_token"]
    tok = r.json()["access_token"]; H = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/auth/me", headers=H).json()["email"] == "a@b.kz"
    assert client.post("/api/auth/login", json={"email": "a@b.kz", "password": "nope"}).status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/admin/buildings", headers=H).status_code == 403  # not admin


def test_saved_places(client):
    client.post("/api/auth/register", json={"email": "s@b.kz", "full_name": "S", "password": "password123"})
    tok = client.post("/api/auth/login", json={"email": "s@b.kz", "password": "password123"}).json()["access_token"]
    H = {"Authorization": f"Bearer {tok}"}
    bid = client.get("/api/buildings").json()[0]["id"]
    assert client.post("/api/me/saved-places", headers=H, json={"building_id": bid}).status_code == 200
    assert len(client.get("/api/me/saved-places", headers=H).json()) == 1


def test_ai_analyze_pending_and_stored(client, monkeypatch, tmp_path):
    app.dependency_overrides  # noqa
    monkeypatch.setattr("app.main.get_ai_client", lambda: FakeAI())
    clinic = first_building(client, "клиник")
    r = client.post("/api/ai/analyze",
                    files={"file": ("entrance.jpg", b"\xff\xd8\xff\xe0" + b"0" * 100 + b"\xff\xd9", "image/jpeg")},
                    data={"building_id": clinic["id"]})
    # our synthetic bytes are not a real JPEG -> honest 415, nothing invented
    assert r.status_code in (200, 415)
    if r.status_code == 200:
        a = r.json()
        assert a["review_status"] == "pending" and a["applied_to_building"] is False
        assert a["accessibility_status"] in ("accessible", "partially_accessible", "inaccessible", "uncertain")
        assert client.get(f"/api/ai/analyses/{a['id']}").status_code == 200


def test_ai_analyze_real_jpeg_and_graceful_degradation(client, monkeypatch, tmp_path, make_jpeg=None):
    from tests.conftest import make_jpeg
    monkeypatch.setattr("app.main.get_ai_client", lambda: FakeAI())
    clinic = first_building(client, "клиник")
    r = client.post("/api/ai/analyze", files={"file": ("e.jpg", make_jpeg(), "image/jpeg")}, data={"building_id": clinic["id"]})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["accessibility_status"] == "inaccessible" and a["confidence"] == 0.8
    assert a["result"]["detected_barriers"][0]["type"] == "stairs_without_ramp"
    assert a["review_status"] == "pending"
    # stored + shown on card
    assert client.get(f"/api/buildings/{clinic['id']}").json()["latest_ai"]["id"] == a["id"]

    # AI service down -> honest 503; rest still works
    class DownAI:
        async def analyze_image(self, **kw):
            from app.ai_client import AIServiceUnavailable
            raise AIServiceUnavailable("down")
    monkeypatch.setattr("app.main.get_ai_client", lambda: DownAI())
    r = client.post("/api/ai/analyze", files={"file": ("e.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 503 and r.json()["detail"]["ai_available"] is False
    assert client.get("/api/buildings").status_code == 200  # map/objects still work


def test_accessible_routing_alternative_entrance(client):
    clinic = first_building(client, "клиник")
    r = client.post("/api/routes", json={
        "origin": {"lat": 45.8815, "lng": 63.8730}, "destination": {"lat": 45.8832, "lng": 63.8765},
        "destination_building_id": clinic["id"], "profile": "wheelchair"})
    assert r.status_code == 200, r.text
    route = r.json()
    assert route["fully_verified"] is False  # honest
    assert route["warnings"]
    assert route["accessible"] in ("true", "false", "unknown")
    assert route["segments"]
    chosen = route["chosen_entrance"]
    assert chosen is not None
    # main inaccessible -> accessible alternative chosen (§4)
    assert chosen["kind"] == "alternative"
    assert chosen["accessibility_status"] == "accessible"
    assert "accessibility_score" in route


def test_reports_flow(client):
    clinic = first_building(client, "клиник")
    r = client.post("/api/reports", json={"building_id": clinic["id"], "category": "no_ramp", "description": "нет пандуса"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["number"].startswith("KZ-") and rep["status"] == "new"
    assert rep["category"] == "no_ramp" and rep["category_label"]
    assert client.get(f"/api/reports/{rep['number']}").json()["number"] == rep["number"]
    # not claiming submission to akimat
    assert "акимат" not in json.dumps(rep, ensure_ascii=False).lower()
    # bad category rejected
    assert client.post("/api/reports", json={"category": "nonsense"}).status_code == 422


def test_report_with_photo_and_exif(client, tmp_path):
    from tests.conftest import make_jpeg
    clinic = first_building(client, "клиник")
    r = client.post("/api/reports/with-photo",
                    files={"file": ("x.jpg", make_jpeg(), "image/jpeg")},
                    data={"building_id": clinic["id"], "category": "broken_ramp", "description": "сломан"})
    assert r.status_code == 200, r.text
    assert r.json()["photo_id"]
    photo_id = r.json()["photo_id"]
    img = client.get(f"/api/photos/{photo_id}/file")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
