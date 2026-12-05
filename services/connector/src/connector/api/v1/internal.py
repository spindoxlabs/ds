"""Internal API — used by Dataset API PEP for EDR validation and consent checks."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
from celine.governance import DENY_ALL, LAYER_HANDLERS, row_filter_binds
from ds.governance import (
    ALLOW,
    DENY,
    DIRECT_USER_MATCH,
    DataplaneDecision,
    DataplaneRowFilter,
    subject_column,
)
from ds.governance.dataplane import split_key
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...db.models import ConsumerAccessRequestORM, ConsumerTransferORM
from ...dependencies import (
    get_db,
    get_notifier,
    get_participant_registry,
    get_settings_dep,
    require_internal_scope,
    require_registry_invalidate,
)
from ...registry.participants import ParticipantRegistry
from ...services.agreement_service import get_agreement_status

log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


class EdcUnreachable(RuntimeError):
    """The EDC could not be asked — as distinct from having answered "no".

    Rulebook `CR-4`: an undecidable constraint is a denial, never a permission.
    The failure mode this type exists to prevent is subtler than a wrong verdict:
    both helpers below used to answer ``None`` for *"no such agreement"* and for
    *"the connection was refused"*, so ``GET /internal/agreements/{id}/status``
    reported a definite 404 for a question it had not managed to ask. A caller
    cannot fail closed on an answer that does not admit it is missing.
    """


class DataPlaneAuthorizeRequest(BaseModel):
    """What a data plane knows about a request it has already authenticated.

    ``consumer_did`` comes from the **verified** EDR token's ``aud`` — never from
    a header. ``agreement_id`` and ``purpose`` come from headers and are
    self-asserted, which is safe only because this endpoint refuses an agreement
    that does not belong to ``consumer_did`` and a purpose the agreed policy does
    not permit. A caller can therefore lie only within what it already holds.
    """

    consumer_did: str
    agreement_id: str
    dataset_ids: list[str]
    purpose: list[str] = []
    transfer_id: str | None = None


class QueryAuditRequest(BaseModel):
    dataset_id: str
    provider_id: str | None = None
    consumer_id: str | None = None
    user_id: str | None = None
    subject_id: str | None = None
    agreement_id: str | None = None
    transfer_id: str | None = None
    row_count: int | None = None
    #: The subjects whose rows were disclosed, **as pseudonymous DIDs**. Every
    #: other `subject_id` in this platform is a DID — `ConsentGranted`,
    #: `GET /prov/my/events`, and `GET /audit/log?subject_id=` which filters the
    #: access log on exactly this list — so a registry-native identifier here is
    #: not merely more exposing, it does not *match*: a person asking which
    #: queries touched their rows asks with a DID.
    #:
    #: A PEP that sends something else is not refused (see :func:`audit_query`),
    #: but only the DIDs are recorded.
    authorized_subject_ids: list[str] | None = None
    #: The ``decision_ref`` of the data-plane allow that served this read,
    #: echoed by the PEP (ADR-0027). Opaque to the PEP; a SHA-256 hex digest
    #: here, refused (422) when it is not one — a malformed link is no link.
    decision_ref: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    # ── What the read served, and why it was refused (ADR-0031) ──────────────
    #
    # Every field below is optional, and a data plane that sends none of them is
    # recorded exactly as before: same event, same derived id. They travel only
    # on this route, between a participant's own data plane and its own
    # connector — no DSP or EDC message changes.

    #: The typed keys (``<type>:<value>``) of the rows **in this response**.
    #: Personal data: resolved here to the subjects they belong to, and then
    #: dropped — never recorded, never logged, never counted per value.
    served_keys: list[str] | None = Field(default=None, max_length=10_000)
    #: The purpose the consumer stated (``Edc-Purpose``), as the data plane
    #: passed it to ``/internal/dataplane/authorize``. Required with
    #: ``served_keys``: the attribution re-asks the consent question with it.
    purpose: list[str] | None = Field(default=None, max_length=32)
    #: ``None`` is "not stated", which is what every data plane sent until now.
    outcome: Literal["served", "refused"] | None = None
    #: Why it was refused: ds's deny reason relayed, or the data plane's own.
    #: A code, never prose — only with ``outcome="refused"``.
    reason: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.:-]{0,63}$")

    @field_validator("served_keys")
    @classmethod
    def _typed_keys(cls, keys: list[str] | None) -> list[str] | None:
        if keys is None:
            return None
        for key in keys:
            try:
                split_key(key)
            except ValueError:
                # Never the value: the caller sent it and knows it, and the
                # message may be logged by whatever relays the 422.
                raise ValueError(
                    "served_keys holds an entry that is not a typed key "
                    "('<type>:<value>')"
                ) from None
        return keys

    @field_validator("purpose")
    @classmethod
    def _purpose_codes(cls, purposes: list[str] | None) -> list[str] | None:
        if purposes is None:
            return None
        if any(not p or len(p) > 256 or p != p.strip() for p in purposes):
            raise ValueError("purpose entries are non-empty codes or IRIs")
        return purposes

    @model_validator(mode="after")
    def _consistent(self) -> QueryAuditRequest:
        if self.reason is not None and self.outcome != "refused":
            raise ValueError("reason is only recorded with outcome='refused'")
        if self.outcome == "refused":
            # A refusal returned nothing, so it names nothing it could have
            # returned: no rows, no subjects, no keys.
            if (
                self.served_keys
                or self.authorized_subject_ids
                or self.subject_id
                or self.user_id
                or (self.row_count or 0) > 0
            ):
                raise ValueError("a refused read carries no rows, subjects or keys")
        if self.served_keys is not None:
            if not self.purpose:
                raise ValueError("served_keys requires the stated purpose")
            if not self.consumer_id:
                raise ValueError("served_keys requires consumer_id")
        return self


@router.get("/agreements/{agreement_id}/status")
async def agreement_status(
    agreement_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _claims: dict = Depends(require_internal_scope),
):
    status = await get_agreement_status(db, agreement_id)
    if status is not None:
        return status
    try:
        edc_status = await _check_edc_agreement(request, agreement_id)
    except EdcUnreachable as exc:
        # **Not a 404.** "We could not ask" and "there is no such agreement" are
        # different answers, and only one of them is safe to cache as a negative.
        raise HTTPException(503, f"Cannot determine agreement status: {exc}") from exc
    if edc_status is not None:
        return edc_status
    raise HTTPException(404, f"Agreement {agreement_id!r} not found")


def _edc(request: Request):
    """*This* connector's own EDC client.

    The internal router mounts in every role (`main.py`), and there is one EDC
    runtime per participant, so this is the same client whatever the role. It
    used to pick a URL by role and build its own request with the shared key.
    """
    edc = getattr(request.app.state, "edc", None)
    if edc is None:
        raise EdcUnreachable("the EDC client is not configured")
    return edc


async def _check_edc_agreement(request: Request, agreement_id: str) -> dict | None:
    """Check EDC management API for a contract agreement (role-local fallback).

    ``None`` means the EDC answered and holds no such agreement. Anything that
    stops us getting an answer raises :class:`EdcUnreachable`.
    """
    edc = _edc(request)
    try:
        await edc.get_agreement(agreement_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise EdcUnreachable(
            f"EDC management API answered {exc.response.status_code} for "
            f"agreement {agreement_id!r}"
        ) from exc
    except httpx.HTTPError as exc:
        raise EdcUnreachable(f"EDC management API unreachable: {exc}") from exc
    return {"active": True, "agreement_id": agreement_id, "source": "edc"}


@router.get("/transfers/{transfer_id}/status")
async def transfer_status(
    transfer_id: str,
    request: Request,
    agreement_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    _claims: dict = Depends(require_internal_scope),
):
    """Return whether a consumer transfer is still active for data access.

    Dataset APIs use this as a PEP back-channel so a stale EDR cannot keep
    querying data after the consumer revokes access.

    Falls back to EDC management API when the transfer is not in the local DB
    (provider-side check: the consumer's transfer_id maps to a provider-side
    transfer via correlationId).
    """
    result = await db.execute(
        select(ConsumerTransferORM).where(
            ConsumerTransferORM.transfer_id == transfer_id
        )
    )
    transfer = result.scalar_one_or_none()
    if not transfer:
        try:
            active = await _check_edc_transfer(request, transfer_id, agreement_id)
        except EdcUnreachable as exc:
            # Deny, as `CR-4` requires — but say which denial this is. Reporting
            # `transfer_not_found` for an unreachable EDC states a fact we do not
            # have, and it is the fact an operator would use to conclude the
            # consumer never started a transfer.
            log.warning("Transfer status for %s undecidable: %s", transfer_id, exc)
            return {"active": False, "reason": "edc_unreachable"}
        if active is not None:
            return active
        return {"active": False, "reason": "transfer_not_found"}

    if agreement_id and transfer.contract_agreement_id != agreement_id:
        return {"active": False, "reason": "agreement_mismatch"}

    request_result = await db.execute(
        select(ConsumerAccessRequestORM).where(
            ConsumerAccessRequestORM.transfer_id == transfer_id,
            ConsumerAccessRequestORM.subject_id == transfer.subject_id,
        )
    )
    access_request = request_result.scalar_one_or_none()
    if access_request and access_request.status == "revoked":
        return {"active": False, "reason": "request_revoked"}

    agreement = await get_agreement_status(db, transfer.contract_agreement_id)
    if agreement is not None and not agreement["active"]:
        return {"active": False, "reason": "agreement_terminated"}

    return {
        "active": True,
        "transfer_id": transfer.transfer_id,
        "agreement_id": transfer.contract_agreement_id,
        "asset_id": transfer.asset_id,
        "subject_id": transfer.subject_id,
        "consumer_id": transfer.consumer_id,
    }


async def _check_edc_transfer(
    request: Request, transfer_id: str, agreement_id: str | None
) -> dict | None:
    """Check EDC management API for a transfer by correlationId (role-local lookup).

    ``None`` means the EDC answered and knows no such transfer. Anything that
    stops us getting an answer raises :class:`EdcUnreachable`.
    """
    edc = _edc(request)
    try:
        tp = await edc.find_transfer_by_correlation(transfer_id)
    except httpx.HTTPStatusError as exc:
        raise EdcUnreachable(
            f"EDC management API answered {exc.response.status_code} for "
            f"transfer {transfer_id!r}"
        ) from exc
    except httpx.HTTPError as exc:
        raise EdcUnreachable(f"EDC management API unreachable: {exc}") from exc
    except ValueError as exc:
        # A body we cannot parse is not an empty result set.
        raise EdcUnreachable(f"EDC management API returned non-JSON: {exc}") from exc
    if not tp:
        return None
    state = tp.get("state", "")
    active = state in ("STARTED", "COMPLETED")
    return {
        "active": active,
        "transfer_id": transfer_id,
        "agreement_id": agreement_id,
        "edc_state": state,
    }


@router.post("/dataplane/authorize", response_model=DataplaneDecision)
async def dataplane_authorize(
    body: DataPlaneAuthorizeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings_dep),
    _claims: dict = Depends(require_internal_scope),
):
    """May this data-plane request return rows, and which ones?

    ds is the control plane and decides; the data plane enforces. The caller
    supplies what it has authenticated and what its client asserted; every fact
    that decides the outcome is resolved here, from this connector's own records.

    Five gates, per dataset, all fail-closed:

    1. the agreement exists in **our** records — an EDC-side existence check
       cannot answer the binding in (2), so an unknown agreement is refused
       rather than looked up;
    2. it belongs to ``consumer_did``. **This is the check that makes a
       self-asserted header safe**: without it, naming someone else's agreement
       id would read their data;
    3. it covers *this* dataset — otherwise an agreement over an open dataset
       would unlock a consent-gated one;
    4. the transfer, when the caller names one, is still usable;
    5. the purpose is one the agreed policy permits, and consent exists for it.

    The verdict is **per dataset** because one SQL statement can touch several,
    and the overall answer is the strictest of them: a join must not return rows
    the strictest of its inputs would refuse.

    The answer's shape is `ds.governance.DataplaneDecision` — declared in the
    shared library because this route has readers it does not ship with. Do not
    add a key here without adding it there; `response_model` will refuse it,
    which is the point.
    """
    from ...services import consent_vocabulary as vocab
    from ...services.odrl_reader import extract_purposes

    ttl = {"ttl_seconds": settings.dataplane_decision_ttl}

    def refuse(reason: str, **extra):
        """One deny shape. The data plane returns no rows for any of them.

        Deliberately the *same* key set as the allow below — a PEP should not
        have to branch on the envelope to know which fields it may read.
        """
        return {
            "decision": DENY,
            "reason": reason,
            "agreement_id": body.agreement_id,
            "transfer_id": body.transfer_id,
            "purpose": [],
            "datasets": [
                {
                    "dataset_id": d,
                    "decision": DENY,
                    "reason": reason,
                    "row_filter": None,
                }
                for d in body.dataset_ids
            ],
            "cache": ttl,
            **extra,
        }

    agreement = await get_agreement_status(db, body.agreement_id)
    if agreement is None:
        return refuse("agreement_unknown")
    if not agreement.get("active"):
        return refuse("agreement_inactive")
    if (agreement.get("consumer_id") or "") != body.consumer_did:
        # Deliberately the same shape as every other refusal, and deliberately
        # not "which consumer does own it" — a probe must not learn that.
        return refuse("not_your_agreement")

    if body.transfer_id:
        # Reuse the route the PEP already calls, so "is this transfer usable"
        # has one answer and not two that can drift.
        transfer = await transfer_status(
            body.transfer_id,
            request,
            agreement_id=body.agreement_id,
            db=db,
            _claims=_claims,
        )
        if not transfer.get("active"):
            return refuse("transfer_inactive", detail=transfer.get("reason"))

    agreed_purposes: list[str] = []
    try:
        agreed_purposes = vocab.normalise_purposes(
            extract_purposes(agreement.get("policy_snapshot"))
        )
    except vocab.VocabularyError:
        # A policy naming a purpose we cannot resolve is not a reason to serve
        # data: it is a reason to stop and look.
        return refuse("agreed_policy_unreadable")

    try:
        requested = vocab.normalise_purposes(body.purpose)
    except vocab.VocabularyError as exc:
        return refuse("purpose_unknown", detail=str(exc))

    if requested and agreed_purposes:
        for purpose in requested:
            if not vocab.purpose_covered([purpose], agreed_purposes):
                return refuse("purpose_not_agreed", detail=purpose)

    token_provider = getattr(request.app.state, "ir_token_provider", None)
    # Once per request, not per dataset: the organisation is the consumer's, and
    # the re-check below is a call to the issuer.
    organization = await _consumer_organization(
        agreement, body.consumer_did, settings, token_provider
    )

    datasets = []
    for dataset_id in body.dataset_ids:
        datasets.append(
            await _authorize_dataset(
                db,
                dataset_id=dataset_id,
                agreement=agreement,
                consumer_did=body.consumer_did,
                purposes=requested,
                settings=settings,
                organization=organization,
                token_provider=token_provider,
                admitted_wildcard_offers=await _admitted_wildcard_offers(
                    request,
                    settings,
                    dataset_id=dataset_id,
                    consumer_id=body.consumer_did,
                    purposes=requested,
                    recipient_role=None,
                ),
            )
        )

    denied = next((d for d in datasets if d["decision"] == DENY), None)
    return {
        "decision": DENY if denied else ALLOW,
        "reason": denied["reason"] if denied else None,
        "agreement_id": body.agreement_id,
        "transfer_id": body.transfer_id,
        "purpose": requested,
        "datasets": datasets,
        "cache": ttl,
        # The release link (ADR-0027): which keys this allow serves, under which
        # agreement, as a digest the holder's ledger can recompute. None on a
        # deny, which releases nothing.
        "decision_ref": None if denied else _decision_ref(body.agreement_id, datasets),
    }


def _decision_ref(agreement_id: str, datasets: list[dict]) -> str:
    """`key_records.decision_ref` over every key the allowed row filters serve."""
    from ...services.key_records import decision_ref

    keys: set[str] = set()
    for verdict in datasets:
        row_filter = verdict.get("row_filter")
        if row_filter is None:
            continue
        keys.update(
            row_filter.keys
            if isinstance(row_filter, DataplaneRowFilter)
            else row_filter.get("keys") or ()
        )
    return decision_ref(agreement_id, keys)


async def _admitted_wildcard_offers(
    request: Request,
    settings,
    *,
    dataset_id: str,
    consumer_id: str,
    purposes: list[str],
    recipient_role: str | None,
) -> set[str]:
    """Offers whose wildcard grant admits this consumer (`D-14`).

    **The one place admission is decided.** ``GET /internal/consent/check`` and
    ``POST /internal/dataplane/authorize`` both call it, so the control plane and
    the data plane cannot drift about who a standing consent reaches — and
    ``AgreementConsentFunction``, the in-flight monitor, reads `satisfied` off the
    first of those, so the EDC inherits the same answer without reimplementing
    any of it in Java.

    Per offer, because a recipient is a property of an offer and not of a
    dataset: the same consumer can be the recipient of one offer on a dataset
    and a stranger to another.

    Returns only the offers that admit. An offer this consumer is outside is
    simply absent, and the wildcard row belonging to it then grants nothing —
    while still denying whatever it outranks, which is `D-15a`'s job and not
    this one's.
    """
    from ...services import circle
    from ...services import consent_vocabulary as vocab

    offers = vocab.offers_covering(dataset_id, purposes, recipient_role)
    if not offers:
        return set()
    # One cache per app, created on first use. Not a module global: that is one
    # store shared by every app in the process, and verdicts leaked between them.
    cache = getattr(request.app.state, "wildcard_admission_cache", None)
    if cache is None:
        cache = {}
        request.app.state.wildcard_admission_cache = cache

    admitted: set[str] = set()
    for offer in offers:
        ok, why = await circle.admits_wildcard(
            offer,
            requester_did=consumer_id,
            identity_registry_url=settings.identity_registry_url,
            owners_registry=getattr(request.app.state, "owners_registry", None),
            token_provider=getattr(request.app.state, "ir_token_provider", None),
            cache=cache,
            cache_ttl=settings.dataplane_decision_ttl,
        )
        log.debug(
            "wildcard admission: %s on %s — %s (%s)",
            consumer_id,
            offer.id,
            "admitted" if ok else "refused",
            why,
        )
        if ok:
            admitted.add(offer.id)
    return admitted


@dataclass(frozen=True)
class ConsumerOrganization:
    """The organisation a consumer acts for, as far as this request can say.

    ``id`` is set only when the agreement recorded one presented
    `OrganizationCredential` naming it **and** the issuer still holds that
    credential live for the consumer's DID. ``reason`` says why it is not.
    """

    id: str | None
    type: str | None
    reason: str | None = None


async def _consumer_organization(
    agreement: dict, consumer_did: str, settings, token_provider=None
) -> ConsumerOrganization:
    """The consumer's organisation: what it presented, if still true.

    The agreement holds what the consumer's `OrganizationCredential` said when
    it agreed (EDC verified it then: signature, trusted issuer, status). A
    credential can be suspended or revoked afterwards — and a reissue suspends
    the one presented (rulebook `P-30`) — so each request asks the issuer's
    register whether that DID still holds a live `OrganizationCredential` with
    that `organizationId`. Not established → no organisation, never a guess.
    """
    from ...services.circle import _holds_credential_claim

    organization_id = agreement.get("consumer_organization_id")
    organization_type = agreement.get("consumer_organization_type")
    if not organization_id:
        return ConsumerOrganization(None, None, "organization_unresolved")
    live = await _holds_credential_claim(
        settings.identity_registry_url,
        consumer_did,
        {
            "type": "OrganizationCredential",
            "claim": "organizationId",
            "value": organization_id,
        },
        token_provider,
    )
    if not live:
        log.info(
            "dataplane authorize: %s no longer holds a live OrganizationCredential "
            "for %s",
            consumer_did,
            organization_id,
        )
        return ConsumerOrganization(None, None, "organization_unresolved")
    return ConsumerOrganization(organization_id, organization_type)


def _organizations_for(
    rule, organization: ConsumerOrganization | None
) -> tuple[list[str], str | None]:
    """The `organizations` a dataset's verdict carries, and why it is empty.

    The PEP applies the dataset's organization layer to this list (celine
    `dataset-api` GS-13): empty serves no rows on an organization-bound layer.
    A declared ``org_type`` must equal the presented ``organizationType``
    exactly — a mismatch empties the list rather than refusing, so the PEP's
    own declaration still decides what an empty list means. A dataset whose
    organization layer is a verdict (`allow_all`/`deny_all`) or absent gets the
    organisation when known and no reason when not: nothing narrows on it.
    """
    if organization is None:
        return [], None
    spec = _organization_filter_spec(rule)
    bound = spec is not None
    if organization.id is None:
        return [], (organization.reason if bound else None)
    declared_type = spec["args"].get("org_type") if bound else None
    if declared_type and declared_type != organization.type:
        return [], "organization_type_mismatch"
    return [organization.id], None


async def _authorize_dataset(
    db: AsyncSession,
    *,
    dataset_id: str,
    agreement: dict,
    consumer_did: str,
    purposes: list[str],
    settings,
    organization: ConsumerOrganization | None = None,
    token_provider=None,
    admitted_wildcard_offers: set[str] | None = None,
) -> dict:
    """One dataset's verdict, with the row filter that goes with it."""
    from ...services import consent_vocabulary as vocab
    from ...services.consent_service import get_granted_subjects
    from ...services.subject_identities import resolve_usernames

    organizations: list[str] | None = None
    organization_reason: str | None = None

    def verdict(decision: str, reason: str | None = None, row_filter=None) -> dict:
        allowed = decision == ALLOW
        return {
            "dataset_id": dataset_id,
            "decision": decision,
            # An allow's reason says why its organization list is empty, the
            # only thing an allow can need explaining.
            "reason": reason if not allowed else (reason or organization_reason),
            "row_filter": row_filter,
            "organizations": organizations if allowed else None,
        }

    if dataset_id != agreement.get("asset_id"):
        return verdict(DENY, "dataset_not_in_agreement")

    try:
        rule = vocab.resolve_dataset(dataset_id)
    except vocab.VocabularyError:
        return verdict(DENY, "dataset_unknown")

    denied = _denied_layer(rule)
    if denied is not None:
        # **A layer declared `deny_all` admits no row, whoever asks.** Refused
        # before consent or organisation is looked at: nothing either could add
        # changes the answer, and an `ALLOW` the data plane then empties would
        # report a disclosure that never happens (celine `dataset-api` answers
        # the same dataset 403 `row_policy_denied` on its own path).
        log.info(
            "dataplane authorize: %s declares deny_all on its %s layer",
            dataset_id,
            denied,
            extra={"dataset_id": dataset_id, "row_policy_layer": denied},
        )
        return verdict(DENY, "row_policy_denied")

    if organization is not None:
        organizations, organization_reason = _organizations_for(rule, organization)
        if organization_reason:
            log.info(
                "dataplane authorize: %s serves no organization rows: %s",
                dataset_id,
                organization_reason,
                extra={"dataset_id": dataset_id, "reason": organization_reason},
            )

    gate = vocab.consent_gate(rule)
    # **Which declaration gated it, at the point it is used.** The verdict's
    # `reason` is a token a PEP matches on and cannot carry this; without the log
    # line the answer is invisible here and unrecoverable afterwards, so a
    # recorded *deny, no consent* never said whether the dataset was gated by a
    # producer's explicit `consent_required` or by a `row_filters` block added for
    # an unrelated reason. Four signals are ORed and a dataset's protection can
    # rest on exactly one of them —
    # https://github.com/spindoxlabs/ds/issues/21.
    log.info(
        "dataplane authorize: %s is %s",
        dataset_id,
        gate.reason,
        extra={
            "dataset_id": dataset_id,
            "consent_gated": gate.gated,
            "consent_signals": list(gate.signals),
        },
    )

    if not gate:
        # No data subject behind these rows, so no person to filter on. The
        # agreement gates it and the agreement said yes.
        organization = _organization_filter_spec(rule)
        if organization is None:
            return verdict(ALLOW)
        # **But the rows may still be an organization's.** A filter binding an
        # organization says which organization's rows these are, and the
        # agreement does not replace it: answering a bare `ALLOW` here served
        # every organization's rows to any holder of an agreement. The filter
        # travels as declared and names nobody — no principals, keys or subject
        # DIDs: who the consumer acts for is the verdict's `organizations`, not
        # a member of this filter. The data plane applies its own organization
        # layer to that list (the celine `dataset-api` sets this copy aside), so
        # an empty list serves no organization rows; a data plane that cannot
        # apply the filter at all refuses (`row_filter_unenforceable`).
        # Fail-closed on purpose.
        log.info(
            "dataplane authorize: %s carries organization filter %s",
            dataset_id,
            organization["handler"],
            extra={
                "dataset_id": dataset_id,
                "row_filter_handler": organization["handler"],
                "row_filter_binds": "organization",
            },
        )
        return verdict(
            ALLOW,
            row_filter=DataplaneRowFilter(
                handler=organization["handler"],
                args=organization["args"],
                principals=[],
                keys=[],
                subject_dids=[],
            ),
        )

    if not purposes:
        # The same rule `/internal/consent/check` applies: no stated reason, no
        # rows. A consent-gated dataset cannot be read "just because".
        return verdict(DENY, "purpose_required")

    granted = await get_granted_subjects(
        db,
        dataset_id,
        consumer_did,
        purpose=purposes,
        consent_required=True,
        admitted_wildcard_offers=admitted_wildcard_offers,
    )
    subject_ids = [subject.subject_id for subject in granted]
    if not subject_ids:
        return verdict(DENY, "no_consent")
    # The typed data keys a collector registered with the consent — the values
    # the holder stores these subjects' data under. Sorted and de-duplicated:
    # the list is an allow-list, and its order must say nothing about who.
    keys = sorted({key for subject in granted for key in subject.keys})

    spec = _row_filter_spec(rule)
    if spec is None:
        # Consent is required but governance names no row filter, so nothing can
        # be applied and every row would leave. Refuse and let the
        # misconfiguration surface.
        return verdict(DENY, "no_row_filter")

    # The data plane filters on **its own** identifiers, not on DIDs. For
    # `rec_registry` the column holds device ids resolved from a *member*, so
    # handing over `subject_ids` would produce a predicate that matches nothing —
    # or, worse, matches by coincidence. Translate to the username the receiving
    # system keys on, and let its handler do the rest.
    usernames = await resolve_usernames(
        subject_ids, settings.identity_registry_url, token_provider
    )
    principals = [usernames[did] for did in subject_ids if did in usernames]
    if not principals and not keys:
        # Consent exists but nobody could be named to the system holding the
        # data — neither by a username nor by a key the collector registered.
        # Denying is the only honest answer: an empty allow-list with an allow
        # would be read as "filter to nothing", and a missing filter as "no
        # filter". One list is enough: the handler reads the one it knows, and
        # an empty one narrows it to nothing.
        return verdict(DENY, "subjects_unresolvable")

    return verdict(
        ALLOW,
        row_filter=DataplaneRowFilter(
            handler=spec["handler"],
            args=spec["args"],
            # **Registry-native identifiers, because the handler matches on
            # them** — that is the whole reason this translation exists, and it
            # is why a DID cannot go here: the column holds usernames, so a DID
            # would match nothing, or match by coincidence.
            #
            # This comment used to give a second reason — *"never DIDs: a DID is
            # derived from an unsalted email hash, so it is re-identifiable by
            # anyone who later holds the payload"* — and it was false, and
            # inverted by what it admitted. In this realm the username **is**
            # the email (`identity-registry` `/users/identities`:
            # `username or email`), so the field defended against a hash of an
            # address by sending the address.
            #
            # **What a subject DID is required to be** (rulebook `D-22c`): an
            # opaque, one-shot, non-reversible identifier. Nothing converts it
            # back to a person; the mapping lives in the registry that owns the
            # member. What the code does: the identity registry mints no id; the
            # issuing caller supplies `subject_id` (onboarding mints a random
            # UUID) and the DID carries it verbatim (`subject_did_for`), so it is
            # as opaque as the caller made it. DIDs issued before 2026-10-01 as
            # `…:users:email-<24hex>`, from the registry's since-removed HMAC
            # derivation, stay valid and are not re-derived. Neither is a reason
            # for this field: it holds usernames because the handler matches on
            # them, and nothing here makes a DID more or less opaque.
            #
            # The consequence that *was* this field's — the PEP echoing these
            # into `POST /internal/audit/query` and so into a `QueryExecuted`
            # event — is closed at that route (`_subject_dids_only`) and, from
            # 2026-09-20, given a correct answer by `subject_dids` below.
            principals=principals,
            # **The same people, named the way a record may name them.** This
            # narrows nothing — no handler matches a column against a DID — and
            # it is here so the PEP has something safe to report back at
            # `POST /internal/audit/query`. Before it, the only list a PEP held
            # was `principals`, and the real data plane echoed it: 22 raw
            # addresses in one measured run's `QueryExecuted` events
            # (2026-09-20). `_subject_dids_only` closed the leak by dropping
            # them, which left the record empty; this is what makes it complete.
            #
            # **Every granted subject, not only the ones a username resolved
            # for.** A subject the data plane can reach only by a registered key
            # is no less authorised, and this field answers "whose consent
            # permitted this disclosure", not "who could be looked up".
            #
            # Sorted and de-duplicated, like `keys`, and for a sharper reason:
            # left in `subject_ids` order it would sit index-for-index against
            # `principals`, handing every reader of the decision the
            # DID-to-address pairing that the registry keeps behind a keyed
            # derivation.
            subject_dids=sorted(set(subject_ids)),
            # Typed keys (`pod:…`), never DIDs either. Personal data like the
            # principals, and sent for the same reason: the holder's data plane
            # matches on them without calling the collector back.
            keys=keys,
        ),
    )


