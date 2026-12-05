"""Places, photos, AI findings and human review. The AI service is replaced by a stub."""

from pathlib import Path

from app.ai_client import AIServiceUnavailable
from app.models import AIFinding, Building, Obstacle, Photo
from app.maintenance import purge_demo_data
from tests.conftest import make_jpeg

POINT = {"latitude": 44.8440, "longitude": 65.5060}


def finding(feature, detection, confidence=0.9, description="видно на фото"):
    return {"feature": feature, "detection": detection, "confidence": confidence,
            "description": description, "limitations": ["размеры по фото не определяются"]}


class StubAI:
    def __init__(self):
        self.elements = []

    async def analyze_image(self, *, data, filename, content_type, element="other", store=True):
        self.elements.append(element)
        return {"id": "hub-1", "model": "stub-model", "ai_parsed": True, "result": {
            "accessibility_status": "uncertain", "confidence": 0.7, "limitations": [],
            "findings": [finding("sidewalk_damage", "detected"), finding("ramp", "unknown", 0.0, ""),
                         finding("steps", "not_detected"), finding("made_up_feature", "detected")]}}


class DownAI:
    async def analyze_image(self, **kw):
        raise AIServiceUnavailable("Gemini API key is not configured")


def new_place(client, headers, name="Аптека на углу"):
    r = client.post("/api/places", headers=headers, json={"name": name, **POINT})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def upload(client, headers, place, count=1, **form):
    files = [("files", (f"{i}.jpg", make_jpeg(), "image/jpeg")) for i in range(count)]
    return client.post(f"/api/buildings/{place}/photos", headers=headers, files=files, data=form)


def evidence(client, place):
    return next(b for b in client.get("/api/buildings").json() if b["id"] == place)["evidence"]


def test_new_place_assumes_nothing(client, make_user):
    user = make_user("a@example.com")
    assert client.post("/api/places", json={"name": "x y", **POINT}).status_code == 401
    place = new_place(client, user)
    card = client.get(f"/api/buildings/{place}").json()
    assert card["accessibility_status"] == "uncertain" and card["verified"] is False and card["is_demo"] is False
    assert card["entrances"] == [] and card["photos"] == [] and card["evidence"] == "none"


def test_upload_limits_and_ownership(client, make_user, db_session):
    owner, stranger = make_user("a@example.com"), make_user("b@example.com")
    place = new_place(client, owner)
    assert upload(client, {}, place).status_code == 401
    assert upload(client, owner, place, count=6).status_code == 422
    assert upload(client, owner, place, element="roof").status_code == 422
    other_entrance = db_session.query(Building).filter(Building.is_demo.is_(True)).first().entrances[0].id
    assert upload(client, owner, place, entrance_id=other_entrance).status_code == 422
    bad = [("files", ("a.jpg", make_jpeg(), "image/jpeg")), ("files", ("b.jpg", b"not an image", "image/jpeg"))]
    assert client.post(f"/api/buildings/{place}/photos", headers=owner, files=bad).status_code == 415
    assert db_session.query(Photo).count() == 0  # all or nothing

    photos = upload(client, owner, place, count=2, element="ramp").json()
    assert len(photos) == 2 and photos[0]["moderation_status"] == "pending"
    pid, signed = photos[0]["id"], photos[0]["url"]
    # unmoderated image: author (signed link) and nobody else
    assert client.get(signed).status_code == 200
    assert client.get(f"/api/photos/{pid}/file").status_code == 404
    assert client.get(f"/api/photos/{pid}/file", headers=stranger).status_code == 404
    assert client.get(signed + "0").status_code == 404
    public = client.get(f"/api/buildings/{place}").json()["photos"]
    assert all(p["url"] is None and p["can_manage"] is False for p in public)

    assert client.delete(f"/api/photos/{pid}", headers=stranger).status_code == 403
    assert client.post(f"/api/photos/{pid}/analyze", headers=stranger, json={"consent": True, "unblurred_ack": True}).status_code == 403
    path = Path(db_session.get(Photo, pid).storage_path)
    assert client.delete(f"/api/photos/{pid}", headers=owner).status_code == 200
    assert not path.exists()


def test_moderation_controls_visibility(client, make_user):
    owner, admin = make_user("a@example.com"), make_user("c@example.com", True)
    place = new_place(client, owner)
    pid = upload(client, owner, place).json()[0]["id"]
    url = f"/api/admin/photos/{pid}/moderate"
    assert client.post(url, headers=owner, json={"decision": "approved"}).status_code == 403
    assert client.post(url, headers=admin, json={"decision": "approved"}).status_code == 200
    assert client.get(f"/api/photos/{pid}/file").status_code == 200
    client.post(url, headers=admin, json={"decision": "rejected"})
    assert client.get(f"/api/photos/{pid}/file").status_code == 404
    assert client.get(f"/api/buildings/{place}").json()["photos"] == []


def test_ai_unavailable_creates_no_result(client, make_user, db_session, monkeypatch):
    owner = make_user("a@example.com")
    place = new_place(client, owner)
    pid = upload(client, owner, place).json()[0]["id"]
    monkeypatch.setattr("app.main.get_ai_client", lambda: DownAI())
    assert client.post(f"/api/photos/{pid}/analyze", headers=owner, json={}).status_code == 422  # consent
    r = client.post(f"/api/photos/{pid}/analyze", headers=owner, json={"consent": True, "unblurred_ack": True})
    assert r.status_code == 503 and r.json()["detail"]["ai_available"] is False
    assert db_session.query(AIFinding).count() == 0
    assert client.get(f"/api/buildings/{place}").json()["photos"][0]["analysis"] is None


