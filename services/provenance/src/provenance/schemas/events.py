"""Domain event schemas — one per DSSC lifecycle event."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_serializer, model_validator


#: A bare lowercase SHA-256 hex digest, for the R4 references (ADR-0027).
Sha256Hex = Annotated[
    str, Field(pattern=r"^[0-9a-f]{64}$", description="SHA-256 hex digest")
]


class ActingPrincipal(BaseModel):
    """Who performed an act that *determined* how data may be processed.

    Every other event names the **participant** — `provider_did`, `subject_did` —
    which answers "which organisation" and never "which human". That is enough for
    a disclosure, where the organisation is the controller. It is not enough for
    the acts that decide *what the terms are*: publishing a catalogue turns
    `governance.yaml` into ODRL offers, with the purposes and the assigner that
    every later disclosure is evaluated against.

    Under GDPR Art. 5(2) an operator has to be able to answer "who could have
    published this offer, and for which organisation were they acting" — and until
    now the system could answer neither. That is the whole reason this exists.

    **Pseudonymous by construction.** The subject claim is an opaque realm-scoped
    identifier, not a name, an email or a username, and it is recorded with the
    issuer that minted it because a `sub` means nothing without its realm. Resolving
    it back to a person needs realm access, which is exactly the separation the rest
    of the provenance model already keeps (`docs/rulebook/provenance-and-logging.md`
    `L-3`: codes, pseudonymous DIDs and hashes only — never PII).
    """

    subject: str
    """The token's `sub`. Opaque, realm-scoped, never a name or an address."""

    issuer: str | None = None
    """The realm that minted it. A `sub` is only unique within its issuer."""

    on_behalf_of: str | None = None
    """The `Owner` id the actor claimed to act for, when the act was owner-scoped.

    The claim, not a verification — the perimeter is what verifies it. Recording it
    is what makes "acting for whom" answerable at all.
    """

    is_service: bool = False
    """True when a service client acted, so an automated publish is not mistaken
    for a person's decision."""

    client_id: str | None = None
    """The client that acted, when a service did — for an organisation acting as
    itself, its organisation client (DSSC-XCT-09: the act is attributable to the
    client *and* to the organisation it acted for, `on_behalf_of`)."""


class CataloguePublished(BaseModel):
    event_type: Literal["CataloguePublished"] = "CataloguePublished"
    event_id: str | None = None
    occurred_at: datetime
    data_product_id: str  # IRI of the published dataset/asset
    provider_did: str
    title: str | None = None
    description: str | None = None
    # Who published it. Optional so a deployment that predates this keeps
    # validating, and so an automated publish is recorded honestly as one.
    acted_by: ActingPrincipal | None = None


class CatalogueWithdrawn(BaseModel):
    """A dataset this participant published is no longer on offer.

    The counterpart :class:`CataloguePublished` never had. Until 2026-09-20 a
    dataset removed from governance was taken off offer in EDC and left **no
    trace in the graph** — which does not leave the record merely incomplete, it
    leaves it *wrong*: the last thing provenance says about that dataset is that
    it was published, and nothing since. `ADR-0017` named this owed and named
    its shape: an **entity invalidation**, `prov:wasInvalidatedBy`, not another
    generation.

    ``data_product_id`` is the **EDC asset id**, which is what
    `CataloguePublished` names — the two events must invalidate and generate the
    *same* entity node, and a governance key would silently create a second one.

    ``reason`` is a code, never prose and never a person: `undeclared` is the
    only one emitted today, for a dataset governance stopped declaring. A
    dataset republished under a new asset id is **not** withdrawn — it is still
    on offer — so the reconcile does not emit this for it.
    """

    event_type: Literal["CatalogueWithdrawn"] = "CatalogueWithdrawn"
    event_id: str | None = None
    occurred_at: datetime
    data_product_id: str  # IRI of the withdrawn dataset/asset — the asset id
    provider_did: str
    reason: str | None = None
    acted_by: ActingPrincipal | None = None


class CatalogViewed(BaseModel):
    event_type: Literal["CatalogViewed"] = "CatalogViewed"
    event_id: str | None = None
    occurred_at: datetime
    provider_did: str
    consumer_did: str | None = None
    user_did: str | None = None
    counter_party_address: str | None = None
    dataset_count: int | None = None


def _person_or_principal(user_did: str | None, acted_by: object | None) -> None:
    """A consumer-side act names who did it: a person, or an organisation's client.

    An organisation acting as itself (its own client, plan
    `the-management-api-is-v3-behind-one-key`) has no person to name, and a
    blank `user_did` must not stand in for one — so the act carries `acted_by`
    instead, and an event with neither is refused.
    """
    if not user_did and acted_by is None:
        raise ValueError("either user_did or acted_by is required")


