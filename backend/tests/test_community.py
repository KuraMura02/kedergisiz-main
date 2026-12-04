"""Community marks, votes, moderation and privacy."""

from datetime import datetime, timedelta, timezone

from app.models import AIAnalysis, Building, Obstacle
from app.seed import relocate_old_demo_data
from tests.conftest import make_jpeg

POINT = {"latitude": 44.8440, "longitude": 65.5060}


def test_mark_vote_verify_and_expiry(client, db_session, make_user):
    user, other, admin = make_user("a@example.com"), make_user("b@example.com"), make_user("c@example.com", True)
    assert client.post("/api/obstacles", json={**POINT, "type": "snow_or_ice"}).status_code == 401
    assert client.post("/api/obstacles", headers=user, json={**POINT, "type": "dragon"}).status_code == 422
    created = client.post("/api/obstacles", headers=user, json={**POINT, "type": "snow_or_ice"}).json()
    assert created["verified"] is False and created["expires_at"] and created["blocks_wheelchair"]

    url = f"/api/obstacles/{created['id']}/confirm"
    client.post(url, headers=user, json={"still_there": True})
    client.post(url, headers=other, json={"still_there": True})
    changed = client.post(url, headers=other, json={"still_there": False}).json()  # re-vote replaces
    assert (changed["confirm_count"], changed["gone_count"], changed["verified"]) == (1, 1, False)

    assert client.post(f"/api/admin/obstacles/{created['id']}/verify", headers=user).status_code == 403
    assert client.post(f"/api/admin/obstacles/{created['id']}/verify", headers=admin).json()["verified"] is True

    db_session.get(Obstacle, created["id"]).expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.commit()
    assert created["id"] not in {o["id"] for o in client.get("/api/obstacles").json()}
    assert client.delete(f"/api/admin/obstacles/{created['id']}", headers=admin).status_code == 200


def test_demo_obstacle_cannot_be_verified(client, make_user):
    admin = make_user("c@example.com", True)
    demo = next(o for o in client.get("/api/obstacles").json() if o["is_demo"])
    assert client.post(f"/api/admin/obstacles/{demo['id']}/verify", headers=admin).status_code == 422


def test_report_contact_private_and_becomes_obstacle(client, make_user):
    owner, stranger, admin = make_user("a@example.com"), make_user("b@example.com"), make_user("c@example.com", True)
    rep = client.post("/api/reports", headers=owner,
                      json={"category": "high_kerb", "contact": "private-contact", **POINT}).json()
    path = f"/api/reports/{rep['number']}"
    assert client.get(path).json()["contact"] is None
    assert client.get(path, headers=stranger).json()["contact"] is None
    assert client.get(path, headers=owner).json()["contact"] == "private-contact"
    photo = {"file": ("x.jpg", make_jpeg(), "image/jpeg")}
    assert client.post(f"/api/reports/{rep['id']}/photo", headers=stranger, files=photo).status_code == 403

    made = client.post(f"/api/admin/reports/{rep['id']}/obstacle", headers=admin)
    assert made.status_code == 201 and made.json()["type"] == "high_kerb" and made.json()["verified"]
    assert client.post(f"/api/admin/reports/{rep['id']}/obstacle", headers=admin).status_code == 409
    second = client.post("/api/reports", json={"category": "other"}).json()
    assert second["number"] != rep["number"]


def test_user_route_is_private(client, make_user):
    owner, stranger = make_user("a@example.com"), make_user("b@example.com")
    body = {"origin": {"lat": 44.844, "lng": 65.505}, "destination": {"lat": 44.846, "lng": 65.508}}
    route = client.post("/api/routes", headers=owner, json=body).json()
    assert client.get(f"/api/routes/{route['id']}").status_code == 404
    assert client.get(f"/api/routes/{route['id']}", headers=stranger).status_code == 404
    assert client.get(f"/api/routes/{route['id']}", headers=owner).status_code == 200


def test_approving_uncertain_ai_does_not_verify_building(client, db_session, make_user):
    admin = make_user("c@example.com", True)
    building = db_session.query(Building).first()
    analysis = AIAnalysis(building_id=building.id, accessibility_status="uncertain", result={})
    db_session.add(analysis); db_session.commit()
    r = client.post(f"/api/admin/ai-analyses/{analysis.id}/review", headers=admin, json={"decision": "approved"})
    assert r.status_code == 200 and r.json()["applied_to_building"] is False
    db_session.refresh(building)
    assert building.verified is False


def test_old_demo_coordinates_are_relocated_real_rows_untouched(db_session):
    demo = db_session.query(Building).filter(Building.is_demo.is_(True)).first()
    demo.latitude, demo.longitude = 45.8832, 63.8765
    real = Building(name="real", latitude=45.9, longitude=63.9, is_demo=False)
    db_session.add(real); db_session.commit()
    assert relocate_old_demo_data(db_session) == 1
    assert abs(demo.latitude - 44.8458) < 1e-4 and abs(demo.longitude - 65.5084) < 1e-4
    assert real.latitude == 45.9
