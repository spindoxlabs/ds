"""Domain event ingest and query routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import Settings
from ...db.models import AccessLogORM, DomainEventORM
from ...dependencies import (
    get_db,
    get_settings_dep,
    get_visibility,
    require_read_scope,
    require_write_scope,
)
from ...schemas.context import JSONLDResponse
from ...schemas.events import DomainEvent, EventIngestResponse
from ...services.chain import pseudonym
from ...services.event_service import ingest_event
from ...services.subject import verified_subject_id
from ...services.visibility import Visibility
from .audit import _mentions_served

router = APIRouter()

# Mounted WITHOUT the read/write scope dependency: a data subject holds no
# `provenance.read` scope, and must not need one to read their own history. The
# route authenticates the person instead, from their verifiable credential.
# Keeping it on a separate router is what stops a scope guard being bolted onto
# it by accident when the main router's mount changes.
subject_router = APIRouter()

MAX_LIMIT = 500


@router.post(
    "/events",
    response_model=EventIngestResponse,
    dependencies=[Depends(require_write_scope)],
)
async def ingest(
    event: DomainEvent,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    async with db.begin():
        result = await ingest_event(db, event)
    response.status_code = 200 if result.status == "duplicate" else 201
    return result


def _ld_key(field: str) -> str:
    """`consent_snapshot_hash` → `ds:consentSnapshotHash`."""
    head, *rest = field.split("_")
    return "ds:" + head + "".join(part.title() for part in rest)


def _project(
    event: DomainEventORM,
    payload_override: dict[str, Any] | None = None,
    *,
    hide_subject: bool = False,
) -> dict[str, Any]:
    """Render a stored event as expanded JSON-LD.

    Projects the event's **own** payload rather than a fixed column list. The
    payload is the validated model dump, so every field an event type declares is
    published the day that type is added — the previous projection emitted four
    columns, which meant `ConsentGranted`, `ConsentRevoked`, `DataIngested` and
    `DataDisclosed` were stored in full and served as four empty values.

    The payload is PII-free by construction (`schemas/events.py`: codes,
    pseudonymous DIDs and hashes only). Keep it that way — this publishes whatever
    an event declares.
    """
    payload = dict(
        payload_override if payload_override is not None else event.payload or {}
    )
    payload.pop("event_type", None)
    payload.pop("event_id", None)
    payload.pop("occurred_at", None)

    projected: dict[str, Any] = {
        "@id": f"urn:event:{event.id}",
        "@type": f"ds:{event.event_type}",
        "ds:occurredAt": event.occurred_at.isoformat(),
    }

    # The indexed columns are the *normalised* dimensions, shared across event
    # types: `DataIngested.dataset_id` and `CataloguePublished.data_product_id`
    # both land in `data_product_id`. Publishing them keeps a reader that filters
    # or groups across types working, and keeps the keys existing clients already
    # read — projecting only the payload silently renamed `ds:dataProductId` to
    # `ds:datasetId` for some types.
    for column, key in (
        (event.agreement_id, "ds:agreementId"),
        (event.data_product_id, "ds:dataProductId"),
        (event.provider_did, "ds:providerDid"),
        (event.consumer_did, "ds:consumerDid"),
        (None if hide_subject else event.subject_id, "ds:subjectId"),
    ):
        if column is not None:
            projected[key] = column

    # …and then the event's own fields, which is what makes a newly added event
    # type fully visible without touching this route.
    for field, value in payload.items():
        if value is None or value == [] or value == {}:
            continue
        projected.setdefault(_ld_key(field), value)
    return projected


#: The person-id lists a `QueryExecuted` carries (`chain.PERSON_LIST_FIELDS`).
_READ_SUBJECT_LISTS = (
    ("authorized_subject_ids", "authorized_subject_count"),
    ("served_subject_ids", "served_subject_count"),
)


def _hides_subject(event: DomainEventORM, visibility: Visibility) -> bool:
    """Whether this event's one subject is withheld from this operator (`L-19`)."""
    return event.subject_id is not None and not visibility.shows(event.subject_id)


