"""The image runs the versions this suite ran against: `uv.lock`'s, not the newest.

The Dockerfile resolved `pyproject.toml` afresh at build time, so the image took
whatever was newest that day. FastAPI 0.165.1 against a lock of 0.139.0 raised
from its own telemetry on every request and left the image unhealthy, while
every unit test passed against the locked version. This pins the install to
the lock, statically: no build needed.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

UNIT = Path(__file__).resolve().parents[1]
DOCKERFILE = (UNIT / "Dockerfile").read_text()
RUN_LINES = " ".join(line.strip().rstrip("\\") for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))


def test_the_lock_is_copied_and_exported_frozen():
    assert re.search(r"COPY\s[^\n]*dataset-api-mock/uv\.lock", RUN_LINES)
    assert "uv export --frozen" in RUN_LINES
    assert "--no-dev" in RUN_LINES


def test_nothing_is_resolved_from_pyproject_at_build_time():
    """`-r pyproject.toml` resolves; only the exported lock may be installed."""
    assert not re.search(r"-r\s+\S*pyproject\.toml", RUN_LINES)
    installs = re.findall(r"uv pip install[^&]*", RUN_LINES)
    assert installs and all("-c " in i for i in installs if "/build/" in i)


def test_the_lock_pins_the_framework_the_tests_run():
    lock = tomllib.loads((UNIT / "uv.lock").read_text())
    [fastapi] = [p for p in lock["package"] if p["name"] == "fastapi"]
    import fastapi as installed

    assert installed.__version__ == fastapi["version"]