def _row_filter_spec(rule) -> dict | None:
    """The row filter as governance declares it — handler and args.

    Returned whole rather than reduced to a column, because the handler is what
    knows how a person maps to values in it. `rec_registry` resolves a member to
    devices; `direct_user_match` matches the subject directly. A decision that
    shipped only a column would have to assume one of them.
    """
    for row_filter in getattr(rule, "row_filters", None) or []:
        # The first filter **binding a person** (celine-utils REQ-0010): it is
        # the one the consenting subjects narrow. An organization filter is not
        # sent here: the decision has one `row_filter` slot, a consent-gated
        # dataset's goes to the person filter, and the data plane refuses an
        # organization filter on a delegated request anyway, so sending it would
        # serve no rows. An *ungated* dataset's organization filter is sent, on
        # its own — `_organization_filter_spec`.
        if row_filter_binds(row_filter) != "person":
            continue
        # A layer verdict narrows nothing: `allow_all` is no filter to name the
        # consenting subjects in, and `deny_all` never reaches this point.
        if getattr(row_filter, "handler", None) in LAYER_HANDLERS:
            continue
        args_dict = _declared_args(row_filter)
        handler = getattr(row_filter, "handler", None)
        if handler:
            return {"handler": str(handler), "args": args_dict}

    # Legacy `user_filter_column` — the spelling the canonical schema does not
    # define. Migrated to the same handler the real dataset-api migrates it to,
    # so both sides agree on what it means.
    column = subject_column(rule)
    if column:
        return {"handler": DIRECT_USER_MATCH, "args": {"column": column}}
    return None