def _hides_acting_subject(event: DomainEventORM, visibility: Visibility) -> bool:
    """Whether `user_did` is a subject of this event the operator may not see named.

    `user_did` is the person acting for the consumer, and ADR-0031 leaves it as
    stored. But a per-subject read names its subject as the actor too — both data
    planes send `user_id = subject_id`, and the connector falls back to the
    subject — so withholding `subject_id` and printing `user_did` named the very
    person `L-19` withholds. Withheld exactly when it is one of the event's own
    subjects and that subject is withheld; an actor who is not a subject of the
    event is unchanged.
    """
    user = (event.payload or {}).get("user_did")
    if not isinstance(user, str) or visibility.shows(user):
        return False
    payload = event.payload or {}
    subjects = {event.subject_id}
    for field, _ in _READ_SUBJECT_LISTS:
        subjects.update(payload.get(field) or [])
    return user in subjects


def _operator_payload(event: DomainEventORM, visibility: Visibility) -> dict | None:
    """An event as an operator may see it (`L-19`): own members named, all counted.

    The single `subject_id` of any event type is named only when the operator's
    organisation lists that subject, and is otherwise withheld with
    `subject_withheld: true` in its place — so the reader knows there was one.
    ``None`` when nothing changes, which projects as stored.
    """
    hide = _hides_subject(event, visibility)
    withhold_user = _hides_acting_subject(event, visibility)
    if event.event_type != "QueryExecuted" and not hide and not withhold_user:
        return None
    payload = dict(event.payload or {})
    if hide:
        payload.pop("subject_id", None)
        payload["subject_withheld"] = True
    if withhold_user:
        payload.pop("user_did", None)
        payload["user_withheld"] = True
    if event.event_type != "QueryExecuted":
        return payload
    for field, count in _READ_SUBJECT_LISTS:
        shown, total = visibility.project(payload.get(field))
        if total is None:
            continue
        payload[field] = shown
        payload[count] = total
    return payload


def _subject_payload(event: DomainEventORM, me: tuple[str, ...]) -> dict | None:
    """A dataspace read as the subject whose rows it served sees it.

    Themselves, and nobody else: not the admitted list, not the other served
    subjects, not the row count (on a read that served few, it describes the
    others) and not the unattributed count.
    """
    if event.event_type != "QueryExecuted" or event.subject_id in me:
        return None
    payload = dict(event.payload or {})
    served = payload.get("served_subject_ids") or []
    payload["served_subject_ids"] = [s for s in served if s in me]
    for hidden in ("authorized_subject_ids", "row_count", "unattributed_key_count"):
        payload.pop(hidden, None)
    return payload


def _filtered(
    stmt,
    *,
    event_type: list[str] | None,
    subject_id: str | tuple[str, ...] | None,
    dataset_id: str | None,
    consumer_did: str | None,
    provider_did: str | None,
    agreement_id: str | None,
    occurred_after: datetime | None,
    occurred_before: datetime | None,
    served_reads=None,
):
    if event_type:
        stmt = stmt.where(DomainEventORM.event_type.in_(event_type))
    if isinstance(subject_id, tuple):
        mine: ColumnElement[bool] = DomainEventORM.subject_id.in_(subject_id)
        if served_reads is not None:
            # …and the dataspace reads that served their rows (ADR-0031),
            # found through the access log's exact list. Only exact reads:
            # being admitted to one is not having been served in it.
            mine = or_(
                mine,
                and_(
                    DomainEventORM.event_type == "QueryExecuted",
                    DomainEventORM.event_id.in_(served_reads),
                ),
            )
        stmt = stmt.where(mine)
    elif subject_id:
        stmt = stmt.where(DomainEventORM.subject_id == subject_id)
    if dataset_id:
        stmt = stmt.where(DomainEventORM.data_product_id == dataset_id)
    if consumer_did:
        stmt = stmt.where(DomainEventORM.consumer_did == consumer_did)
    if provider_did:
        stmt = stmt.where(DomainEventORM.provider_did == provider_did)
    if agreement_id:
        stmt = stmt.where(DomainEventORM.agreement_id == agreement_id)
    if occurred_after:
        stmt = stmt.where(DomainEventORM.occurred_at >= occurred_after)
    if occurred_before:
        stmt = stmt.where(DomainEventORM.occurred_at <= occurred_before)
    return stmt


