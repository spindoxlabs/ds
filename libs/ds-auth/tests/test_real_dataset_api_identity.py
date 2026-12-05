"""The real dataset API's identity can administer the dataset API it runs as.

`docker-compose.dataset-api.yml` runs the real dataset API against this realm:
it validates every token against `CELINE_OIDC_AUDIENCE` and authenticates as
`CELINE_OIDC_CLIENT_ID`, which is also what its own `dataset-cli import
catalogue` uses (`fixtures/seed.sh`). The realm granted that client neither
`dataset.admin` nor that audience, so the seed's catalogue import died on
`401 Audience doesn't match` and no flow needing the real data plane could run.
A host realm grants both (celine-policies `clients.ds-host.yaml`); the realm ds
owns must say the same.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
KEYCLOAK = ROOT / "services" / "keycloak"


def _environment() -> dict[str, str]:
    compose = yaml.safe_load(
        (ROOT / "docker-compose.dataset-api.yml").read_text(encoding="utf-8")
    )
    return compose["services"]["dataset-api-real"]["environment"]


def _grants(client_id: str) -> tuple[set[str], set[str]]:
    scopes: set[str] = set()
    audiences: set[str] = set()
    for name in ("clients.yaml", "clients.dataspaces.yaml"):
        document = yaml.safe_load((KEYCLOAK / name).read_text(encoding="utf-8"))
        for client in document.get("clients") or []:
            if client.get("client_id") == client_id:
                scopes |= set(client.get("default_scopes") or [])
                audiences |= set(client.get("extra_audiences") or [])
    return scopes, audiences


ENV = _environment()


def test_the_service_names_its_identity_and_audience():
    assert ENV["CELINE_OIDC_CLIENT_ID"] == "svc-ds-dataset-api"
    assert ENV["CELINE_OIDC_AUDIENCE"] == "svc-dataset-api"


def test_its_identity_carries_the_audience_it_validates():
    _, audiences = _grants(ENV["CELINE_OIDC_CLIENT_ID"])
    assert ENV["CELINE_OIDC_AUDIENCE"] in audiences


def test_its_identity_may_import_its_catalogue():
    scopes, _ = _grants(ENV["CELINE_OIDC_CLIENT_ID"])
    assert "dataset.admin" in scopes


def test_it_still_reaches_the_connector():
    scopes, audiences = _grants(ENV["CELINE_OIDC_CLIENT_ID"])
    assert "connector.internal" in scopes
    assert "svc-ds-connector" in audiences
