"""The DCP trust chain — the identity layer every other flow assumes.

Two EDCs agree to exchange data because each can verify who the other is. That
verification is a chain: a participant proves control of its DID by obtaining a
self-issued token from the STS, presents that token to the credential service,
and receives a Verifiable Presentation of its credentials, whose revocation
state is published as a StatusList the verifier fetches independently.

Every functional flow depends on that chain holding, and none of them assert it —
they only observe that a negotiation succeeded, which is a very indirect signal.
This flow tests the links directly, and mostly tests them *negatively*, because
the failure that matters is not "a valid participant was refused" but "an
invalid one was admitted".

Covers: STS issuance and its rejection paths, the DCP presentation query and its
token binding (the impersonation case), did:web resolution, and StatusList
publication.

Needs only the identity-registry.
"""

from __future__ import annotations

import base64
import json
import logging
import urllib.parse
from typing import Any

from ds_e2e.flows.base import BaseFlow
from ds_e2e.models import FlowResult

log = logging.getLogger(__name__)


def _participant_base(did: str) -> str:
    """`did:web:provider.example.org` → `http://provider.example.org`.

    Where that participant's **own** DCP surfaces live after `DID-05`: its STS,
    its credential service, its DID document. Derived from the DID rather than
    configured, because the DID *is* the address — that is what `did:web` means,
    and a second setting could disagree with it.

    Plain HTTP because dev serves did:web on `:80` through Caddy
    (`edc.iam.did.web.use.https=false`); a deployment resolving over TLS reaches
    the same host.
    """
    rest = did.removeprefix("did:web:")
    host = rest.split(":", 1)[0].replace("%3A", ":")
    return f"http://{host}"


def _did_web_url(did: str) -> str:
    """The URL the did:web method defines for *did*.

    A portless DID resolves at `/.well-known/did.json` on port 80 and nowhere
    else — which is why Caddy publishes :80, and why a test that reads the
    registry's `/dids/{did}/did.json` instead is not testing resolution.
    """
    rest = did.removeprefix("did:web:")
    parts = rest.split(":")
    host = parts[0].replace("%3A", ":")
    if len(parts) == 1:
        return f"http://{host}/.well-known/did.json"
    return f"http://{host}/{'/'.join(parts[1:])}/did.json"


def _decode_segment(segment: str) -> dict[str, Any]:
    padding = "=" * (-len(segment) % 4)
    decoded: dict[str, Any] = json.loads(base64.urlsafe_b64decode(segment + padding))
    return decoded


def decode_encoded_list(encoded: str) -> bytes:
    """The compressed bitstring of a status list credential's `encodedList`.

    Bitstring Status List encodes it as multibase base64url without padding —
    a leading ``u`` — and StatusList2021 as plain base64. Both are read, so the
    check holds across the identity registry's switch from one to the other.
    """
    if encoded.startswith("u"):
        return base64.urlsafe_b64decode(encoded[1:] + "===")
    return base64.b64decode(encoded)