class AccessRequested(BaseModel):
    """A consumer asked for access — and, optionally, said why.

    ``purpose`` is what the **offer** permits, read from its ``odrl:purpose``
    constraint. For a multi-purpose dataset that is a set, and a set cannot
    answer "why was this data requested". ``declared_purpose`` is the consumer's
    own statement, validated at request time against that set, so it is never
    broader than what the offer allowed.

    ``justification_ref`` is an opaque external reference. The justification
    text itself is never emitted here — this store holds codes, DIDs and hashes.
    """

    event_type: Literal["AccessRequested"] = "AccessRequested"
    event_id: str | None = None
    occurred_at: datetime
    request_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    user_did: str | None = None
    purpose: list[str] = []
    offer_id: str | None = None
    declared_purpose: list[str] = []
    declared_from: datetime | None = None
    declared_until: datetime | None = None
    justification_ref: str | None = None
    acted_by: ActingPrincipal | None = None

    @model_validator(mode="after")
    def _names_its_actor(self) -> AccessRequested:
        _person_or_principal(self.user_did, self.acted_by)
        return self


class NegotiationStarted(BaseModel):
    event_type: Literal["NegotiationStarted"] = "NegotiationStarted"
    event_id: str | None = None
    occurred_at: datetime
    negotiation_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    user_did: str | None = None
    offer_id: str | None = None
    acted_by: ActingPrincipal | None = None


class NegotiationFinalized(BaseModel):
    event_type: Literal["NegotiationFinalized"] = "NegotiationFinalized"
    event_id: str | None = None
    occurred_at: datetime
    negotiation_id: str
    agreement_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    user_did: str | None = None


class NegotiationTerminated(BaseModel):
    event_type: Literal["NegotiationTerminated"] = "NegotiationTerminated"
    event_id: str | None = None
    occurred_at: datetime
    negotiation_id: str
    data_product_id: str | None = None
    provider_did: str | None = None
    consumer_did: str | None = None
    user_did: str | None = None
    reason: str | None = None


class ContractAgreementSigned(BaseModel):
    event_type: Literal["ContractAgreementSigned"] = "ContractAgreementSigned"
    event_id: str | None = None
    occurred_at: datetime
    agreement_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    policy_hash: str | None = None


class TransferStarted(BaseModel):
    event_type: Literal["TransferStarted"] = "TransferStarted"
    event_id: str | None = None
    occurred_at: datetime
    transfer_id: str
    agreement_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    user_did: str | None = None
    acted_by: ActingPrincipal | None = None


class DataTransferCompleted(BaseModel):
    event_type: Literal["DataTransferCompleted"] = "DataTransferCompleted"
    event_id: str | None = None
    occurred_at: datetime
    transfer_id: str
    agreement_id: str
    data_product_id: str
    provider_did: str
    consumer_did: str
    bytes_transferred: int | None = None
    derived_dataset_iri: str | None = None  # IRI of the dataset copy at consumer


class QueryExecuted(BaseModel):
    event_type: Literal["QueryExecuted"] = "QueryExecuted"
    event_id: str | None = None
    occurred_at: datetime
    data_product_id: str
    provider_did: str | None = None
    consumer_did: str | None = None
    user_did: str | None = None
    subject_id: str | None = None
    agreement_id: str | None = None
    transfer_id: str | None = None
    row_count: int | None = None
    authorized_subject_ids: list[str] | None = None
    #: The release link (ADR-0027): the opaque reference the holder's connector
    #: returned with the data-plane *allow* that served this query, echoed by the
    #: PEP. It digests the agreement and the keys served, so the read can be tied
    #: to the grants whose ``keys_digest`` cover the same keys.
    decision_ref: Sha256Hex | None = None

    # ── What the read served, and why it was refused (ADR-0031) ──────────────
    #
    # Written only when set (`_omit_unset_read_fields`): a `QueryExecuted` that
    # states none of them dumps exactly as it did before they existed, so its
    # stored payload, its chain hash and its derived event id do not move.

    #: ``served`` or ``refused``; absent when the data plane did not say.
    outcome: Literal["served", "refused"] | None = None
    #: Why it was refused — a code, ds's deny reason or the data plane's own.
    reason: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.:-]{0,63}$")
    #: The purpose the consumer stated for this read.
    purpose: list[str] | None = None
    #: The subjects whose rows were **in this response**, as pseudonymous DIDs,
    #: resolved by the holder's connector from the keys its data plane served.
    #: Exact, where `authorized_subject_ids` is everyone the consent admitted.
    #: A person-id list: pseudonymised by retention (`L-18`), and shown to an
    #: operator only for their own organisation's members (`L-19`).
    served_subject_ids: list[str] | None = None
    #: Served keys no current grant carried — a count, never the keys.
    unattributed_key_count: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _a_refusal_served_nothing(self) -> QueryExecuted:
        if self.reason is not None and self.outcome != "refused":
            raise ValueError("reason is only recorded with outcome='refused'")
        if self.outcome == "refused" and (
            self.served_subject_ids or (self.row_count or 0) > 0
        ):
            raise ValueError("a refused read served no rows and no subjects")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_read_fields(self, handler) -> dict:
        data = handler(self)
        for name in READ_FIELDS:
            if data.get(name) is None:
                data.pop(name, None)
        return data