def _organization_filter_spec(rule) -> dict | None:
    """The first row filter binding an **organization** — handler and args.

    Read only for a dataset that is not consent-gated, where no person filter
    occupies the decision's single `row_filter` slot. The first one, when a file
    declares several: filters AND, and a data plane that cannot apply one of them
    refuses the request, so which one is sent does not change the outcome.

    A layer verdict is not a filter: an organization layer declared `allow_all`
    has nothing to carry, and the verdict leaves the slot empty.
    """
    for row_filter in getattr(rule, "row_filters", None) or []:
        if row_filter_binds(row_filter) != "organization":
            continue
        if getattr(row_filter, "handler", None) in LAYER_HANDLERS:
            continue
        handler = getattr(row_filter, "handler", None)
        if handler:
            return {"handler": str(handler), "args": _declared_args(row_filter)}
    return None


def _denied_layer(rule) -> str | None:
    """The layer a `deny_all` decides, or None when no layer declares one."""
    for row_filter in getattr(rule, "row_filters", None) or []:
        if getattr(row_filter, "handler", None) == DENY_ALL:
            return row_filter_binds(row_filter)
    return None


def _declared_args(row_filter) -> dict:
    """Governance's `RowFilter.args` as a plain dict, verbatim."""
    args = getattr(row_filter, "args", None)
    if isinstance(args, dict):
        return dict(args)
    if args is not None:
        return args.model_dump() if hasattr(args, "model_dump") else vars(args)
    return {}