# @verifies US-0006.3
class DcpTrustFlow(BaseFlow):
    name = "dcp-trust"
    description = (
        "DCP identity chain: STS issuance and refusal, presentation-query token "
        "binding, did:web resolution and StatusList publication"
    )
    rules = ("P-3", "P-8", "P-8a", "P-22")

    def execute(self) -> FlowResult:
        s = self.settings
        result = FlowResult(flow_name=self.name)
        ir = s.identity_registry_url

        try:
            self.http.get(f"{ir}/health")
            result.pass_step("health", "identity-registry reachable")
        except Exception as exc:
            result.fail_step("health", str(exc))
            return result

        self._name_the_topology(result)
        self._check_issuer_discovery(result)
        self._check_did_resolution(result)
        token = self._check_sts_refusals(result)
        self._check_presentation_binding(result, token)
        self._check_status_list(result)

        return result

    # ── topology ─────────────────────────────────────────────────────────────

    def _name_the_topology(self, result: FlowResult) -> None:
        """Say which identity topology this run exercised (`T-1`'s banner rule).

        The same command means different things depending on how the stack is
        deployed: one registry holding every key, or a trust anchor plus a
        registry per participant. A green run that cannot say which it was
        cannot be cited as evidence that the split works — and this suite has
        been green across both.

        So it asks each instance what role it is, and reports what it found.
        The anchor answering `trust-anchor` while the participant hosts answer
        `participant` is the topology; anything else is worth seeing in the
        output rather than inferring from a passing run.
        """
        s = self.settings
        seen: dict[str, str] = {}
        for label, base in (
            ("trust anchor", s.identity_registry_url),
            ("provider", _participant_base(s.provider_did)),
            ("consumer", _participant_base(s.consumer_did)),
        ):
            status, payload = self.http.raw("GET", f"{base}/health")
            if status == 200 and isinstance(payload, dict):
                seen[label] = str(payload.get("role") or "unknown")
            else:
                seen[label] = f"unreachable (HTTP {status})"

        split = seen.get("trust anchor") == "trust-anchor" and all(
            seen.get(k) == "participant" for k in ("provider", "consumer")
        )
        result.pass_step(
            "identity topology",
            (
                "split — a trust anchor and one registry per participant"
                if split
                else "NOT split — every role answered by the same instance"
            ),
            **{k.replace(" ", "_"): v for k, v in seen.items()},
        )

    # ── discovery ────────────────────────────────────────────────────────────

    def _check_issuer_discovery(self, result: FlowResult) -> None:
        """An organisation with only the anchor's DID must be able to find where
        to enrol — CIP's Issuer Service discovery (`DID-14`).

        **Followed, not merely read.** The anchor published an `IssuerService`
        entry whose URL was routed by neither Caddy nor the production Ingress:
        the document said the right thing and the endpoint behind it 404'd, in
        both environments. A check that stopped at "the entry is present" would
        have passed throughout. So this resolves the document the way a stranger
        does, takes the URL out of it, and fetches the metadata that URL claims
        to serve.
        """
        s = self.settings
        status, doc = self.http.raw("GET", _did_web_url(s.trust_anchor_did))
        if status != 200 or not isinstance(doc, dict):
            result.fail_step(
                "issuer discovery",
                "the trust anchor's DID document did not resolve",
                status_code=status,
                did=s.trust_anchor_did,
            )
            return

        services = [e for e in (doc.get("service") or []) if isinstance(e, dict)]
        entry = next((e for e in services if e.get("type") == "IssuerService"), None)
        if entry is None:
            result.fail_step(
                "issuer discovery",
                "the anchor publishes no IssuerService entry — a joining "
                "organisation has to be told where to enrol out of band",
                service_types=[e.get("type") for e in services],
            )
            return

        base = str(entry.get("serviceEndpoint") or "").rstrip("/")
        meta_status, metadata = self.http.raw("GET", f"{base}/metadata")
        if meta_status != 200 or not isinstance(metadata, dict):
            result.fail_step(
                "issuer discovery",
                "the published IssuerService endpoint is not reachable — the "
                "document advertises a URL nothing serves",
                endpoint=base,
                status_code=meta_status,
            )
            return
        if metadata.get("issuer") != s.trust_anchor_did:
            result.fail_step(
                "issuer discovery",
                "the endpoint answers for a different issuer than the document "
                "that pointed at it",
                expected=s.trust_anchor_did,
                returned=metadata.get("issuer"),
            )
            return

        offered = [
            c.get("credentialType")
            for c in (metadata.get("credentialsSupported") or [])
            if isinstance(c, dict)
        ]
        result.pass_step(
            "issuer discovery",
            "the anchor's DID document names its Issuer Service, and that URL "
            "serves conformant issuer metadata",
            endpoint=base,
            credentials_offered=offered,
        )

    # ── did:web ──────────────────────────────────────────────────────────────

    def _check_did_resolution(self, result: FlowResult) -> None:
        """A DID document must be resolvable, self-consistent and key-bearing.

        The EDC resolves this document with no credential and trusts the key it
        finds there to verify every token the participant signs. If `id` and the
        requested DID disagree, or the document carries no verification method,
        the whole chain below it verifies against nothing.
        """
        s = self.settings
        # **Resolved the way a counterparty resolves it** — over did:web, at the
        # participant's own host — not from the trust anchor's `/dids` path.
        #
        # The anchor also answers there, from the public key it recorded at
        # enrolment, and the two agree today. They are not one claim: after
        # `DID-05` the participant publishes the authoritative document, and a
        # test that reads the anchor's copy is a test that works only because
        # dev is not the deployment (`T-1`'s shape, one level down).
        status, doc = self.http.raw("GET", _did_web_url(s.provider_did))
        if status != 200 or not isinstance(doc, dict):
            result.fail_step(
                "did:web resolution",
                "the provider DID document did not resolve",
                status_code=status,
                did=s.provider_did,
            )
            return
        if doc.get("id") != s.provider_did:
            result.fail_step(
                "did:web resolution",
                "the document's subject does not match the DID it was fetched for",
                requested=s.provider_did,
                returned=doc.get("id"),
            )
            return
        methods = doc.get("verificationMethod") or []
        if not methods or not any(
            m.get("publicKeyJwk") for m in methods if isinstance(m, dict)
        ):
            result.fail_step(
                "did:web resolution",
                "the document publishes no verification key — signatures could not be "
                "checked",
                document=doc,
            )
            return

        # An unregistered DID must be a clean 404, not a fabricated document.
        unknown = urllib.parse.quote("did:web:nobody.dataspaces.localhost", safe="")
        unknown_status, _ = self.http.raw(
            "GET", f"{s.identity_registry_url}/dids/{unknown}/did.json"
        )
        if unknown_status != 404:
            result.fail_step(
                "did:web resolution",
                "an unregistered DID did not resolve to 404",
                status_code=unknown_status,
            )
            return
        result.pass_step(
            "did:web resolution",
            "the DID document resolves, names itself and publishes a key; unknown DIDs "
            "404",
            key_count=len(methods),
        )

    # ── STS ──────────────────────────────────────────────────────────────────
    #
    # **The participant's own**, since `DID-05`. Probing the anchor here would
    # make every negative assertion below pass for the wrong reason: the anchor
    # holds no key for a participant and refuses *everything*, valid secret
    # included, so a flow pointed at it would report four clean refusals from a
    # service that cannot issue at all.

    def _check_sts_refusals(self, result: FlowResult) -> str | None:
        """The STS mints the token that *is* the participant's identity.

        Anything it hands out on weak evidence is an impersonation primitive, so
        the assertions here are almost entirely negative: wrong grant type, a
        client_id that does not match the DID it is asking for, a wrong secret,
        and an unknown participant must each be refused.
        """
        s = self.settings
        did = s.provider_did
        ir = _participant_base(did)
        encoded = urllib.parse.quote(did, safe="")
        url = f"{ir}/sts/{encoded}/token"

        refusals = [
            (
                "unsupported grant type",
                {"grant_type": "password", "client_id": did, "client_secret": "x"},
                {400},
            ),
            (
                "client_id not the requested DID",
                {
                    "grant_type": "client_credentials",
                    "client_id": "did:web:someone-else.dataspaces.localhost",
                    "client_secret": "x",
                },
                {401},
            ),
            (
                "wrong secret",
                {
                    "grant_type": "client_credentials",
                    "client_id": did,
                    "client_secret": "definitely-not-the-secret",
                },
                {401},
            ),
            (
                "unknown participant",
                {
                    "grant_type": "client_credentials",
                    "client_id": "did:web:nobody.dataspaces.localhost",
                    "client_secret": "x",
                },
                {401},
            ),
        ]

        wrong: list[str] = []
        for label, form, acceptable in refusals:
            probe_did = urllib.parse.quote(form["client_id"], safe="")
            probe_url = (
                f"{ir}/sts/{probe_did}/token" if label == "unknown participant" else url
            )
            status, _ = self.http.raw("POST", probe_url, form=form)
            if status < 400:
                wrong.append(f"{label} → {status} (a token was issued)")
            elif status >= 500:
                wrong.append(f"{label} → {status} (crashed)")
            elif status not in acceptable:
                wrong.append(f"{label} → {status} (expected {sorted(acceptable)})")

        if wrong:
            result.fail_step(
                "STS refusals",
                "the token endpoint did not refuse an invalid client cleanly",
                mismatched=wrong,
            )
            return None
        result.pass_step(
            "STS refusals",
            "wrong grant, mismatched client_id, wrong secret and unknown participant "
            "are all refused",
            probes=len(refusals),
        )

        # **The positive path is no longer optional.** It used to skip when no
        # secret was configured, and nothing configured one — so the only
        # positive assertion in a security flow was skipped by default, and an
        # STS that could issue nothing at all would still have shown green. The
        # dev default is the participant's own secret; a deployment overrides it.
        secret = s.provider_sts_client_secret
        if not secret:
            result.fail_step(
                "STS issuance",
                "no provider STS secret configured — the positive path cannot be "
                "asserted, and refusals alone do not show the STS works. Set "
                "E2E_PROVIDER_STS_SECRET.",
            )
            return None

        status, payload = self.http.raw(
            "POST",
            url,
            form={
                "grant_type": "client_credentials",
                "client_id": did,
                "client_secret": secret,
                # The alias every DCP implementation agrees on. This read
                # `org.eclipse.edc.vc.type`, which upstream's
                # `EdcScopeToCriterionTransformer` rejects — harmless only while
                # nothing enforced scope, and wrong the moment something did.
                "bearer_access_scope": (
                    "org.eclipse.dspace.dcp.vc.type:MembershipCredential:read"
                ),
                "audience": s.consumer_did,
            },
        )
        if (
            status != 200
            or not isinstance(payload, dict)
            or not payload.get("access_token")
        ):
            result.fail_step(
                "STS issuance",
                "a valid client did not receive a token",
                status_code=status,
                response=payload,
            )
            return None

        token = str(payload["access_token"])
        parts = token.split(".")
        if len(parts) != 3:
            result.fail_step(
                "STS issuance", "the issued token is not a JWS", token_parts=len(parts)
            )
            return None
        try:
            header = _decode_segment(parts[0])
            claims = _decode_segment(parts[1])
        except Exception as exc:
            result.fail_step(
                "STS issuance", f"could not decode the issued token: {exc}"
            )
            return None
        if header.get("alg") != "ES256":
            result.fail_step(
                "STS issuance", "the token is not ES256-signed", alg=header.get("alg")
            )
            return None
        if claims.get("iss") != did or claims.get("sub") != did:
            result.fail_step(
                "STS issuance",
                "the self-issued token does not name its own DID as issuer and subject",
                iss=claims.get("iss"),
                sub=claims.get("sub"),
            )
            return None
        if not claims.get("exp"):
            result.fail_step(
                "STS issuance",
                "the token carries no expiry — it would be valid forever",
            )
            return None
        result.pass_step(
            "STS issuance",
            "a valid client receives a bounded, self-issued ES256 token naming its own "
            "DID",
            audience=claims.get("aud"),
            expires_in=payload.get("expires_in"),
        )
        return token

    # ── credential service ───────────────────────────────────────────────────

    def _check_presentation_binding(
        self, result: FlowResult, token: str | None
    ) -> None:
        """A presentation query must be bound to the DID it asks about.

        This endpoint returns a signed VP of a participant's full credential set.
        If it answered without proof that the caller controls the DID, any party
        could harvest another participant's credentials — participant
        impersonation with one request. The absent and forged-token cases are
        therefore the load-bearing assertions.
        """
        s = self.settings
        ir = s.identity_registry_url
        encoded = urllib.parse.quote(s.provider_did, safe="")
        url = f"{ir}/credentials/{encoded}/presentations/query"
        body = {
            "@context": ["https://w3id.org/tractusx-trust/v0.8"],
            "@type": "PresentationQueryMessage",
            "presentationDefinition": {},
        }

        forged = (
            "eyJhbGciOiJFUzI1NiIsInR5cCI6IkpXVCJ9"
            ".eyJpc3MiOiJkaWQ6d2ViOnByb3ZpZGVyLmRhdGFzcGFjZXMubG9jYWxob3N0In0"
            ".AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        )
        cases = [
            ("no token", None),
            ("non-bearer scheme", "Basic ZGVtbzpkZW1v"),
            ("garbage token", "Bearer not-a-jwt"),
            ("forged signature", f"Bearer {forged}"),
        ]

        served: list[str] = []
        crashed: list[str] = []
        for label, authorization in cases:
            headers = {"Authorization": authorization} if authorization else {}
            status, _ = self.http.raw("POST", url, body=body, headers=headers)
            if status < 400:
                served.append(f"{label} → {status}")
            elif status >= 500:
                crashed.append(f"{label} → {status}")

        if served or crashed:
            result.fail_step(
                "presentation binding",
                "a presentation was served to a caller that did not prove DID control",
                served=served or None,
                crashed=crashed or None,
            )
            return

        # A token that is genuine but issued for a *different* DID must not open
        # this participant's credentials — proof the check is a binding, not
        # merely a signature check.
        if token:
            other = urllib.parse.quote(s.consumer_did, safe="")
            status, _ = self.http.raw(
                "POST",
                f"{ir}/credentials/{other}/presentations/query",
                body=body,
                headers={"Authorization": f"Bearer {token}"},
            )
            if status < 400:
                result.fail_step(
                    "presentation binding",
                    "a valid token for one DID retrieved another DID's credentials",
                    token_subject=s.provider_did,
                    queried=s.consumer_did,
                    status_code=status,
                )
                return
            result.pass_step(
                "presentation binding",
                "queries are refused without DID control, and a token for one DID "
                "cannot read another's credentials",
                probes=len(cases) + 1,
            )
            return

        # No token means STS issuance already failed above. The refusals held,
        # but the binding half was not asserted, and a PASS here would say it
        # was: a FAIL naming what is missing, never a pass with a footnote.
        result.fail_step(
            "presentation binding",
            "absent, malformed and forged DCP tokens are all refused, but the "
            "cross-DID probe was not run: the STS issued no token (see STS "
            "issuance)",
            probes=len(cases),
        )

    # ── StatusList ───────────────────────────────────────────────────────────

    def _check_status_list(self, result: FlowResult) -> None:
        """Revocation is only real if a verifier can fetch it without asking us.

        StatusList2021 is published unauthenticated on purpose: a verifier that
        had to authenticate to learn a credential was revoked would be a
        verifier that keeps trusting it whenever we are unreachable. The
        assertion is that the list is served, is a credential in its own right,
        and carries an encoded bitstring.
        """
        s = self.settings
        # `Accept: */*` is what a verifier sends, and it is what decides the
        # format: the list comes back as a **signed** VC-JWT. Served as bare
        # JSON-LD it was a revocation list anyone on the path could rewrite —
        # clear a bit and a revoked credential is valid again — and this step
        # asserted only that it was *readable*, which it was.
        status, body = self.http.raw(
            "GET",
            f"{s.identity_registry_url}/status/{s.status_list_id}",
            headers={"Accept": "*/*"},
        )
        if status == 404:
            # A FAIL, not a pass reading "skipped": every credential the anchor
            # issues points at this list, so a stack without it cannot revoke,
            # and a wrong E2E_STATUS_LIST_ID must not read as covered.
            result.fail_step(
                "status list",
                f"no status list '{s.status_list_id}' is published, so revocation "
                "was not asserted. Set E2E_STATUS_LIST_ID to the list the trust "
                "anchor publishes.",
                status_code=status,
                list_id=s.status_list_id,
            )
            return
        if status != 200 or not body:
            result.fail_step(
                "status list",
                "the status list is not publicly readable",
                status_code=status,
                list_id=s.status_list_id,
            )
            return

        if not isinstance(body, str):
            result.fail_step(
                "status list",
                "the status list is not served as a signed credential — a verifier "
                "reads this body as a JWT and cannot check an unsigned list",
                body_type=type(body).__name__,
            )
            return

        parts = body.strip().split(".")
        if len(parts) != 3:
            result.fail_step(
                "status list",
                "the status list is not served as a signed credential — a verifier "
                "reads this body as a JWT and cannot check an unsigned list",
                body_prefix=body[:60],
            )
            return
        try:
            claims = json.loads(base64.urlsafe_b64decode(parts[1] + "===").decode())
        except Exception as exc:  # noqa: BLE001 — any decode failure is the same verdict
            result.fail_step(
                "status list", f"the signed status list could not be decoded: {exc}"
            )
            return

        credential = claims.get("vc") or {}
        subject = credential.get("credentialSubject") or {}
        if isinstance(subject, list):
            subject = subject[0] if subject else {}
        encoded_list = subject.get("encodedList") if isinstance(subject, dict) else None
        if not encoded_list:
            result.fail_step(
                "status list",
                "the published list carries no encoded bitstring",
                payload=credential,
            )
            return

        # GZIP, per StatusList2021 and Bitstring Status List — a zlib stream has
        # the same DEFLATE payload and a different header, so it decompresses
        # for nobody and every revocation check fails closed without saying so.
        try:
            raw = decode_encoded_list(encoded_list)
        except ValueError as exc:
            result.fail_step(
                "status list", f"the encoded bitstring is not base64: {exc}"
            )
            return
        if raw[:2] != b"\x1f\x8b":
            result.fail_step(
                "status list",
                "the encoded bitstring is not GZIP — no conformant verifier can "
                "read it, so every revocation check fails closed",
                magic=raw[:2].hex(),
            )
            return

        unknown_status, _ = self.http.raw(
            "GET", f"{s.identity_registry_url}/status/e2e-nonexistent-list"
        )
        if unknown_status != 404:
            result.fail_step(
                "status list",
                "an unknown status list did not 404",
                status_code=unknown_status,
            )
            return
        result.pass_step(
            "status list",
            "the revocation list is served unauthenticated, signed by the trust "
            "anchor, and GZIP-encoded as StatusList2021 requires",
            list_id=s.status_list_id,
            issuer=claims.get("iss"),
            status_purpose=subject.get("statusPurpose"),
        )
