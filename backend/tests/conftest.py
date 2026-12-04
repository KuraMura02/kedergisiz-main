import io
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Tests never touch the network or local OSM extracts.
os.environ["EXTERNAL_ROUTING_ENABLED"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["OSM_AUTO_IMPORT"] = "false"
os.environ["OSM_DATA_DIR"] = "tests/no-such-dir"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["ENVIRONMENT"] = "development"
os.environ["IMAGERY_AUTO_SCAN"] = "false"
os.environ["MAPILLARY_ACCESS_TOKEN"] = ""

from app.db import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.seed import seed_demo_data  # noqa: E402


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False}, future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    session = Session()
    seed_demo_data(session)
    yield session
    session.close()


@pytest.fixture()
def client(db_session, tmp_path, monkeypatch):
    def _get_db():
        try:
            yield db_session
        finally:
            pass
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "photo_storage_dir", str(tmp_path / "photos"))
    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def make_user(client, db_session):
    """Register a user and return auth headers; optionally promote to admin."""
    def _make(email: str, admin: bool = False) -> dict:
        r = client.post("/api/auth/register",
                        json={"email": email, "full_name": "Test", "password": "test-password-123"})
        assert r.status_code == 200, r.text
        if admin:
            db_session.get(User, r.json()["user"]["id"]).role = "admin"
            db_session.commit()
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return _make


def make_jpeg(color=(120, 60, 60), size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO(); img.save(buf, format="JPEG"); return buf.getvalue()
