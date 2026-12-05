"""An admin superset names the audience of the service it administers (ADR-0026).

`identity-registry.admin` satisfies the permission check of every
`identity-registry.*` route, and some of those routes also check that the token
was minted for the registry (`ds_auth.audience.audience_bound`). The scope
carried no audience, so its holder passed the first check and failed the
second at every audience-bound route: on a freshly imported realm the e2e
harness could not issue a subject or add a membership (`403 … its aud does not
name 'svc-ds-identity-registry'`). The rule pinned here: a `{service}.admin`
scope declares the one audience its service's own scopes declare.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

KEYCLOAK = Path(__file__).resolve().parents[3] / "services" / "keycloak"


def _scopes() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for name in ("clients.yaml", "clients.dataspaces.yaml"):
        document = yaml.safe_load((KEYCLOAK / name).read_text(encoding="utf-8"))
        for scope in document.get("scopes") or []:
            found[scope["name"]] = scope
    return found


SCOPES = _scopes()


def _family_audiences(admin: str) -> set[str]:
    prefix = admin.removesuffix(".admin")
    return {
        scope["audience"]
        for name, scope in SCOPES.items()
        if name.startswith(prefix + ".") and name != admin and scope.get("audience")
    }


#: Every `{service}.admin` whose service has audience-bound scopes.
BOUND_ADMIN = sorted(
    name for name in SCOPES if name.endswith(".admin") and _family_audiences(name)
)


def test_both_ds_supersets_administer_audience_bound_services():
    assert {"identity-registry.admin", "connector.admin"} <= set(BOUND_ADMIN)


@pytest.mark.parametrize("admin", BOUND_ADMIN)
def test_an_admin_scope_names_its_services_audience(admin):
    audiences = _family_audiences(admin)
    assert len(audiences) == 1, audiences
    assert SCOPES[admin].get("audience") == audiences.pop()