@router.get("/consent/check")
async def consent_check(
    request: Request,
    dataset_id: str,
    consumer_id: str,
    subject_id: str | None = None,
    purpose: str | None = None,
    recipient_role: str | None = None,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings_dep),
    _claims: dict = Depends(require_internal_scope),
):
    """The single consent decision — one endpoint, three projections.

    Three callers ask the same question and read different parts of the answer:

    | Caller | Reads |
    |---|---|
    | dataset-api PEP, at query time | ``subject_ids`` — the row filter |
    | ``ConsentStatusFunction``, at negotiation | ``consent_active``/``subject_ids`` |
    | ``ConsentPendingGuard``, before parking | ``should_ask``, ``pending_request_id`` |

    They stay on one endpoint deliberately. The projections are the same query
    under different lenses, returning all of them is cheap, and *one code path
    deciding consent* is the security-relevant property — two endpoints would be
    two chances to diverge.

    - With ``subject_id``: returns whether that specific subject has active consent.
    - Without ``subject_id``: returns all granted subject IDs (used by the
      Dataset API PEP
      to build a row-level IN-list filter).

    ``purpose`` is a comma-separated list of profile purpose slugs or IRIs — the
    reason the caller wants the data.  Matching uses ``odrl:isA`` semantics over
    the profile's local ``broader`` chain, so a consent to a parent purpose
    covers a narrower request but never the other way round.

    For a consent-required dataset an absent ``purpose`` denies: the caller has
    not said why it wants the data, so no consent can authorise it.  Callers
    that predate the purpose chain therefore fail closed rather than silently
    receiving everything.
    """
    from ...services import consent_vocabulary as vocab
    from ...services.consent_service import (
        check_consent_detail,
        get_granted_subject_ids,
    )

    purposes = [p.strip() for p in (purpose or "").split(",") if p.strip()]
    try:
        purposes = vocab.normalise_purposes(purposes)
    except vocab.VocabularyError as exc:
        raise HTTPException(422, str(exc)) from exc

    consent_required = None
    try:
        consent_required = vocab.requires_consent(vocab.resolve_dataset(dataset_id))
    except vocab.VocabularyError:
        # Leave it to the service layer, which fails closed on unknown datasets.
        pass

    ask = await _ask_projection(
        request,
        db,
        settings,
        dataset_id=dataset_id,
        consumer_id=consumer_id,
        subject_id=subject_id,
        purposes=purposes,
        recipient_role=recipient_role,
        consent_required=consent_required,
    )

    # Computed once and used by both branches below, which is the point: the
    # named-subject verdict and the audience list are the same question asked
    # about one person and about everybody, and they already share
    # `decide_for_subject` so they cannot disagree. Admission joins them there.
    admitted = await _admitted_wildcard_offers(
        request,
        settings,
        dataset_id=dataset_id,
        consumer_id=consumer_id,
        purposes=purposes,
        recipient_role=recipient_role,
    )

    if subject_id:
        active, reason, row = await check_consent_detail(
            db,
            subject_id,
            dataset_id,
            consumer_id,
            purpose=purposes,
            recipient_role=recipient_role,
            consent_required=consent_required,
            admitted_wildcard_offers=admitted,
        )
        return {
            "subject_id": subject_id,
            "dataset_id": dataset_id,
            "consumer_id": consumer_id,
            "purpose": purposes,
            "recipient_role": recipient_role,
            "consent_active": active,
            "reason": reason,
            # The legal-basis evidence of the row that decided — proof of which
            # consent state authorised access, for the PEP's audit trail.
            "legal_basis": row.legal_basis if row else None,
            **ask,
        }
    # No subject_id: return all granted subjects for this (consumer, dataset)
    granted = await get_granted_subject_ids(
        db,
        dataset_id,
        consumer_id,
        purpose=purposes,
        recipient_role=recipient_role,
        consent_required=consent_required,
        admitted_wildcard_offers=admitted,
    )
    return {
        "dataset_id": dataset_id,
        "consumer_id": consumer_id,
        "purpose": purposes,
        "recipient_role": recipient_role,
        "subject_ids": granted,
        **ask,
    }


