"""A read records whom it served and why it was refused (ADR-0031, route C).

`POST /internal/audit/query` takes four optional fields from a data plane —
`served_keys`, `purpose`, `outcome`, `reason` — and this connector resolves the
served keys to the subjects behind them, against its own consent store, so the
data plane never learns the pairing (`D-20`) and provenance never sees a key
(`L-3`). Three things are pinned here:

- **compatibility**: a request without the new fields produces today's record,
  value for value, through the real bridge — the payload a provenance store
  derives its event id from;
- **validation**: malformed keys, a reason without a refusal, a refusal that
  names rows, subjects or keys, served keys without a purpose — `422`;
- **attribution**: one key → one DID, a shared key → both, a key no grant
  carries → counted not named, a withdrawn subject is not attributed, the data
  plane's own list narrows the answer, and no key value reaches a log line.
"""

from __future__ import annotations

import logging

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from connector.services import prov_bridge as bridge_module
from connector.services.consent_service import set_subject_data_sharing
from connector.services.key_records import attribute_served_keys
from tests import make_headers
from tests.test_dataplane_authorize import (
    CONSUMER,
    GATED,
    SUBJECT,
    _resolvable_subjects,  # noqa: F401 — autouse fixture, re-exported here
)

INTERNAL = make_headers(scope="connector.internal")
OTHER = "did:web:rec.dataspaces.localhost:users:sub-002"
POD_1 = "pod:EX000E00000001"
POD_2 = "pod:EX000E00000002"
SHARED = "acct:HOUSEHOLD-7"
PURPOSE = ["FlexibilityResearch"]


class _Prov:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def query_executed(self, **kw):
        self.calls.append(kw)


async def _grant(engine, subject: str, keys: list[str], *, enabled: bool = True):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        await set_subject_data_sharing(
            session,
            subject_id=subject,
            dataset_id=GATED,
            consumer_id=CONSUMER,
            enabled=enabled,
            purpose=PURPOSE,
            keys=sorted(keys),
        )


async def _audit(client, **body):
    fake = _Prov()
    client._transport.app.state.prov = fake
    payload = {
        "dataset_id": GATED,
        "consumer_id": CONSUMER,
        "agreement_id": "agr-1",
        "row_count": 2,
        **body,
    }
    r = await client.post("/internal/audit/query", headers=INTERNAL, json=payload)
    return r, fake.calls


# ── compatibility ────────────────────────────────────────────────────────────


class _CapturingClient:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def emit_event(self, event: dict) -> None:
        self.events.append(event)


@pytest.mark.rule("L-4", "L-19")
@pytest.mark.asyncio
async def test_a_request_without_the_new_fields_emits_todays_event(client, monkeypatch):
    """An old data plane, a new connector: the event is the one it always was.

    Through the real bridge, with the clock pinned, compared by value — so a key
    added to the payload (even as `null`) fails here, and the derived event id a
    provenance store computes from it cannot move.
    """
    monkeypatch.setattr(bridge_module, "_now", lambda: "2026-12-04T00:00:00+00:00")
    sink = _CapturingClient()
    client._transport.app.state.prov = bridge_module.ProvBridge(
        sink, "did:web:rec.dataspaces.localhost"
    )
    r = await client.post(
        "/internal/audit/query",
        headers=INTERNAL,
        json={
            "dataset_id": GATED,
            "consumer_id": CONSUMER,
            "agreement_id": "agr-1",
            "transfer_id": "tp-1",
            "row_count": 3,
            "authorized_subject_ids": [SUBJECT],
            "decision_ref": "a" * 64,
        },
    )
    assert r.status_code == 202, r.text
    assert r.json() == {"status": "accepted"}
    assert sink.events == [
        {
            "event_type": "QueryExecuted",
            "event_id": None,
            "occurred_at": "2026-12-04T00:00:00+00:00",
            "data_product_id": GATED,
            "provider_did": "did:web:rec.dataspaces.localhost",
            "consumer_did": CONSUMER,
            "user_did": None,
            "subject_id": None,
            "agreement_id": "agr-1",
            "transfer_id": "tp-1",
            "row_count": 3,
            "authorized_subject_ids": [SUBJECT],
            "decision_ref": "a" * 64,
        }
    ]


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_the_new_fields_are_written_only_when_set(client, monkeypatch):
    monkeypatch.setattr(bridge_module, "_now", lambda: "2026-12-04T00:00:00+00:00")
    sink = _CapturingClient()
    client._transport.app.state.prov = bridge_module.ProvBridge(
        sink, "did:web:rec.dataspaces.localhost"
    )
    r = await client.post(
        "/internal/audit/query",
        headers=INTERNAL,
        json={
            "dataset_id": GATED,
            "consumer_id": CONSUMER,
            "outcome": "refused",
            "reason": "purpose_not_agreed",
            "purpose": ["Marketing"],
        },
    )
    assert r.status_code == 202, r.text
    [event] = sink.events
    assert (event["outcome"], event["reason"], event["purpose"]) == (
        "refused",
        "purpose_not_agreed",
        ["Marketing"],
    )
    assert "served_subject_ids" not in event
    assert "unattributed_key_count" not in event


