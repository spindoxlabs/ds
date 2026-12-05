"""Audit log schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class AccessLogEntry(BaseModel):
    consumer_id: str
    dataset_id: str
    agreement_id: str | None = None
    transfer_id: str | None = None
    query_params: dict | None = None
    subject_ids: list[str] = []
    rows_returned: int | None = None
    response_status: int | None = None
    duration_ms: int | None = None
    provider_id: str | None = None


class AccessLogRead(AccessLogEntry):
    id: str
    logged_at: datetime
    # ADR-0031. `subject_ids` and `served_subject_ids` list only the subjects
    # the reader's own organisation lists as members (`L-19`); the counts say
    # how many there are in all. NULL / absent when the record did not say.
    subject_count: int | None = None
    outcome: str | None = None
    reason: str | None = None
    purpose: list[str] | None = None
    served_subject_ids: list[str] | None = None
    served_subject_count: int | None = None

    model_config = {"from_attributes": True}


class AccessLogSummary(BaseModel):
    dataset_id: str
    from_: datetime | None = None
    until: datetime | None = None
    total_queries: int
    #: Reads recorded with `outcome="refused"` (ADR-0031), included in the total.
    refused_queries: int = 0
    unique_consumers: int
    unique_subjects: int
    queries_by_consumer: dict[str, int]
    queries_by_day: dict[str, int]
