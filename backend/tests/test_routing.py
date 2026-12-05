"""Router tests on a tiny synthetic street grid (not real geography)."""

import gzip
import json

import pytest

from app.config import Settings, get_settings
from app.routing.engine import find_path
from app.routing.graph import build_graph
from app.routing.profiles import ObstacleInfo

LAT, LNG = 44.8400, 65.5000
D = 0.001  # ~111 m north, ~79 m east


def node(i, dy, dx, **tags):
    el = {"type": "node", "id": i, "lat": LAT + dy * D, "lon": LNG + dx * D}
    if tags:
        el["tags"] = tags
    return el


def way(i, nodes, **tags):
    return {"type": "way", "id": i, "nodes": nodes, "tags": tags}


def sample():
    """1 --steps-- 2 is the short way; 1-3-4-2 is a paved detour. 2--5 is a one-way road."""
    return {"osm3s": {"timestamp_osm_base": "2026-01-01T00:00:00Z"}, "elements": [
        node(1, 0, 0), node(2, 0, 2), node(3, 1, 0), node(4, 1, 2), node(5, 0, 4),
        way(10, [1, 2], highway="steps"),
        way(11, [1, 3, 4, 2], highway="footway", surface="asphalt", name="Обход"),
        way(12, [2, 5], highway="residential", oneway="yes", surface="asphalt"),
        way(13, [1, 3], highway="residential"),
    ]}


A, B, E = (LAT, LNG), (LAT, LNG + 2 * D), (LAT, LNG + 4 * D)


def ways(path):
    return {t.way_id for t in path.traversals}


def mark(lat, lng, verified, kind="blocked_sidewalk", **kw):
    return ObstacleInfo(id="o1", latitude=lat, longitude=lng, type=kind, blocks_wheelchair=True,
                        verified=verified, **kw)


def test_foot_uses_steps_wheelchair_detours():
    g = build_graph(sample())
    assert ways(find_path(g, "foot", A, B)) == {10}
    chair = find_path(g, "wheelchair", A, B)
    assert 10 not in ways(chair) and not chair.relaxed
    assert chair.distance_m > 300 and chair.coverage == pytest.approx(1.0)


def test_verified_obstacle_forces_relaxed_path_with_barriers():
    g = build_graph(sample())
    path = find_path(g, "wheelchair", A, B, [mark(LAT + D, LNG + D, verified=True)])
    assert path.relaxed and any(t.blockers for t in path.traversals)


def test_unverified_obstacle_is_penalised_and_strict_forbids_it():
    data = sample()
    data["elements"][5] = way(10, [1, 2], highway="footway", surface="asphalt")  # replace steps
    g = build_graph(data)
    on_short = mark(LAT, LNG + D, verified=False)
    assert ways(find_path(g, "wheelchair", A, B)) == {10}
    assert 10 not in ways(find_path(g, "wheelchair", A, B, [on_short]))
    assert 10 not in ways(find_path(g, "wheelchair", A, B, [on_short], strict=True))


def test_raised_kerb_blocks_wheelchair_only():
    data = sample()
    data["elements"][3] = node(4, 1, 2, kerb="raised")
    g = build_graph(data)
    assert find_path(g, "wheelchair", A, B).relaxed
    assert not find_path(g, "reduced_mobility", A, B).relaxed


def test_car_respects_oneway_and_never_uses_footways():
    g = build_graph(sample())
    assert ways(find_path(g, "car", B, E)) == {12}
    back = find_path(g, "car", E, B)
    assert back is None or back.distance_m < 1  # cannot drive against the one-way


def test_far_point_is_out_of_coverage(client, tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch)
    r = client.post("/api/routes", json={"origin": {"lat": 50.0, "lng": 70.0},
                                         "destination": {"lat": 50.001, "lng": 70.0}, "profile": "wheelchair"})
    body = r.json()
    assert body["status"] == "unavailable" and body["data_coverage"] is None
    assert body["accessible"] != "true" and not body["fully_verified"]