async def _ask_projection(
    request: Request,
    db: AsyncSession,
    settings,
    *,
    dataset_id: str,
    consumer_id: str,
    subject_id: str | None,
    purposes: list[str],
    recipient_role: str | None,
    consent_required: bool | None,
) -> dict:
    """``should_ask`` and ``pending_request_id`` — the guard's half of the answer.

    ``should_ask`` answers *if consent is absent, is that a question for a
    person?*  It is deliberately independent of whether consent happens to be
    present right now, so the pending guard reads one flag instead of
    reconstructing the circle rules in Java:

    - **false** for a dataset that is not consent-gated — there is nobody to ask.
    - **false** for a party the offers already cover as a processor (§6.3). Such
      a recipient is disclosed under Art. 13(1)(e), not consented; asking anyway
      would imply a choice that does not exist and would train people to click
      through the questions that do matter.
    - **true** otherwise, including when capacity is unprovable — a redundant
      question is recoverable, a skipped one is not.

    It never leaks *who* consented: it is a boolean over the circle verdict, not
    a membership listing.  ``subject_ids`` remains the only sensitive projection
    and its exposure is unchanged.

    ``pending_request_id`` names an ask already outstanding for this tuple, so a
    re-negotiating consumer reattaches to it instead of asking the same people
    a second time.
    """
    from ...services import circle
    from ...services import consent_vocabulary as vocab
    from ...services.consent_service import find_pending_request

    pending = await find_pending_request(
        db, dataset_id, consumer_id, purpose=purposes, subject_id=subject_id
    )
    projection = {
        "should_ask": False,
        "pending_request_id": pending.id if pending else None,
    }
    if not consent_required:
        return projection

    offers = vocab.offers_covering(dataset_id, purposes, recipient_role)
    covered = await circle.is_covered_processor(
        offers,
        requester_did=consumer_id,
        identity_registry_url=settings.identity_registry_url,
        token_provider=getattr(request.app.state, "ir_token_provider", None),
    )
    projection["should_ask"] = not covered
    return projection


