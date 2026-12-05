"""Every unit's `uv.lock` records the version its `pyproject.toml` declares.

`task release` stamps one version into every unit's `pyproject.toml`
(`releaserc.toml`, `version_toml`). Without re-locking, each lock kept the
previous one for the unit itself and for every ds lib it takes by path, so the
next `uv run` rewrote it — a dirty tree nobody changed — and `uv sync --locked`
refused it. `build_command` re-locks in the release; this pins the result without
running uv, so it holds offline.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
LOCKS = sorted([*ROOT.glob("libs/*/uv.lock"), *ROOT.glob("services/*/uv.lock")])
RELEASERC = ROOT / "releaserc.toml"


def _version(unit: Path) -> tuple[str, str]:
    project = tomllib.loads((unit / "pyproject.toml").read_text())["project"]
    return project["name"], project["version"]


#: Every ds unit's distribution name → the version its pyproject declares.
DECLARED = dict(_version(lock.parent) for lock in LOCKS)


def test_there_are_locks_to_check():
    assert len(LOCKS) >= 9


@pytest.mark.parametrize("lock", LOCKS, ids=lambda p: str(p.parent.relative_to(ROOT)))
def test_a_lock_records_each_ds_unit_at_its_declared_version(lock):
    packages = tomllib.loads(lock.read_text())["package"]
    stale = {
        p["name"]: (p["version"], DECLARED[p["name"]])
        for p in packages
        if p["name"] in DECLARED
        and ("editable" in p["source"] or "directory" in p["source"])
        and p["version"] != DECLARED[p["name"]]
    }
    assert not stale, f"locked → declared: {stale}"


def test_the_release_relocks_every_unit_it_stamps():
    config = tomllib.loads(RELEASERC.read_text())["semantic_release"]
    stamped = {entry.split("/pyproject.toml")[0] for entry in config["version_toml"]}
    locked = {str(lock.parent.relative_to(ROOT)) for lock in LOCKS}
    assert stamped <= locked
    command = config["build_command"]
    assert "libs/*/uv.lock services/*/uv.lock" in command
    assert "uv lock" in command and "git add" in command
    assert "--upgrade" not in command
