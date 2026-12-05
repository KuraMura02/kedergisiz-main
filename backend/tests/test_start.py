"""start.sh: the server is started only after a successful migration. Stubs stand in for both."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SH = shutil.which("sh")


@pytest.mark.skipif(SH is None, reason="no POSIX shell on this machine")
@pytest.mark.parametrize("migration_exit", [0, 1])
@pytest.mark.parametrize("url", ["", "sqlite:///./x.db", "postgresql://u@db/x"])
def test_the_app_starts_only_after_a_successful_migration(tmp_path, migration_exit, url):
    log = tmp_path / "calls.txt"
    for name, code in (("alembic", migration_exit), ("uvicorn", 0)):
        stub = tmp_path / name
        stub.write_bytes(f'#!/bin/sh\necho {name} "$@" >> calls.txt\nexit {code}\n'.encode())
        stub.chmod(0o755)
    env = {**os.environ, "APP_DIR": tmp_path.as_posix(), "DATABASE_URL": url, "PORT": "8123",
           "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]}
    run = subprocess.run([SH, str(ROOT / "start.sh")], cwd=tmp_path, env=env, capture_output=True, timeout=60)
    calls = log.read_text().splitlines()
    assert calls[0] == "alembic -c alembic.ini upgrade head"
    if migration_exit:
        assert run.returncode != 0 and len(calls) == 1
    else:
        assert run.returncode == 0 and calls[1].startswith("uvicorn app.main:app") and "--port 8123" in calls[1]