class ConsentAskRequest(BaseModel):
    """A parked negotiation asking the connector to put a question to people."""

    negotiation_id: str
    correlation_id: str | None = None
    dataset_id: str
    consumer_id: str
    purpose: list[str] = []
    recipient_role: str | None = None


@router.post("/consent/asks", status_code=200)
async def record_consent_ask(
    body: ConsentAskRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings=Depends(get_settings_dep),
    notifier=Depends(get_notifier),
    _claims: dict = Depends(require_internal_scope),
):
    """Record the ask behind a parked contract negotiation (§6.4).

    Called by ``ConsentPendingGuard`` when a provider-side negotiation reaches
    ``REQUESTED`` for a consent-gated dataset and no consent covers the
    requester. The identity in ``consumer_id`` is EDC's ``counterPartyId`` — a
    DCP-verified credential presentation, not a self-asserted header, which is
    the whole reason this replaced the old cross-participant
    ``POST /consent/request``.

    **Never raises for a business answer.** The caller is a state-machine guard;
    a 4xx it has to interpret would put policy back in Java. Every outcome is a
    200 with ``asked`` and a ``reason``:

    | ``asked`` | when | the guard should |
    |---|---|---|
    | true | the question was put to at least one person | park |
    | false, ``not_consent_gated`` | no data subject to ask | proceed |
    | false, ``covered_processor`` | Art. 28 disclosure, not consent (§6.3) | proceed |
    | false, ``no_subjects`` | nobody is enrolled in this dataset | proceed† |
    | false, ``unknown_dataset`` | the offer names a dataset we do not have | proceed† |
    | false, ``unknown_purpose`` | the offer names a purpose we do not have | proceed† |

    † and then be refused. "Park" is park the negotiation; "proceed" is let it
    proceed.

    "Let it proceed" is not "allow": the ODRL consent constraint still evaluates
    and still denies. It only means *parking would not help*, because no human
    decision is pending that could ever unblock it.

    Idempotent by construction: a re-negotiation for the same
    ``(subject pool, dataset, purpose, consumer)`` reattaches to the outstanding
    rows instead of asking the same people twice.
    """
    from ...services import circle
    from ...services import consent_vocabulary as vocab
    from ...services.consent_service import (
        create_consent_request,
        subject_pool_for_dataset,
    )

    def refuse(reason: str, **extra) -> dict:
        return {"asked": False, "reason": reason, "request_ids": [], **extra}

    try:
        rule = vocab.resolve_dataset(body.dataset_id)
    except vocab.VocabularyError:
        return refuse("unknown_dataset")
    if not vocab.requires_consent(rule):
        return refuse("not_consent_gated")

    try:
        purposes = vocab.normalise_purposes(body.purpose)
    except vocab.VocabularyError as exc:
        return refuse("unknown_purpose", detail=str(exc))

    offers = vocab.offers_covering(body.dataset_id, purposes, body.recipient_role)
    if await circle.is_covered_processor(
        offers,
        requester_did=body.consumer_id,
        identity_registry_url=settings.identity_registry_url,
        token_provider=getattr(request.app.state, "ir_token_provider", None),
    ):
        return refuse("covered_processor")

    subjects = await subject_pool_for_dataset(db, body.dataset_id)
    if not subjects:
        return refuse("no_subjects")

    offer = offers[0] if offers else None
    request_ids: list[str] = []
    for subject_id in subjects:
        consent = await create_consent_request(
            session=db,
            subject_id=subject_id,
            consumer_id=body.consumer_id,
            dataset_id=body.dataset_id,
            purpose=purposes,
            message="A data consumer has requested access; a contract "
            "negotiation is waiting on your decision.",
            notifier=notifier,
            recipient=offer.recipients.recipient if offer else None,
            recipient_role=(
                body.recipient_role
                or (offer.recipients.recipient_role if offer else None)
            ),
            offer_id=offer.id if offer else None,
            negotiation_id=body.negotiation_id,
            correlation_id=body.correlation_id,
        )
        request_ids.append(consent.id)
    await db.commit()

    return {
        "asked": True,
        "reason": "awaiting_consent",
        "request_ids": request_ids,
        "negotiation_id": body.negotiation_id,
        "correlation_id": body.correlation_id,
    }