#: `QueryExecuted`'s ADR-0031 fields, written only when set.
READ_FIELDS = (
    "outcome",
    "reason",
    "purpose",
    "served_subject_ids",
    "unattributed_key_count",
)


class AccessRevoked(BaseModel):
    event_type: Literal["AccessRevoked"] = "AccessRevoked"
    event_id: str | None = None
    occurred_at: datetime
    agreement_id: str | None = None
    transfer_id: str | None = None
    data_product_id: str
    provider_did: str
    consumer_did: str
    subject_id: str | None = None
    reason: str | None = None
    acted_by: ActingPrincipal | None = None

    @model_validator(mode="after")
    def _names_its_actor(self) -> AccessRevoked:
        _person_or_principal(self.subject_id, self.acted_by)
        return self


# ── Consent & disclosure events (Block C) ─────────────────────────────────────
#
# These record the legal chain — when a subject's consent was granted or
# revoked, and when data actually changed hands under it — as auditable PROV-O.
# They carry **codes, DIDs and hashes only, never PII**: ``subject_id`` is the
# pseudonymous subject DID (as on ``AccessRevoked``), ``legal_basis`` holds the
# Block B evidence record (basis IRI, versions, hashes), and
# ``consent_snapshot_hash`` is a SHA-256 over the sorted consent tuples that
# authorised a handover — verifiable by recomputation, holding no name or POD.


class ConsentGranted(BaseModel):
    event_type: Literal["ConsentGranted"] = "ConsentGranted"
    event_id: str | None = None
    occurred_at: datetime
    subject_id: str  # pseudonymous subject DID
    dataset_id: str  # governance key the consent is about
    consumer_did: str | None = (
        None  # the party admitted, or "*" for the scoped wildcard
    )
    offer_id: str | None = None
    purpose: list[str] = []
    controller: str | None = None
    controller_role: str | None = None
    legal_basis: dict | None = None  # codes/hashes only (Block B evidence)
    # Who decided, and through whom (plan
    # `a-collector-registers-consent-at-the-holder`). `decided_by` is the
    # connector's authority value (`subject`, `service`, `operator`,
    # `collector`); `collector` the DID of the organisation whose token
    # registered it; `keys_supplied` whether the registration carried the
    # subject's data keys — **never the keys themselves** (`L-3`).
    decided_by: str | None = None
    collector: str | None = None
    keys_supplied: bool | None = None
    #: SHA-256 over the sorted keyed blind indexes (``key_index``) of the keys
    #: the grant carries, newline-joined — never the keys (`L-3`). A later edit
    #: of the holder's consent row or key ledger shows against it (ADR-0027).
    keys_digest: Sha256Hex | None = None
    #: SHA-256 of the canonical (sorted-keys JSON) ``legal_basis.key_assertion``
    #: — the collector's assertion that the keys are the subject's. The
    #: assertion itself travels in ``legal_basis``.
    assertion_ref: Sha256Hex | None = None
    acted_by: ActingPrincipal | None = None


class ConsentRevoked(BaseModel):
    event_type: Literal["ConsentRevoked"] = "ConsentRevoked"
    event_id: str | None = None
    occurred_at: datetime
    subject_id: str
    dataset_id: str
    consumer_did: str | None = None
    offer_id: str | None = None
    purpose: list[str] = []
    controller: str | None = None
    controller_role: str | None = None
    reason: str | None = None
    # As on `ConsentGranted`. A withdrawal a collector relays is the member's,
    # `decided_by="subject"`, with the collector named beside it.
    decided_by: str | None = None
    collector: str | None = None
    acted_by: ActingPrincipal | None = None