async def _page(
    db: AsyncSession,
    settings: Settings,
    *,
    limit: int,
    offset: int,
    visibility: Visibility | None = None,
    me: tuple[str, ...] | None = None,
    **filters,
) -> JSONLDResponse:
    total = await db.scalar(_filtered(select(func.count(DomainEventORM.id)), **filters))
    stmt = _filtered(select(DomainEventORM), **filters)
    stmt = stmt.order_by(DomainEventORM.occurred_at.desc()).limit(limit).offset(offset)
    events = (await db.execute(stmt)).scalars().all()

    if visibility is not None:
        await visibility.resolve(
            [e.subject_id for e in events if e.subject_id is not None]
            + [
                did
                for e in events
                if e.event_type == "QueryExecuted"
                for field, _ in _READ_SUBJECT_LISTS
                for did in ((e.payload or {}).get(field) or [])
            ]
        )
        projected = [
            _project(
                e,
                _operator_payload(e, visibility),
                hide_subject=_hides_subject(e, visibility),
            )
            for e in events
        ]
    elif me is not None:
        projected = [_project(e, _subject_payload(e, me)) for e in events]
    else:
        projected = [_project(e) for e in events]

    # `hydra:totalItems` matches what the federated catalogue already publishes,
    # so a client pages both the same way.
    return JSONLDResponse(
        projected,
        settings.context_url,
        meta={
            "hydra:totalItems": total or 0,
            "hydra:limit": limit,
            "hydra:offset": offset,
        },
    )


@router.get("/events", dependencies=[Depends(require_read_scope)])
async def list_events(
    event_type: Annotated[list[str] | None, Query()] = None,
    subject_id: str | None = None,
    dataset_id: str | None = None,
    consumer_did: str | None = None,
    provider_did: str | None = None,
    agreement_id: str | None = None,
    occurred_after: datetime | None = None,
    occurred_before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    visibility: Visibility = Depends(get_visibility),
):
    """The operator view: every event this participant recorded.

    Each participant runs its own provenance store, so this is already scoped to
    one participant by deployment — there is no cross-participant read to guard
    against here. Authorization is the router-level read scope.

    A subject is named only to an operator whose organisation lists them
    (`L-19`), and `subject_id=` answers only for such a subject: for anyone else
    it would be the pairing the projection withholds, asked the other way round.
    """
    if subject_id is not None:
        await visibility.resolve([subject_id])
        if not visibility.shows(subject_id):
            return JSONLDResponse(
                [],
                settings.context_url,
                meta={
                    "hydra:totalItems": 0,
                    "hydra:limit": limit,
                    "hydra:offset": offset,
                },
            )
    return await _page(
        db,
        settings,
        limit=limit,
        offset=offset,
        visibility=visibility,
        event_type=event_type,
        subject_id=subject_id,
        dataset_id=dataset_id,
        consumer_did=consumer_did,
        provider_did=provider_did,
        agreement_id=agreement_id,
        occurred_after=occurred_after,
        occurred_before=occurred_before,
    )


def _reads_that_served(db: AsyncSession, me: tuple[str, ...]):
    """The `event_id`s of the reads whose response held this subject's rows."""
    return (
        select(AccessLogORM.event_id)
        .where(AccessLogORM.event_id.is_not(None))
        .where(or_(*(_mentions_served(db, value) for value in me)))
    )


@subject_router.get("/my/events")
async def list_my_events(
    request: Request,
    event_type: Annotated[list[str] | None, Query()] = None,
    dataset_id: str | None = None,
    occurred_after: datetime | None = None,
    occurred_before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    x_subject_id: str | None = Header(default=None),
    x_user_vc: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    """A data subject's own history — what happened with their data (Art. 15).

    A **separate route**, not a projection of `GET /events`, because it
    authenticates differently: a verified VC-JWT rather than a scope. Overloading
    one route with two authentication models is how a caller ends up reaching data
    it was never granted — the same mistake the retired `X-Api-Key` made.

    `subject_id` is not a parameter here on purpose: it is taken from the verified
    credential, so it cannot be pointed at somebody else.
    """
    subject = await verified_subject_id(request, x_user_vc, x_subject_id, settings)
    # Records past retention name the subject by pseudonym (`L-18`); the subject
    # still reads them, because the right of access outlives the clear-text id.
    me = (subject, pseudonym(subject, settings.subject_pseudonym_key))
    return await _page(
        db,
        settings,
        limit=limit,
        offset=offset,
        me=me,
        served_reads=_reads_that_served(db, me),
        event_type=event_type,
        subject_id=me,
        dataset_id=dataset_id,
        consumer_did=None,
        provider_did=None,
        agreement_id=None,
        occurred_after=occurred_after,
        occurred_before=occurred_before,
    )
