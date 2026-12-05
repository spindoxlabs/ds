"""Test-token minting.

The key is a per-run random one, not a literal. It is deliberately *irrelevant*:
the suite runs with no issuer configured and `PROVENANCE_OIDC_INSECURE_DEV`
defaulted true, so `ds_auth.verify_token` decodes without checking the signature.
Two consequences worth stating rather than leaving to be discovered:

- **A green run here proves authorization, not authentication.** These tests pin
  which scope reaches which route. That signatures are verified once an issuer
  *is* configured is `libs/ds-auth`'s own suite; the posture this suite runs
  under is asserted in `test_lifespan.py`.
- A shared literal (`"secret"`) invited exactly the opposite reading, and warned
  on every call besides — a 6-byte HMAC key is below the RFC 7518 minimum.
"""

import secrets
import time

import jwt as pyjwt

#: Random per run, so nothing can come to depend on the value.
_TEST_SIGNING_KEY = secrets.token_hex(32)


def make_headers(scope: str = "provenance.write provenance.read") -> dict:
    # `exp` is not decoration. `ds_auth.verify_token` checks expiry even with no
    # issuer configured — signature and audience are the only checks the
    # `insecure_dev` path skips — so a token without it is refused, and Keycloak
    # has never minted one.
    now = int(time.time())
    token = pyjwt.encode(
        {
            "scope": scope,
            "sub": "test",
            "preferred_username": "service-account-svc-ds-provenance",
            # Minted for this service: the write routes are audience-bound
            # (ADR-0026).
            "aud": "svc-ds-provenance",
            "iat": now,
            "exp": now + 300,
        },
        _TEST_SIGNING_KEY,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def make_operator_headers(
    organisation: str = "holder-org",
    groups: tuple[str, ...] = ("/ds-participant-admin",),
) -> dict:
    """A person's token: an operator seat inside one organisation (ADR-0023).

    `provenance.read` comes from the seat, and the organisation is what the
    operator-view filter (`L-19`) asks the membership registry about.
    """
    now = int(time.time())
    token = pyjwt.encode(
        {
            "sub": f"operator-of-{organisation}",
            "preferred_username": f"operator@{organisation}.example.org",
            "organization": {organisation: {"groups": list(groups)}},
            "iat": now,
            "exp": now + 300,
        },
        _TEST_SIGNING_KEY,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


class FakeMembershipLookup:
    """`services.visibility.MembershipLookup` without a registry.

    ``rosters`` maps an organisation to its members. ``asked`` records every
    (organisation, subject) question, so a test can show who was never asked.
    """

    def __init__(self, rosters: dict[str, set[str]]) -> None:
        self.rosters = rosters
        self.asked: list[tuple[str, str]] = []
        self.tokens: list[str] = []

    async def members(self, token, caller, organisations, dids):
        self.tokens.append(token)
        found = set()
        for org in organisations:
            for did in dids:
                self.asked.append((org, did))
                if did in self.rosters.get(org, set()):
                    found.add(did)
        return found
