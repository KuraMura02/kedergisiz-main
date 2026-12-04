"""End-to-end backend tests. No network. Photos and AI are covered in test_photos.py."""

import json

def first_building(client, contains=""):
    items = client.get("/api/buildings").json()
    return next(b for b in items if contains in b["name"])


def test_health_and_config(client):
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert abs(cfg["center"][0] - 44.84) < 0.1 and abs(cfg["center"][1] - 65.50) < 0.1  # Kyzylorda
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


def test_accessible_routing_alternative_entrance(client):
    clinic = first_building(client, "клиник")
    r = client.post("/api/routes", json={
        "origin": {"lat": 44.8441, "lng": 65.5049}, "destination": {"lat": 44.8458, "lng": 65.5084},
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


def test_report_with_photo_and_exif(client, make_user):
    from tests.conftest import make_jpeg
    clinic = first_building(client, "клиник")
    r = client.post("/api/reports/with-photo",
                    files={"file": ("x.jpg", make_jpeg(), "image/jpeg")},
                    data={"building_id": clinic["id"], "category": "broken_ramp", "description": "сломан"})
    assert r.status_code == 200, r.text
    assert r.json()["photo_id"]
    photo_id = r.json()["photo_id"]
    assert client.get(f"/api/photos/{photo_id}/file").status_code == 404  # not moderated yet
    img = client.get(f"/api/photos/{photo_id}/file", headers=make_user("c@example.com", True))
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
