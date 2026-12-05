"""Compliance audit log routes.

`access_log` records one dataspace-originated query each. It is written only
from the chained `QueryExecuted` domain event
(`services/event_service._record_access_log`), so every row derives from a
record that names its caller and sits in the hash chain. This router only reads.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...dependencies import get_db, get_visibility, require_read_scope
from ...db.models import AccessLogORM
from ...schemas.audit import AccessLogRead, AccessLogSummary
from ...services.visibility import Visibility

router = APIRouter()

MAX_LIMIT = 500


def _mentions_served(db: AsyncSession, subject_id: str):
    """`_mentions_subject` over `served_subject_ids` (ADR-0031)."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        return AccessLogORM.served_subject_ids.contains([subject_id])
    each = func.json_each(AccessLogORM.served_subject_ids).table_valued("value")
    return select(1).select_from(each).where(each.c.value == subject_id).exists()


def _mentions_subject(db: AsyncSession, subject_id: str):
    """`access_log.subject_ids` is a JSON array, so membership is dialect-specific.

    Postgres stores JSONB and answers with `@>`; SQLite stores JSON text and needs
    `json_each`. Both deployments matter — Postgres in production, SQLite under
    test — which is the same split `alembic/versions/0002` already carries.
    """
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        return AccessLogORM.subject_ids.contains([subject_id])
    each = func.json_each(AccessLogORM.subject_ids).table_valued("value")
    return select(1).select_from(each).where(each.c.value == subject_id).exists()


def _read_row(entry: AccessLogORM, visibility: Visibility) -> AccessLogRead:
    """One row as an operator may see it (`L-19`): own members named, all counted."""
    subjects, subject_count = visibility.project(entry.subject_ids)
    served, served_count = visibility.project(entry.served_subject_ids)
    return AccessLogRead(
        id=entry.id,
        logged_at=entry.logged_at,
        consumer_id=entry.consumer_id,
        dataset_id=entry.dataset_id,
        agreement_id=entry.agreement_id,
        transfer_id=entry.transfer_id,
        query_params=entry.query_params,
        subject_ids=subjects or [],
        subject_count=subject_count,
        rows_returned=entry.rows_returned,
        response_status=entry.response_status,
        duration_ms=entry.duration_ms,
        provider_id=entry.provider_id,
        outcome=entry.outcome,
        reason=entry.reason,
        purpose=entry.purpose,
        served_subject_ids=served,
        served_subject_count=served_count,
    )


@router.get(
    "/audit/log",
    response_model=list[AccessLogRead],
    dependencies=[Depends(require_read_scope)],
)
async def query_log(
    consumer_id: str | None = None,
    dataset_id: str | None = None,
    agreement_id: str | None = None,
    subject_id: str | None = None,
    outcome: Literal["served", "refused"] | None = None,
    from_: datetime | None = Query(default=None, alias="from"),
    until: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    visibility: Visibility = Depends(get_visibility),
):
    stmt = select(AccessLogORM)
    if consumer_id:
        stmt = stmt.where(AccessLogORM.consumer_id == consumer_id)
    if dataset_id:
        stmt = stmt.where(AccessLogORM.dataset_id == dataset_id)
    if agreement_id:
        stmt = stmt.where(AccessLogORM.agreement_id == agreement_id)
    if outcome:
        stmt = stmt.where(AccessLogORM.outcome == outcome)
    # Declared since the route was written and never applied, so "show me every
    # query that touched this person's rows" — the one question the parameter
    # exists to answer — returned the whole log instead of that person's slice.
    if subject_id:
        # **Only for a subject this operator may see named** (`L-19`). Answered
        # for anyone, the filter is the pairing the projection withholds: ask
        # with a foreign DID, read which reads come back, compare with the keys
        # the data plane served in them.
        await visibility.resolve([subject_id])
        if not visibility.shows(subject_id):
            return []
        stmt = stmt.where(_mentions_subject(db, subject_id))
    if from_:
        stmt = stmt.where(AccessLogORM.logged_at >= from_)
    if until:
        stmt = stmt.where(AccessLogORM.logged_at <= until)
    stmt = stmt.order_by(AccessLogORM.logged_at.desc()).limit(limit).offset(offset)
    result = await db.execute(stmt)
    entries = list(result.scalars().all())
    await visibility.resolve(
        did
        for e in entries
        for did in (e.subject_ids or []) + (e.served_subject_ids or [])
    )
    return [_read_row(e, visibility) for e in entries]


@router.get(
    "/audit/log/summary",
    response_model=AccessLogSummary,
    dependencies=[Depends(require_read_scope)],
)
async def log_summary(
    dataset_id: str,
    from_: datetime | None = Query(default=None, alias="from"),
    until: datetime | None = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AccessLogORM).where(AccessLogORM.dataset_id == dataset_id)
    if from_:
        stmt = stmt.where(AccessLogORM.logged_at >= from_)
    if until:
        stmt = stmt.where(AccessLogORM.logged_at <= until)
    result = await db.execute(stmt)
    entries = list(result.scalars().all())

    refused = sum(1 for e in entries if e.outcome == "refused")
    by_consumer: dict[str, int] = {}
    by_day: dict[str, int] = {}
    subjects: set[str] = set()

    for e in entries:
        by_consumer[e.consumer_id] = by_consumer.get(e.consumer_id, 0) + 1
        day = e.logged_at.date().isoformat()
        by_day[day] = by_day.get(day, 0) + 1
        if e.subject_ids:
            subjects.update(e.subject_ids)

    return AccessLogSummary(
        dataset_id=dataset_id,
        from_=from_,
        until=until,
        total_queries=len(entries),
        refused_queries=refused,
        unique_consumers=len(by_consumer),
        unique_subjects=len(subjects),
        queries_by_consumer=by_consumer,
        queries_by_day=by_day,
    )