# `GET /participants/check` was here, and it is gone
# (`the-owner-scope-is-a-string-nobody-grants`, 2026-09-17).
#
# It was the connector half of the membership check: `AccessScopeFunction` asked
# it per negotiation, it asked the anchor's `GET /admin/participants/check`, and
# the anchor tested a hand-kept string against `participant.allowed_scopes`. No
# code granted `owner:<alias>:partner`, `PATCH allowed_scopes` did not re-issue
# the credential that carries the same list, and DCP exists precisely so that a
# verifier does not make a central call per exchange. Membership is a constraint
# on the `memberOf` claim of the `MembershipCredential` now, evaluated inside the
# EDC from a presentation it has already verified — see
# `services/edc-extensions/.../DataspaceMembershipFunction.java`.


def _subject_dids_only(values: list[str] | None, dataset_id: str) -> list[str] | None:
    """Keep the DIDs; drop anything else, and never log what was dropped.

    **Measured 2026-09-20:** a live run recorded 22 raw email addresses in
    `QueryExecuted.authorized_subject_ids`. The PEP is not at fault in isolation
    — ds hands it the row filter's `principals`, which are registry-native by
    necessity (the receiving system keys rows on them, and in this realm the
    username *is* the email), and the real data plane echoes that list into its
    audit call. The filter needs them. The provenance record does not, and
    rulebook `L-3`/`D-2` admit codes, pseudonymous DIDs and hashes only.

    ds cannot change what another repository sends. It decides what it *writes*,
    and that decision belongs here, at the boundary into its own store.

    **Dropped, not refused.** Rejecting the call would lose the whole record —
    the consumer, the agreement, the row count, which are the accountability
    facts — and `services/dataset-api-mock` refuses the query outright when the
    audit call fails, so a 4xx here would stop every read. A thinner true record
    beats a complete false one.

    ``None`` is preserved as ``None``: "the PEP said nothing" is not "authorised
    for nobody", and the mock sends ``None`` on purpose.
    """
    if values is None:
        return None
    kept = [value for value in values if value.startswith("did:")]
    dropped = len(values) - len(kept)
    if dropped:
        # The count and the dataset, never a value — this log line exists
        # because the values are personal data.
        log.warning(
            "audit/query: dropped %d non-DID subject identifier(s) for %s — a PEP "
            "is echoing the row filter's principals; provenance records DIDs",
            dropped,
            dataset_id,
        )
    return kept


