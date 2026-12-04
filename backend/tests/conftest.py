import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.main import app
from app.models import ACCESSIBLE, INACCESSIBLE, PARTIALLY_ACCESSIBLE, UNCERTAIN  # noqa
from app.seed import seed_demo_data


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
def client(db_session):
    def _get_db():
        try:
            yield db_session
        finally:
            pass
    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def make_jpeg(color=(120, 60, 60), size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO(); img.save(buf, format="JPEG"); return buf.getvalue()
