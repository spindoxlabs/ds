"""Maps connector events to PROV-O domain events and emits them."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from ds_auth import Principal

from ..clients.provenance import ProvenanceClient

log = logging.getLogger(__name__)


def acting_principal(
    principal: Principal | None, *, on_behalf_of: str | None = None
) -> dict | None:
    """Render a verified caller as the `acted_by` block of a provenance event.

    Built from the **verified** `Principal` — never from a header or a body field —
    so the record cannot be authored by the party it names.

    Deliberately narrow: the opaque `sub`, the issuer that gives it meaning, whether
    it was a machine, and the owner the caller claimed to act for. No email, no
    username, no display name. The rest of the provenance model keeps to codes,
    pseudonymous identifiers and hashes, and an audit trail is not a reason to start
    storing people's names.
    """
    if principal is None:
        return None
    if not principal.subject:
        # The token authenticated and authorised, and identifies nobody. In
        # Keycloak this means the client is missing the `basic` client scope, which
        # is what puts `sub` in an *access* token — so the act is recorded as having
        # been performed by "". Loud, because a blank attribution is worse than an
        # absent one: it looks answered.
        log.error(
            "provenance attribution has no subject — the token carries no `sub`. "
            "Add the `basic` client scope to the login client; until then this act "
            "is unattributable."
        )
    issuer = principal.claims.get("iss") if isinstance(principal.claims, dict) else None
    return {
        "subject": principal.subject,
        "issuer": issuer if isinstance(issuer, str) else None,
        "on_behalf_of": on_behalf_of,
        "is_service": principal.is_service,
        # Which client acted, for a service — an organisation's client above
        # all (DSSC-XCT-09). A person's client says nothing about them.
        "client_id": principal.client_id if principal.is_service else None,
    }


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _decision_context(
    decided_by: str | None,
    collector: str | None,
    keys_supplied: bool | None,
    acted_by: dict | None,
) -> dict:
    """Who decided a consent, and through whom — only the keys that are set.

    Omitted when absent, so an event from a path that records none of it is the
    same payload it always was (and keeps its derived event id). ``collector`` is
    an organisation DID, passed verbatim — never through ``_did``. Keys are
    **never** carried: only whether some were supplied (plan
    `a-collector-registers-consent-at-the-holder`, decision 4).
    """
    context: dict = {}
    if decided_by is not None:
        context["decided_by"] = decided_by
    if collector is not None:
        context["collector"] = collector
    if keys_supplied is not None:
        context["keys_supplied"] = keys_supplied
    if acted_by is not None:
        context["acted_by"] = acted_by
    return context


#: The ledger key of an organisation acting as itself (`Principal.actor`).
ORG_ACTOR_PREFIX = "org:"


def _did(value: str | None) -> str | None:
    """A participant name as a DID — and never an organisation actor.

    A bare name becomes ``did:web:<name>``, which was right for ``provider`` and
    wrong for ``org:did:web:…``: that would record a person-shaped agent named
    ``did:web:org:did:web:…``. An organisation's act is attributed through
    ``acted_by`` instead, so its ledger key yields no DID here.
    """
    if not value or value.startswith(ORG_ACTOR_PREFIX):
        return None
    if value.startswith("did:"):
        return value
    return f"did:web:{value}"


class ProvBridge:
    def __init__(self, client: ProvenanceClient, participant_id: str):
        self._prov = client
        self._participant_id = participant_id

    async def catalogue_published(
        self,
        data_product_id: str,
        title: str | None = None,
        description: str | None = None,
        event_id: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "CataloguePublished",
                "event_id": event_id,
                "occurred_at": _now(),
                "data_product_id": data_product_id,
                "provider_did": _did(self._participant_id),
                "title": title,
                "description": description,
                "acted_by": acted_by,
            }
        )

    async def catalogue_withdrawn(
        self,
        data_product_id: str,
        reason: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        """A dataset this connector published is no longer on offer (`ADR-0017`).

        ``data_product_id`` is the **EDC asset id**, the same argument
        :meth:`catalogue_published` is given, because the two events have to name
        one entity — the graph invalidates the node the publication generated, or
        it invalidates a node nobody has heard of.

        **No `event_id`, deliberately, and that is the difference from the
        publish.** A sync republishes everything every run, so
        `CataloguePublished` pins `sync:<asset id>` to keep a healthy re-run from
        writing a second publication of the same dataset. A withdrawal happens
        once — the next sync cannot see an asset EDC no longer holds — and a
        dataset that is re-declared and later withdrawn again *is* a second
        withdrawal. A stable key would swallow it as a duplicate (`L-4`), so the
        content hash, which includes `occurred_at`, is the honest key here.
        """
        await self._prov.emit_event(
            {
                "event_type": "CatalogueWithdrawn",
                "occurred_at": _now(),
                "data_product_id": data_product_id,
                "provider_did": _did(self._participant_id),
                "reason": reason,
                "acted_by": acted_by,
            }
        )

    async def catalog_viewed(
        self,
        provider_id: str,
        consumer_id: str | None = None,
        user_id: str | None = None,
        counter_party_address: str | None = None,
        dataset_count: int | None = None,
        event_id: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "CatalogViewed",
                "event_id": event_id,
                "occurred_at": _now(),
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "counter_party_address": counter_party_address,
                "dataset_count": dataset_count,
            }
        )

    async def access_requested(
        self,
        request_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        user_id: str | None,
        purpose: list[str] | None = None,
        offer_id: str | None = None,
        event_id: str | None = None,
        declared_purpose: list[str] | None = None,
        declared_from: datetime | None = None,
        declared_until: datetime | None = None,
        justification_ref: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        """``purpose`` is what the offer permits; ``declared_purpose`` is what
        the consumer said it wanted. Keeping them apart is the point: collapsing
        them would make an offer's permissions look like a consumer's statement.

        Every field here stays codes, IRIs and references — ``justification_ref``
        is an opaque external id, never the justification text itself.
        """
        await self._prov.emit_event(
            {
                "event_type": "AccessRequested",
                "event_id": event_id or f"access-request:{request_id}",
                "occurred_at": _now(),
                "request_id": request_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "purpose": purpose or [],
                "offer_id": offer_id,
                "declared_purpose": declared_purpose or [],
                "declared_from": declared_from.isoformat() if declared_from else None,
                "declared_until": declared_until.isoformat()
                if declared_until
                else None,
                "justification_ref": justification_ref,
                "acted_by": acted_by,
            }
        )

    async def negotiation_started(
        self,
        negotiation_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        user_id: str | None = None,
        offer_id: str | None = None,
        event_id: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "NegotiationStarted",
                "event_id": event_id or f"negotiation-started:{negotiation_id}",
                "occurred_at": _now(),
                "negotiation_id": negotiation_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "offer_id": offer_id,
                "acted_by": acted_by,
            }
        )

    async def negotiation_finalized(
        self,
        negotiation_id: str,
        agreement_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        user_id: str | None = None,
        event_id: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "NegotiationFinalized",
                "event_id": event_id or f"negotiation-finalized:{negotiation_id}",
                "occurred_at": _now(),
                "negotiation_id": negotiation_id,
                "agreement_id": agreement_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
            }
        )

    async def negotiation_terminated(
        self,
        negotiation_id: str,
        data_product_id: str | None = None,
        provider_id: str | None = None,
        consumer_id: str | None = None,
        user_id: str | None = None,
        reason: str | None = None,
        event_id: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "NegotiationTerminated",
                "event_id": event_id or f"negotiation-terminated:{negotiation_id}",
                "occurred_at": _now(),
                "negotiation_id": negotiation_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "reason": reason,
            }
        )

    async def contract_agreement_signed(
        self,
        agreement_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        policy_hash: str | None = None,
        event_id: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "ContractAgreementSigned",
                "event_id": event_id or agreement_id,
                "occurred_at": _now(),
                "agreement_id": agreement_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "policy_hash": policy_hash,
            }
        )

    async def transfer_started(
        self,
        transfer_id: str,
        agreement_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        user_id: str | None = None,
        event_id: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "TransferStarted",
                "event_id": event_id or f"transfer-started:{transfer_id}",
                "occurred_at": _now(),
                "transfer_id": transfer_id,
                "agreement_id": agreement_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "acted_by": acted_by,
            }
        )

    async def data_transfer_completed(
        self,
        transfer_id: str,
        agreement_id: str,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        bytes_transferred: int | None = None,
        derived_dataset_iri: str | None = None,
        event_id: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "DataTransferCompleted",
                "event_id": event_id or transfer_id,
                "occurred_at": _now(),
                "transfer_id": transfer_id,
                "agreement_id": agreement_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "bytes_transferred": bytes_transferred,
                "derived_dataset_iri": derived_dataset_iri,
            }
        )

    async def query_executed(
        self,
        data_product_id: str,
        provider_id: str | None = None,
        consumer_id: str | None = None,
        user_id: str | None = None,
        subject_id: str | None = None,
        agreement_id: str | None = None,
        transfer_id: str | None = None,
        row_count: int | None = None,
        authorized_subject_ids: list[str] | None = None,
        event_id: str | None = None,
        decision_ref: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        purpose: list[str] | None = None,
        served_subject_ids: list[str] | None = None,
        unattributed_key_count: int | None = None,
    ) -> None:
        # ADR-0031: written only when set, so a data plane that states none of
        # them keeps the payload — and the derived event id — it had before.
        read = {
            "outcome": outcome,
            "reason": reason,
            "purpose": purpose,
            "served_subject_ids": served_subject_ids,
            "unattributed_key_count": unattributed_key_count,
        }
        await self._prov.emit_event(
            {
                "event_type": "QueryExecuted",
                "event_id": event_id,
                "occurred_at": _now(),
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "user_did": _did(user_id),
                "subject_id": subject_id,
                "agreement_id": agreement_id,
                "transfer_id": transfer_id,
                "row_count": row_count,
                "authorized_subject_ids": authorized_subject_ids,
                # Only when the PEP echoed one, so an event from a PEP that
                # predates it keeps the payload (and derived id) it had.
                **({"decision_ref": decision_ref} if decision_ref else {}),
                **{k: v for k, v in read.items() if v is not None},
            }
        )

    async def access_revoked(
        self,
        data_product_id: str,
        provider_id: str,
        consumer_id: str,
        subject_id: str | None,
        agreement_id: str | None = None,
        transfer_id: str | None = None,
        reason: str | None = None,
        event_id: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "AccessRevoked",
                "event_id": event_id,
                "occurred_at": _now(),
                "agreement_id": agreement_id,
                "transfer_id": transfer_id,
                "data_product_id": data_product_id,
                "provider_did": _did(provider_id),
                "consumer_did": _did(consumer_id),
                "subject_id": subject_id,
                "reason": reason,
                "acted_by": acted_by,
            }
        )

    # ── Consent & disclosure (Block C) ────────────────────────────────────────
    #
    # These carry codes, DIDs and hashes only, never PII. ``consumer_id`` may be
    # the scoped wildcard "*"; it is passed through verbatim rather than through
    # ``_did`` so the provenance record keeps the same token the consent row holds.

    async def consent_granted(
        self,
        subject_id: str,
        dataset_id: str,
        consumer_id: str | None = None,
        offer_id: str | None = None,
        purpose: list[str] | None = None,
        recipient: str | None = None,
        recipient_role: str | None = None,
        legal_basis: dict | None = None,
        event_id: str | None = None,
        decided_by: str | None = None,
        collector: str | None = None,
        keys_supplied: bool | None = None,
        acted_by: dict | None = None,
        keys_digest: str | None = None,
        assertion_ref: str | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "ConsentGranted",
                "event_id": event_id,
                "occurred_at": _now(),
                "subject_id": _did(subject_id),
                "dataset_id": dataset_id,
                "consumer_did": consumer_id,
                "offer_id": offer_id,
                "purpose": purpose or [],
                "recipient": recipient,
                "recipient_role": recipient_role,
                "legal_basis": legal_basis,
                **_decision_context(decided_by, collector, keys_supplied, acted_by),
                # ADR-0027 — digests only, and only when there is something to
                # digest, so a keyless grant's payload is what it always was.
                **({"keys_digest": keys_digest} if keys_digest else {}),
                **({"assertion_ref": assertion_ref} if assertion_ref else {}),
            }
        )

    async def key_suspension(
        self,
        *,
        action: str,
        keys_digest: str,
        subject_id: str | None = None,
        reason: str | None = None,
        grants_affected: int | None = None,
        assertion_ref: str | None = None,
        collector: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        """The holder took a key out of its served set, or a newer assertion put
        it back (ADR-0027). Never the key: its digest."""
        await self._prov.emit_event(
            {
                "event_type": "KeySuspension",
                "occurred_at": _now(),
                "action": action,
                "provider_did": _did(self._participant_id),
                "subject_id": _did(subject_id),
                "keys_digest": keys_digest,
                "reason": reason,
                "grants_affected": grants_affected,
                "assertion_ref": assertion_ref,
                "collector": collector,
                "acted_by": acted_by,
            }
        )

    async def consent_revoked(
        self,
        subject_id: str,
        dataset_id: str,
        consumer_id: str | None = None,
        offer_id: str | None = None,
        purpose: list[str] | None = None,
        recipient: str | None = None,
        recipient_role: str | None = None,
        reason: str | None = None,
        event_id: str | None = None,
        decided_by: str | None = None,
        collector: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "ConsentRevoked",
                "event_id": event_id,
                "occurred_at": _now(),
                "subject_id": _did(subject_id),
                "dataset_id": dataset_id,
                "consumer_did": consumer_id,
                "offer_id": offer_id,
                "purpose": purpose or [],
                "recipient": recipient,
                "recipient_role": recipient_role,
                "reason": reason,
                **_decision_context(decided_by, collector, None, acted_by),
            }
        )

    async def data_ingested(
        self,
        dataset_id: str,
        provider_id: str | None = None,
        source_ref: str | None = None,
        record_count: int | None = None,
        consent_snapshot_hash: str | None = None,
        agreement_ref: str | None = None,
        event_id: str | None = None,
        acted_by: dict | None = None,
    ) -> None:
        await self._prov.emit_event(
            {
                "event_type": "DataIngested",
                "event_id": event_id,
                "occurred_at": _now(),
                "dataset_id": dataset_id,
                "provider_did": _did(provider_id),
                "source_ref": source_ref,
                "record_count": record_count,
                "consent_snapshot_hash": consent_snapshot_hash,
                "agreement_ref": agreement_ref,
                "acted_by": acted_by,
            }
        )

    async def data_disclosed(
        self,
        dataset_id: str,
        consent_snapshot_hash: str,
        recipient_ref: str,
        purpose: list[str] | None = None,
        columns: list[str] | None = None,
        subject_count: int | None = None,
        source_ref: str | None = None,
        disclosed_by: str | None = None,
        agreement_ref: str | None = None,
        event_id: str | None = None,
    ) -> None:
        """Data left the platform to a named recipient (`L-1`, `L-2`).

        No ``acted_by``, deliberately. `ActingPrincipal` exists for the acts that
        decide *what the terms are* — publishing a catalogue, recording an
        offline ingestion — and its own docstring says naming the participant is
        enough for a disclosure, where the organisation is the controller.
        ``disclosed_by`` carries that, and is already materialised as an agent.

        ``consent_snapshot_hash`` is a required argument rather than an optional
        one **because this bridge cannot compute it**: it is a fingerprint of the
        consent DB, and the caller (`POST /admin/disclosure`) is the thing
        holding a session over it. Defaulting it to ``None`` here would put the
        one field the rule is about behind a keyword nobody has to pass.
        """
        await self._prov.emit_event(
            {
                "event_type": "DataDisclosed",
                "event_id": event_id,
                "occurred_at": _now(),
                "dataset_id": dataset_id,
                "recipient_ref": recipient_ref,
                "purpose": purpose or [],
                "columns": columns or [],
                "subject_count": subject_count,
                "source_ref": source_ref,
                "disclosed_by": _did(disclosed_by),
                "consent_snapshot_hash": consent_snapshot_hash,
                "agreement_ref": agreement_ref,
            }
        )

    # **There is no `UsageObligationFulfilled`, and that is a decision**
    # (2026-08-09). It had a schema, a materialiser and no emitter anywhere, and
    # it is now deleted rather than wired.
    #
    # The event was a *consumer* reporting that it met an obligation, and a
    # provider cannot verify such a report: the obligations this platform
    # declares — notify on access, anonymise before use, retention — are ones no
    # third party can attest. So the record's only content would have been that
    # somebody said so, which is `PROV-01`'s mistake with a hash, one layer out.
    # Checked before deleting: neither DSP (11 messages, none of them a
    # post-agreement report in this direction) nor EDC's policy monitor models
    # this, so no standard shape was being declined. `L-15` — an event type with
    # no emitter does not exist — now matches the code.
    #
    # `DataDisclosed` used to sit in this note too, as "emitted, but not from
    # here": its only producer was the out-of-repo onboarding service posting to
    # `POST /prov/events`. That arrangement could not satisfy `L-2` — the
    # authorising `consent_snapshot_hash` is computable only from *this*
    # service's consent DB, so the sole producer was the one component unable to
    # supply the field the rule requires. Hence the emitter above.
    #
    # `tests/test_provenance_events.py` asserts this class carries an emitter for
    # every event type the connector produces, and only those.
