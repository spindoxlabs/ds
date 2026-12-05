"""Every container built from a ds image states `DS_ENV`, migrations included.

**The defect.** The `connector-db-init-*` and `provenance-db-init-*` services ran
`alembic upgrade head` with no `DS_ENV`, while the service each one migrates for
declared `DS_ENV: ${DS_ENV:-}`. Unset is production (`ds_auth` ProductionGuard),
so connector migration `0015` refused the dev at-rest keys the service itself
was running with, and a local stack could not reach head: the init container
failed and its connector stayed on the old schema.

**Why this lives here.** Like `test_build_covers_every_stack`, the invariant spans
every compose file and belongs to no single service.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]

#: Compose files that build no ds image: they build the external dataset-api and
#: rec-registry from sibling checkouts, which read their own environment variables.
NOT_DS_IMAGES = {"docker-compose.dataset-api.yml"}


def _ds_built_services() -> list[tuple[str, str, dict]]:
    found = []
    for path in sorted(ROOT.glob("docker-compose*.yml")):
        if path.name in NOT_DS_IMAGES:
            continue
        compose = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for name, service in (compose.get("services") or {}).items():
            build = service.get("build")
            dockerfile = build.get("dockerfile", "") if isinstance(build, dict) else ""
            if dockerfile.startswith("services/"):
                found.append((path.name, name, service))
    return found


def test_the_compose_files_build_ds_images():
    names = {name for _, name, _ in _ds_built_services()}
    assert {"connector-db-init-rec", "ds-connector-rec"} <= names


@pytest.mark.parametrize(
    "compose,name,service",
    [pytest.param(*s, id=f"{s[0]}:{s[1]}") for s in _ds_built_services()],
)
def test_it_states_ds_env_as_its_service_does(compose, name, service):
    """`DS_ENV: ${DS_ENV:-}`: no dev default in compose, the Taskfile supplies it."""
    environment = service.get("environment") or {}
    if isinstance(environment, list):
        environment = dict(e.split("=", 1) for e in environment if "=" in e)
    assert environment.get("DS_ENV") == "${DS_ENV:-}", f"{compose}: {name}"
