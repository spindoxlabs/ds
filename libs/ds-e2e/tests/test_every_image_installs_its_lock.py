"""Every Python service image runs its unit's `uv.lock`, not the newest release.

Four of the five images resolved `pyproject.toml` at build time
(`uv pip install -r pyproject.toml`), so each build took whatever was newest
that day while the tests ran against the lock: green tests said nothing about
the image, and two builds of one commit could differ. The dataset-api mock was
fixed first (FastAPI 0.165.1 against a lock of 0.139.0 left it unhealthy); this
holds all of them to the same rule, statically: no build needed.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
IMAGES = sorted(
    p.parent.name
    for p in ROOT.glob("services/*/Dockerfile")
    if (p.parent / "uv.lock").exists()
)


def _instructions(service: str) -> str:
    text = (ROOT / "services" / service / "Dockerfile").read_text()
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return " ".join(line.strip().rstrip("\\") for line in lines)


def test_every_python_service_is_checked():
    assert {
        "connector",
        "dataset-api-mock",
        "federated-catalog",
        "identity-registry",
        "provenance",
    } <= set(IMAGES)


@pytest.mark.parametrize("service", IMAGES)
def test_the_lock_is_copied_and_exported_frozen(service):
    steps = _instructions(service)
    assert re.search(rf"COPY\s[^&]*services/{service}/uv\.lock", steps)
    assert "uv export --frozen" in steps and "--no-dev" in steps


@pytest.mark.parametrize("service", IMAGES)
def test_nothing_is_resolved_from_pyproject_at_build_time(service):
    steps = _instructions(service)
    assert not re.search(r"-r\s+\S*pyproject\.toml", steps)
    installs = re.findall(r"uv pip install[^&]*", steps)
    assert installs
    for install in installs:
        # Either held to the lock, or installing one distribution without deps.
        assert "-c /build/requirements.lock.txt" in install or "--no-deps" in install


@pytest.mark.parametrize("service", IMAGES)
def test_the_uv_image_is_pinned(service):
    steps = _instructions(service)
    assert "astral-sh/uv:latest" not in steps
    assert re.search(r"astral-sh/uv:\d+\.\d+\.\d+", steps)