class KeySuspension(BaseModel):
    """The holder took one data key out of its served set, or put it back (ADR-0027).

    ``action="suspended"``: a holder that learns a key changed hands — a supply
    point taken over by a new customer — suspends it at its own connector
    (``POST /consent/admin/holder/keys/suspend``); ``reason`` says why and
    ``grants_affected`` how many decisions here carried it.

    ``action="lifted"``: a collector re-asserted the key with a verification
    made after the suspension; ``assertion_ref`` names that assertion and
    ``collector`` the organisation that made it.

    **Never the key**: its ``keys_digest`` (the ``ConsentGranted`` recipe over
    the one key) and the pseudonymous subject whose grant carried it, if any.
    One type for both acts, so the suspension and its end read as one story.
    """

    event_type: Literal["KeySuspension"] = "KeySuspension"
    event_id: str | None = None
    occurred_at: datetime
    action: Literal["suspended", "lifted"]
    provider_did: str | None = None
    subject_id: str | None = None
    keys_digest: Sha256Hex
    reason: Literal["holder_change"] | None = None
    grants_affected: int | None = None
    assertion_ref: Sha256Hex | None = None
    collector: str | None = None
    acted_by: ActingPrincipal | None = None

    @model_validator(mode="after")
    def _says_what_its_action_needs(self) -> KeySuspension:
        if self.action == "suspended" and self.reason is None:
            raise ValueError("a suspension states its reason")
        if self.action == "lifted" and self.assertion_ref is None:
            raise ValueError("a lift names the assertion that lifted it")
        return self


#: A bare lowercase SHA-256 digest — the shape `consent_service.
#: consent_snapshot_hash` produces (`hashlib.sha256(...).hexdigest()`).
#:
#: Validating the *shape* is not pedantry. `L-2` asks for a hash that can be
#: **recomputed**, and a field typed `str` accepts `"unknown"`, `""` and
#: `"pending"` — each of which satisfies "the field is present" while proving
#: nothing at all. A value that cannot be a digest is not a weaker digest.
ConsentSnapshotHash = Annotated[
    str, Field(pattern=r"^[0-9a-f]{64}$", description="SHA-256 hex digest")
]


class DataIngested(BaseModel):
    event_type: Literal["DataIngested"] = "DataIngested"
    event_id: str | None = None
    occurred_at: datetime
    dataset_id: str
    provider_did: str | None = None
    source_ref: str | None = None  # opaque handle for the source handover, never PII
    record_count: int | None = None
    consent_snapshot_hash: ConsentSnapshotHash | None = None
    agreement_ref: str | None = None  # identifies the DPA, never its contents
    # An offline handover is recorded *by a person*; without this the record says
    # a participant ingested data and cannot say who decided to.
    acted_by: ActingPrincipal | None = None


class DataDisclosed(BaseModel):
    """Data left the platform to a named recipient (`L-1`, `L-2`).

    ``dataset_id`` and ``consent_snapshot_hash`` are **required**, and they are
    one requirement rather than two. `L-2` asks the event to prove *which*
    consent state backed the handover, and a hash proves that only if the record
    also says what it is a hash *of*: recomputation means re-hashing the granted
    consent rows for a dataset, so an event carrying a digest and no dataset id
    is a number nobody can check.

    Both were optional, which made an omission indistinguishable from a
    disclosure made under no consent at all — accepted, stored, and reported as
    a compliant record. `POST /admin/disclosure` on the connector computes the
    hash from its own consent DB, so the ordinary path cannot omit it.
    """

    event_type: Literal["DataDisclosed"] = "DataDisclosed"
    event_id: str | None = None
    occurred_at: datetime
    dataset_id: str  # the governance key the hash is computed over
    recipient_ref: str  # who received the data (org alias/DID/DPA ref)
    purpose: list[str] = []
    columns: list[str] = []  # disclosed column *names*, not values (Art. 13/14)
    subject_count: int | None = None
    source_ref: str | None = None  # what was disclosed (e.g. a REC slug), never PII
    disclosed_by: str | None = None  # the disclosing agent (e.g. the REC controller)
    consent_snapshot_hash: ConsentSnapshotHash
    agreement_ref: str | None = None


DomainEvent = Annotated[
    CataloguePublished
    | CatalogueWithdrawn
    | CatalogViewed
    | AccessRequested
    | NegotiationStarted
    | NegotiationFinalized
    | NegotiationTerminated
    | ContractAgreementSigned
    | TransferStarted
    | DataTransferCompleted
    | QueryExecuted
    | AccessRevoked
    | ConsentGranted
    | ConsentRevoked
    | KeySuspension
    | DataIngested
    | DataDisclosed,
    Field(discriminator="event_type"),
]


class EventIngestResponse(BaseModel):
    event_id: str
    status: Literal["created", "duplicate"]
    prov_node_id: str | None = None