def _install(tmp_path, monkeypatch):
    folder = tmp_path / "osm"
    folder.mkdir()
    with gzip.open(folder / "test.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(sample(), fh)
    monkeypatch.setattr(get_settings(), "osm_data_dir", str(folder))


def test_api_local_route_has_steps_coverage_and_comparison(client, tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch)
    r = client.post("/api/routes", json={"origin": {"lat": A[0], "lng": A[1]},
                                         "destination": {"lat": B[0], "lng": B[1]}, "profile": "wheelchair"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["base_provider"] == "local-osm" and body["status"] == "ok"
    assert body["accessible"] == "unknown" and not body["fully_verified"]  # OSM is not verification
    assert body["data_coverage"] == 1.0
    assert body["comparison"]["extra_m"] > 0
    assert any("лестница" in x for x in body["comparison"]["avoided"])
    assert body["steps"][0]["text"].startswith("Начните движение")
    assert client.get("/api/routing/status").json()["regions"][0]["name"] == "test"


def test_unknown_profile_rejected(client):
    r = client.post("/api/routes", json={"origin": {"lat": 1, "lng": 1}, "destination": {"lat": 1, "lng": 1},
                                         "profile": "plane"})
    assert r.status_code == 422


def test_postgres_url_gets_psycopg_driver_and_production_secret_checked():
    assert Settings(database_url="postgres://u:p@h/d").database_url.startswith("postgresql+psycopg://")
    with pytest.raises(RuntimeError):
        Settings(environment="production", jwt_secret="change-me-in-production").check_production_secrets()
    Settings(environment="production", jwt_secret="x" * 40).check_production_secrets()


def test_railway_refuses_a_weak_secret_even_without_environment(monkeypatch):
    from app.config import RAILWAY_VARS, Settings

    for name in RAILWAY_VARS:
        monkeypatch.delenv(name, raising=False)
    weak = Settings(environment="development", jwt_secret="change-me-in-production")
    weak.check_production_secrets()  # a local run stays easy
    for name in RAILWAY_VARS:
        monkeypatch.setenv(name, "x")
        for secret in ("change-me-in-production", "short", "change-me-" + "x" * 40):
            with pytest.raises(RuntimeError):
                Settings(environment="development", jwt_secret=secret).check_production_secrets()
        postgres = "postgresql://user@db.internal/app"
        Settings(environment="development", jwt_secret="x" * 40, database_url=postgres).check_production_secrets()
        with pytest.raises(RuntimeError, match="DATABASE_URL"):  # the Railway disk is not kept
            Settings(jwt_secret="x" * 40, database_url="sqlite:///./kedergisiz.db").check_production_secrets()
        monkeypatch.delenv(name)


def test_a_frontend_domain_is_allowed_through_the_environment(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("CORS_ORIGINS", "https://example.vercel.app/, https://example.org")
    assert Settings().cors_origins_list == ["https://example.vercel.app", "https://example.org"]
    monkeypatch.setenv("DATABASE_URL", "postgres://u@db.internal/app")
    assert Settings().database_url == "postgresql+psycopg://u@db.internal/app"


def test_production_refuses_a_missing_empty_or_default_secret(monkeypatch):
    from app.config import RAILWAY_VARS, Settings

    for name in (*RAILWAY_VARS, "JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for environment in ("production", "PRODUCTION", " prod "):
        with pytest.raises(RuntimeError):
            Settings(_env_file=None, environment=environment).check_production_secrets()  # missing
        for secret in ("", "   ", " " * 40, "change-me-in-production", "ChangeMe" + "x" * 40, "x" * 31):
            with pytest.raises(RuntimeError):
                Settings(environment=environment, jwt_secret=secret).check_production_secrets()
    Settings(_env_file=None, environment="development").check_production_secrets()


def test_the_container_is_production_and_holds_no_secret():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "ENVIRONMENT=production" in docker and "JWT_SECRET=" not in docker
    assert "**/.env" in (root / ".dockerignore").read_text(encoding="utf-8")
