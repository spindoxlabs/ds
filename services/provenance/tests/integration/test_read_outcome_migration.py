"""Migration `0005` adds the read's outcome to the access log, on a real Postgres (ADR-0031).

Up from `0004` with a row already in `access_log`: the row survives with every
new column NULL ("not stated", never "nobody"); down again removes exactly the
columns it added; up once more lands at head. Then a `QueryExecuted` stating
the new fields is projected into them, and the JSONB containment the subject
view relies on finds a served subject.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from provenance.api.v1.audit import _mentions_served
from provenance.db.models import AccessLogORM
from provenance.schemas.events import QueryExecuted
from provenance.services.event_service import ingest_event

pytestmark = pytest.mark.integration

UNIT_DIR = Path(__file__).resolve().parents[2]
NEW_COLUMNS = {"event_id", "outcome", "reason", "purpose", "served_subject_ids"}
SUBJECT = "did:web:rec.example.org:users:ex-00001"


def _alembic(database_url: str, *args: str) -> None:
    env = {**os.environ, "PROVENANCE_DATABASE_URL": database_url, "DS_ENV": "dev"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=UNIT_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


async def _columns(conn) -> set[str]:
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'access_log'"
    )
    return {r["column_name"] for r in rows}


@pytest.mark.rule("L-12", "L-19")
async def test_0005_up_and_down_keeps_existing_rows(empty_database: str) -> None:
    _alembic(empty_database, "upgrade", "0004")
    dsn = empty_database.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(
            "INSERT INTO access_log (id, consumer_id, dataset_id, subject_ids)"
            " VALUES ('row-1', 'did:web:consumer.test', 'meters', $1::jsonb)",
            f'["{SUBJECT}"]',
        )
        assert not (NEW_COLUMNS & await _columns(conn))
    finally:
        await conn.close()

    _alembic(empty_database, "upgrade", "0005")
    conn = await asyncpg.connect(dsn)
    try:
        assert NEW_COLUMNS <= await _columns(conn)
        row = await conn.fetchrow("SELECT * FROM access_log WHERE id = 'row-1'")
        assert all(row[c] is None for c in NEW_COLUMNS)
    finally:
        await conn.close()

    _alembic(empty_database, "downgrade", "0004")
    conn = await asyncpg.connect(dsn)
    try:
        assert not (NEW_COLUMNS & await _columns(conn))
        assert await conn.fetchval("SELECT count(*) FROM access_log") == 1
    finally:
        await conn.close()

    _alembic(empty_database, "upgrade", "head")


@pytest.mark.rule("L-19")
async def test_a_served_read_is_projected_and_found_by_its_subject(
    empty_database: str,
) -> None:
    _alembic(empty_database, "upgrade", "head")
    engine = create_async_engine(empty_database)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        event = QueryExecuted.model_validate(
            {
                "event_type": "QueryExecuted",
                "event_id": "q-served",
                "occurred_at": "2026-12-04T10:00:00Z",
                "data_product_id": "meters",
                "consumer_did": "did:web:consumer.test",
                "outcome": "served",
                "purpose": ["FlexibilityResearch"],
                "served_subject_ids": [SUBJECT],
            }
        )
        async with factory() as session, session.begin():
            await ingest_event(session, event)
        async with factory() as session:
            from sqlalchemy import select

            found = (
                (
                    await session.execute(
                        select(AccessLogORM).where(_mentions_served(session, SUBJECT))
                    )
                )
                .scalars()
                .all()
            )
        assert [(r.event_id, r.outcome, r.purpose) for r in found] == [
            ("q-served", "served", ["FlexibilityResearch"])
        ]
    finally:
        await engine.dispose()