# ── validation ───────────────────────────────────────────────────────────────


@pytest.mark.rule("L-3", "L-19")
@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"served_keys": ["not-a-key"], "purpose": PURPOSE}, id="bad-key"),
        pytest.param({"served_keys": [POD_1]}, id="keys-without-purpose"),
        pytest.param(
            {"served_keys": [POD_1], "purpose": PURPOSE, "consumer_id": None},
            id="keys-without-consumer",
        ),
        pytest.param({"reason": "no_consent"}, id="reason-without-refusal"),
        pytest.param(
            {"outcome": "served", "reason": "no_consent"}, id="reason-on-served"
        ),
        pytest.param(
            {"outcome": "refused", "reason": "Not Agreed!"}, id="reason-not-a-code"
        ),
        pytest.param({"outcome": "maybe"}, id="unknown-outcome"),
        pytest.param({"outcome": "refused", "row_count": 2}, id="refusal-with-rows"),
        pytest.param(
            {
                "outcome": "refused",
                "row_count": 0,
                "served_keys": [POD_1],
                "purpose": PURPOSE,
            },
            id="refusal-with-keys",
        ),
        pytest.param(
            {"outcome": "refused", "row_count": 0, "authorized_subject_ids": [SUBJECT]},
            id="refusal-with-subjects",
        ),
        pytest.param({"purpose": [" padded "]}, id="purpose-not-a-code"),
    ],
)
@pytest.mark.asyncio
async def test_an_inconsistent_report_is_refused(client, body):
    r, calls = await _audit(client, **body)
    assert r.status_code == 422, r.text
    assert calls == []
    # A malformed key is not echoed back in the message ds writes.
    assert "not-a-key" not in str(r.json().get("detail", [{}])[0].get("msg", ""))


@pytest.mark.rule("L-12", "L-19")
@pytest.mark.asyncio
async def test_a_refusal_is_recorded_with_its_code_and_nothing_served(client):
    r, [call] = await _audit(
        client,
        outcome="refused",
        reason="purpose_not_agreed",
        purpose=["Marketing"],
        row_count=0,
    )
    assert r.status_code == 202, r.text
    assert call["outcome"] == "refused"
    assert call["reason"] == "purpose_not_agreed"
    assert call["purpose"] == ["Marketing"]
    assert call["served_subject_ids"] is None
    assert call["unattributed_key_count"] is None


# ── attribution ──────────────────────────────────────────────────────────────