def test_finding_review_feeds_routing_only_after_confirmation(client, make_user, db_session, monkeypatch):
    owner, admin = make_user("a@example.com"), make_user("c@example.com", True)
    stub = StubAI()
    monkeypatch.setattr("app.main.get_ai_client", lambda: stub)
    place = new_place(client, owner)
    pid = upload(client, owner, place, element="sidewalk", latitude=44.8441, longitude=65.5061).json()[0]["id"]
    out = client.post(f"/api/photos/{pid}/analyze", headers=owner, json={"consent": True, "unblurred_ack": True}).json()
    assert stub.elements == ["sidewalk"]
    found = {f["feature"]: f for f in out["analysis"]["findings"]}
    assert set(found) == {"sidewalk_damage", "ramp", "steps"}  # unknown keys from the model are dropped
    damage = found["sidewalk_damage"]
    assert damage["review_status"] == "pending" and damage["photo_id"] == pid and damage["model"] == "stub-model"
    assert damage["analyzed_at"] and damage["limitations"] and found["ramp"]["detection_label"] == "Неизвестно"
    assert evidence(client, place) == "ai_pending"
    before = {o["id"] for o in client.get("/api/obstacles").json()}

    url = f"/api/admin/findings/{damage['id']}/review"
    assert client.post(url, headers=owner, json={"decision": "confirm", "value": "present"}).status_code == 403
    assert client.post(url, headers=admin, json={"decision": "confirm"}).status_code == 422
    done = client.post(url, headers=admin, json={"decision": "confirm", "value": "present"}).json()
    assert done["review_status"] == "confirmed" and done["obstacle_id"]
    assert client.post(url, headers=admin, json={"decision": "reject"}).status_code == 409
    new = [o for o in client.get("/api/obstacles").json() if o["id"] not in before]
    assert len(new) == 1 and new[0]["verified"] and new[0]["type"] == "damaged_sidewalk"
    assert (new[0]["latitude"], new[0]["longitude"]) == (44.8441, 65.5061)
    assert evidence(client, place) == "confirmed"
    # confirmed evidence cannot be silently overwritten by a new analysis
    assert client.post(f"/api/photos/{pid}/analyze", headers=owner, json={"consent": True, "unblurred_ack": True}).status_code == 409


def test_entrance_finding_never_blocks_the_street(client, make_user, db_session, monkeypatch):
    owner, admin = make_user("a@example.com"), make_user("c@example.com", True)
    monkeypatch.setattr("app.main.get_ai_client", lambda: StubAI())
    place = new_place(client, owner)
    pid = upload(client, owner, place, element="entrance").json()[0]["id"]
    out = client.post(f"/api/photos/{pid}/analyze", headers=owner, json={"consent": True, "unblurred_ack": True}).json()
    steps = next(f for f in out["analysis"]["findings"] if f["feature"] == "steps")
    count = db_session.query(Obstacle).count()
    r = client.post(f"/api/admin/findings/{steps['id']}/review", headers=admin,
                    json={"decision": "confirm", "value": "present", "entrance_status": "inaccessible"})
    assert r.status_code == 200, r.text
    assert db_session.query(Obstacle).count() == count
    entrance = client.get(f"/api/buildings/{place}").json()["entrances"][0]
    assert entrance["verified"] and entrance["accessibility_status"] == "inaccessible"
    assert [(f["key"], f["value"], f["verified"]) for f in entrance["features"]] == [("stairs", "true", True)]


def test_demo_purge_keeps_real_content(client, make_user, db_session):
    owner = make_user("a@example.com")
    demo = db_session.query(Building).filter(Building.is_demo.is_(True)).first()
    pid = upload(client, owner, demo.id).json()[0]["id"]
    real = new_place(client, owner)
    removed = purge_demo_data(db_session)
    assert removed["buildings"] == 5 and removed["backup"]
    assert [b["id"] for b in client.get("/api/buildings").json()] == [real]
    assert client.get("/api/obstacles").json() == []
    db_session.expire_all()
    assert db_session.get(Photo, pid) is not None and db_session.get(Photo, pid).building_id is None
    assert purge_demo_data(db_session) == {}


def test_route_mentions_unreviewed_photo_next_to_a_long_segment(client, make_user, monkeypatch):
    owner = make_user("a@example.com")
    monkeypatch.setattr("app.main.get_ai_client", lambda: StubAI())
    place = new_place(client, owner)
    # halfway along a straight leg hundreds of metres from either end
    pid = upload(client, owner, place, element="sidewalk", latitude=44.84501, longitude=65.5060).json()[0]["id"]
    body = {"origin": {"lat": 44.845, "lng": 65.500}, "destination": {"lat": 44.845, "lng": 65.512}}
    assert not any("AI увидел" in w for w in client.post("/api/routes", json=body).json()["warnings"])
    client.post(f"/api/photos/{pid}/analyze", headers=owner, json={"consent": True, "unblurred_ack": True})
    assert any("AI увидел" in w for w in client.post("/api/routes", json=body).json()["warnings"])