async def _attribute_served_keys(
    db: AsyncSession,
    request: Request,
    settings,
    req: QueryAuditRequest,
    reported: list[str] | None,
) -> tuple[list[str], int]:
    """Whose rows were in this response: the DIDs behind ``req.served_keys``.

    Route C of ADR-0031. The data plane knows which keys it served and must not
    learn whose they are (`D-20`); this connector holds the pairing already, so
    it answers here and records DIDs only. The consent question is asked again
    with the arguments ``/internal/dataplane/authorize`` used — the same
    consumer, dataset, purpose and wildcard admission — so the answer is the
    current grants, and a key no current grant carries (a withdrawal racing the
    read, or a key the data plane was never given) is counted, never named.

    When the data plane also reported ``authorized_subject_ids``, the result is
    narrowed to them: it cannot have served a subject it was not authorised for.
    """
    from ...services import consent_vocabulary as vocab
    from ...services.consent_service import get_granted_subjects
    from ...services.key_records import attribute_served_keys

    served = set(req.served_keys or ())
    if not served:
        return [], 0
    try:
        purposes = vocab.normalise_purposes(req.purpose or [])
    except vocab.VocabularyError:
        # Authorize refuses a purpose it cannot resolve, so no grant can have
        # served these keys: none is attributed.
        return [], len(served)
    consumer = req.consumer_id or ""
    granted = await get_granted_subjects(
        db,
        req.dataset_id,
        consumer,
        purpose=purposes,
        consent_required=True,
        admitted_wildcard_offers=await _admitted_wildcard_offers(
            request,
            settings,
            dataset_id=req.dataset_id,
            consumer_id=consumer,
            purposes=purposes,
            recipient_role=None,
        ),
    )
    return attribute_served_keys(
        ((g.subject_id, g.keys) for g in granted), served, reported
    )


@router.post("/audit/query", status_code=202)
async def audit_query(
    req: QueryAuditRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _claims: dict = Depends(require_internal_scope),
):
    """Emit a QueryExecuted provenance event from a data adapter/PEP.

    The response is ``{"status": "accepted"}`` whatever the attribution found,
    so the route tells a caller nothing about whose keys it sent (ADR-0031).
    """
    settings = get_settings()
    prov = getattr(request.app.state, "prov", None)
    authorized = _subject_dids_only(req.authorized_subject_ids, req.dataset_id)
    served_subject_ids: list[str] | None = None
    unattributed: int | None = None
    if req.served_keys is not None:
        served_subject_ids, unattributed = await _attribute_served_keys(
            db, request, settings, req, authorized
        )
        # Counts only: the keys and the DIDs are personal data.
        log.info(
            "audit/query: %s — %d served key(s), %d subject(s) attributed, "
            "%d unattributed",
            req.dataset_id,
            len(set(req.served_keys)),
            len(served_subject_ids),
            unattributed,
        )
    if prov:
        await prov.query_executed(
            data_product_id=req.dataset_id,
            provider_id=req.provider_id or settings.participant_did,
            consumer_id=req.consumer_id,
            user_id=req.user_id or req.subject_id,
            subject_id=req.subject_id,
            agreement_id=req.agreement_id,
            transfer_id=req.transfer_id,
            row_count=req.row_count,
            authorized_subject_ids=authorized,
            decision_ref=req.decision_ref,
            outcome=req.outcome,
            reason=req.reason,
            purpose=req.purpose,
            served_subject_ids=served_subject_ids,
            unattributed_key_count=unattributed,
        )
    return {"status": "accepted"}


@router.post("/registry/invalidate", status_code=200)
async def invalidate_participant_registry(
    request: Request,
    registry: ParticipantRegistry = Depends(get_participant_registry),
    _claims: dict = Depends(require_registry_invalidate),
):
    """Forget the cached participant list.

    The identity-registry calls this when it promotes, suspends or revokes a
    participant. The connector caches that list for
    `CONNECTOR_PARTICIPANT_REGISTRY_CACHE_TTL` because DSP-time membership
    checks run per negotiation and cannot afford a round trip each — but a
    change the operator just made should not wait out a timer.

    Idempotent, and a no-op for the YAML-seeded registry, which has no cache to
    drop. Never an error: a caller that cannot invalidate must not fail the
    operation that prompted it — the cache expires on its own, and a promote
    rolled back because a cache hint failed would be a far worse outcome than a
    minute of staleness.
    """
    invalidate = getattr(registry, "invalidate", None)
    if invalidate is None:
        return {"invalidated": False, "reason": "registry has no cache"}
    invalidate()
    log.info("Participant registry cache invalidated")
    return {"invalidated": True}


@router.get("/edr-jwks")
async def edr_jwks(
    _claims: dict = Depends(require_internal_scope),
):
    """The public key EDR tokens are signed with.

    A data plane in this topology is the EDR endpoint itself — upstream removed
    the proxy that used to verify the token before the request arrived — so it
    has to verify the signature, and for that it needs this key.

    It is read from the **same vault seed EDC signs with**
    (`edc.transfer.proxy.token.signer.privatekey.alias`), with the private
    component stripped. Earlier this route proxied EDC's `/v3/jwks`, which does
    not exist at 0.16 — every fetch was a 404 dressed as a 502, and nothing
    noticed because nothing consumed it.

    Serving it from the vault rather than a second copy of the key is what keeps
    rotation honest: change the seed and this answer changes with it.
    """
    settings = get_settings()
    jwk = _edr_public_jwk(settings)
    if jwk is None:
        raise HTTPException(
            503,
            "No EDR verification key configured — set CONNECTOR_EDC_VAULT_FILE "
            "and CONNECTOR_EDR_SIGNER_ALIAS to the vault seed EDC signs with.",
        )
    return {"keys": [jwk]}


@lru_cache(maxsize=4)
def _edr_public_jwk_cached(vault_file: str, alias: str) -> dict | None:
    path = Path(vault_file)
    if not path.exists():
        log.warning("EDR vault seed not found: %s", path)
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() != alias:
            continue
        try:
            jwk = json.loads(value.strip())
        except json.JSONDecodeError:
            log.warning("Vault entry %s is not a JWK", alias)
            return None
        # Public components only. `d` is the private scalar and must never
        # leave this process, grant or no grant.
        public = {
            k: v for k, v in jwk.items() if k not in {"d", "p", "q", "dp", "dq", "qi"}
        }
        # **`kid` is the vault alias, not whatever the JWK claims.** EDC stamps
        # the alias it signed with into the token header
        # (`participant-private-key`), while the seeded JWK carries its own
        # (`edr-rec-key-1`). Publishing the JWK's own kid made every
        # kid-indexed lookup miss, so a verifier had to try every key and hope.
        # Publishing the alias is what makes `kid` mean what JWKS says it means.
        public["kid"] = alias
        return public
    log.warning("Alias %s not present in %s", alias, path)
    return None


def _edr_public_jwk(settings) -> dict | None:
    if not settings.edc_vault_file:
        return None
    return _edr_public_jwk_cached(settings.edc_vault_file, settings.edr_signer_alias)