@pytest.mark.rule("D-20", "L-19")
@pytest.mark.asyncio
async def test_one_served_key_names_its_one_subject(engine, client):
    await _grant(engine, SUBJECT, [POD_1])
    await _grant(engine, OTHER, [POD_2])
    r, [call] = await _audit(
        client, served_keys=[POD_1], purpose=PURPOSE, outcome="served"
    )
    assert r.status_code == 202, r.text
    assert r.json() == {"status": "accepted"}
    assert call["served_subject_ids"] == [SUBJECT]
    assert call["unattributed_key_count"] == 0
    # The keys never leave this route.
    assert POD_1 not in str(call)


@pytest.mark.rule("D-20", "L-19")
@pytest.mark.asyncio
async def test_a_shared_key_names_both_subjects(engine, client):
    await _grant(engine, SUBJECT, [POD_1, SHARED])
    await _grant(engine, OTHER, [POD_2, SHARED])
    r, [call] = await _audit(client, served_keys=[SHARED], purpose=PURPOSE)
    assert r.status_code == 202, r.text
    assert call["served_subject_ids"] == sorted([SUBJECT, OTHER])
    assert call["unattributed_key_count"] == 0


@pytest.mark.rule("L-3", "L-19")
@pytest.mark.asyncio
async def test_a_key_no_grant_carries_is_counted_never_named(engine, client, caplog):
    await _grant(engine, SUBJECT, [POD_1])
    stray = "pod:EX000E99999999"
    caplog.set_level(logging.DEBUG)
    r, [call] = await _audit(client, served_keys=[POD_1, stray], purpose=PURPOSE)
    assert r.status_code == 202, r.text
    assert call["served_subject_ids"] == [SUBJECT]
    assert call["unattributed_key_count"] == 1
    assert stray not in str(call)
    # No log line carries a key value or the DID it resolved to.
    assert "EX000E" not in caplog.text
    assert SUBJECT not in caplog.text


@pytest.mark.rule("D-20", "L-19")
@pytest.mark.asyncio
async def test_a_withdrawn_subject_is_not_attributed(engine, client):
    await _grant(engine, SUBJECT, [POD_1])
    await _grant(engine, SUBJECT, [POD_1], enabled=False)
    r, [call] = await _audit(client, served_keys=[POD_1], purpose=PURPOSE)
    assert r.status_code == 202, r.text
    assert call["served_subject_ids"] == []
    assert call["unattributed_key_count"] == 1


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_the_data_planes_own_list_narrows_the_answer(engine, client):
    await _grant(engine, SUBJECT, [SHARED])
    await _grant(engine, OTHER, [SHARED])
    r, [call] = await _audit(
        client,
        served_keys=[SHARED],
        purpose=PURPOSE,
        authorized_subject_ids=[SUBJECT],
    )
    assert r.status_code == 202, r.text
    assert call["served_subject_ids"] == [SUBJECT]
    # `authorized_subject_ids` keeps its meaning: what the data plane reported.
    assert call["authorized_subject_ids"] == [SUBJECT]


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_a_purpose_the_grant_does_not_cover_attributes_nobody(engine, client):
    await _grant(engine, SUBJECT, [POD_1])
    r, [call] = await _audit(
        client, served_keys=[POD_1], purpose=["EnergyCommunityOperation"]
    )
    assert r.status_code == 202, r.text
    assert call["served_subject_ids"] == []
    assert call["unattributed_key_count"] == 1


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_an_empty_page_serves_nobody(engine, client):
    await _grant(engine, SUBJECT, [POD_1])
    r, [call] = await _audit(client, served_keys=[], purpose=PURPOSE, row_count=0)
    assert r.status_code == 202, r.text
    assert (call["served_subject_ids"], call["unattributed_key_count"]) == ([], 0)


@pytest.mark.rule("L-19")
def test_attribution_is_sorted_and_says_nothing_about_key_order():
    grants = [("did:b", ["k:2"]), ("did:a", ["k:1", "k:3"]), ("did:c", ["k:9"])]
    assert attribute_served_keys(grants, ["k:3", "k:2", "k:4"]) == (
        ["did:a", "did:b"],
        1,
    )
    assert attribute_served_keys(grants, ["k:2"], reported=["did:a"]) == ([], 1)
