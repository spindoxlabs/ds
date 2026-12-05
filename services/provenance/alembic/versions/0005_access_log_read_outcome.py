"""access_log: the read's outcome, its reason, its purpose and whom it served

ADR-0031. A `QueryExecuted` may now say whether the read was served or refused
and why, the purpose stated for it, and — resolved by the holder's connector
from the keys its data plane served — the subjects whose rows were in the
response. The access log projects them, plus the `event_id` of the event it was
projected from, which is how `GET /prov/my/events` finds the reads a subject's
rows were served in.

All nullable, no backfill: a row written before this revision, or from an event
that states none of them, keeps NULL — "not stated", never "nobody".

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

json_type = postgresql.JSONB().with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    op.add_column("access_log", sa.Column("event_id", sa.Text(), nullable=True))
    op.add_column("access_log", sa.Column("outcome", sa.Text(), nullable=True))
    op.add_column("access_log", sa.Column("reason", sa.Text(), nullable=True))
    op.add_column("access_log", sa.Column("purpose", json_type, nullable=True))
    op.add_column(
        "access_log", sa.Column("served_subject_ids", json_type, nullable=True)
    )
    op.create_index("ix_access_log_event_id", "access_log", ["event_id"])


def downgrade() -> None:
    op.drop_index("ix_access_log_event_id", table_name="access_log")
    op.drop_column("access_log", "served_subject_ids")
    op.drop_column("access_log", "purpose")
    op.drop_column("access_log", "reason")
    op.drop_column("access_log", "outcome")
    op.drop_column("access_log", "event_id")
