"""A read records whom it served and why it was refused (ADR-0031).

`QueryExecuted` gains `outcome`, `reason`, `purpose`, `served_subject_ids` and
`unattributed_key_count`, written only when set. Pinned here:

- **compatibility** — an event stating none of them is stored and identified
  exactly as before: the derived event id is pinned by value, computed with the
  schema as it was at `1cc08c5`;
- **recording** — the access log projects them (migration `0005`), `GET
  /audit/log` filters on `outcome`, the summary counts `refused_queries`, and
  retention pseudonymises `served_subject_ids` with the chain still verifying;
- **who sees whom** (`L-19`) — an operator sees a read's subjects only when
  their own organisation lists them as members (asked of the membership registry
  with the operator's token), and every other subject as a count; a service
  token, a seat the registry does not answer and a pseudonym see counts;
- **the subject view** — a member sees a read that served their rows in
  `GET /prov/my/events`, with only themselves in it; a member who was admitted
  but not served does not, and neither does a refused read.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from provenance.db.models import AccessLogORM, DomainEventORM, ProvNodeORM
from provenance.schemas.events import QueryExecuted
from provenance.services import chain
from provenance.services.event_service import content_event_id

from tests import FakeMembershipLookup, make_headers, make_operator_headers
from tests.test_my_events_login import person_client, vc_headers  # noqa: F401

HOLDER = "did:web:holder.example.org"
CONSUMER = "did:web:consumer.example.org"
MEMBER = "did:web:community.example.org:users:member-1"
NEIGHBOUR = "did:web:community.example.org:users:member-2"
# `person_client` binds this subject to its login.
SUBJECT = "did:web:rec.dataspaces.localhost:users:sub-001"
OLD = datetime.now(timezone.utc) - timedelta(days=400)

#: The holder's own operator, whose organisation lists the subjects (the holder
#: is the community), and another organisation's, which lists nobody here.
COMMUNITY_OPERATOR = make_operator_headers("community-org")
FOREIGN_OPERATOR = make_operator_headers("grid-org")
#: A seat the registry refuses: the lookup answers nothing for it.
VIEWER = make_operator_headers("community-org", groups=("/ds-participant-viewer",))


def read(event_id: str, **extra) -> dict:
    return {
        "event_type": "QueryExecuted",
        "event_id": event_id,
        "occurred_at": "2026-12-04T10:00:00Z",
        "data_product_id": "urn:dataset:meters",
        "provider_did": HOLDER,
        "consumer_did": CONSUMER,
        "agreement_id": "agr-1",
        "row_count": 4,
        "authorized_subject_ids": [MEMBER, NEIGHBOUR],
        **extra,
    }


async def ingest(client, *events: dict) -> None:
    for event in events:
        r = await client.post("/prov/events", json=event)
        assert r.status_code == 201, r.text


@pytest.fixture
def factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def rosters(client):
    lookup = FakeMembershipLookup(
        {"community-org": {MEMBER, NEIGHBOUR, SUBJECT}, "grid-org": set()}
    )
    client._transport.app.state.membership_lookup = lookup
    return lookup


# ── compatibility ────────────────────────────────────────────────────────────

#: Computed with `services/provenance/src/provenance/schemas/events.py` at
#: `1cc08c5`, before these fields existed. If it moves, every retried
#: `QueryExecuted` from an old connector would be stored twice (`L-4`).
PINNED_EVENT = {
    "event_type": "QueryExecuted",
    "occurred_at": "2026-12-04T00:00:00+00:00",
    "data_product_id": "datasets.silver.meters",
    "provider_did": "did:web:holder.example.org",
    "consumer_did": "did:web:consumer.example.org",
    "agreement_id": "agr-1",
    "transfer_id": "tp-1",
    "row_count": 3,
    "authorized_subject_ids": ["did:web:holder.example.org:users:a"],
    "decision_ref": "a" * 64,
}
PINNED_ID = "sha256:714bdfd55d3cca19e765c1375aec81da3198a41ccfb6483ca4571f7d4719e9f5"


@pytest.mark.rule("L-4", "L-19")
def test_an_event_without_the_new_fields_keeps_its_id_byte_for_byte():
    event = QueryExecuted.model_validate(PINNED_EVENT)
    assert content_event_id(event) == PINNED_ID
    dumped = event.model_dump(mode="json")
    for name in (
        "outcome",
        "reason",
        "purpose",
        "served_subject_ids",
        "unattributed_key_count",
    ):
        assert name not in dumped


@pytest.mark.rule("L-4", "L-19")
@pytest.mark.asyncio
async def test_an_old_event_is_stored_and_projected_as_before(client, factory):
    body = dict(PINNED_EVENT)
    r = await client.post("/prov/events", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["event_id"] == PINNED_ID
    async with factory() as s:
        row = (await s.execute(select(DomainEventORM))).scalar_one()
        log = (await s.execute(select(AccessLogORM))).scalar_one()
    assert set(row.payload) == {
        "event_type",
        "event_id",
        "occurred_at",
        "data_product_id",
        "provider_did",
        "consumer_did",
        "user_did",
        "subject_id",
        "agreement_id",
        "transfer_id",
        "row_count",
        "authorized_subject_ids",
        "decision_ref",
    }
    assert (log.outcome, log.reason, log.purpose, log.served_subject_ids) == (
        None,
        None,
        None,
        None,
    )
    assert log.event_id == PINNED_ID


# ── recording ────────────────────────────────────────────────────────────────


@pytest.mark.rule("L-12", "L-19")
@pytest.mark.asyncio
async def test_the_read_and_its_refusal_are_recorded_and_filtered(
    client, factory, rosters
):
    await ingest(
        client,
        read(
            "q-served",
            outcome="served",
            purpose=["FlexibilityResearch"],
            served_subject_ids=[MEMBER],
            unattributed_key_count=0,
        ),
        read(
            "q-refused",
            outcome="refused",
            reason="purpose_not_agreed",
            purpose=["Marketing"],
            row_count=0,
            authorized_subject_ids=None,
        ),
    )
    async with factory() as s:
        logs = {
            e.event_id: e for e in (await s.execute(select(AccessLogORM))).scalars()
        }
    assert logs["q-served"].served_subject_ids == [MEMBER]
    assert logs["q-served"].purpose == ["FlexibilityResearch"]
    assert (logs["q-refused"].outcome, logs["q-refused"].reason) == (
        "refused",
        "purpose_not_agreed",
    )

    refused = (
        await client.get("/audit/log?outcome=refused", headers=COMMUNITY_OPERATOR)
    ).json()
    assert [(e["outcome"], e["reason"]) for e in refused] == [
        ("refused", "purpose_not_agreed")
    ]
    assert refused[0]["purpose"] == ["Marketing"]
    served = (await client.get("/audit/log?outcome=served")).json()
    assert len(served) == 1

    summary = (
        await client.get("/audit/log/summary?dataset_id=urn:dataset:meters")
    ).json()
    assert (summary["total_queries"], summary["refused_queries"]) == (2, 1)


@pytest.mark.rule("L-19")
@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({"reason": "no_consent"}, id="reason-without-refusal"),
        pytest.param(
            {"outcome": "refused", "served_subject_ids": [MEMBER]},
            id="refusal-that-served",
        ),
        pytest.param({"outcome": "refused", "row_count": 3}, id="refusal-with-rows"),
        pytest.param({"outcome": "refused", "reason": "Nope!"}, id="reason-not-a-code"),
        pytest.param({"unattributed_key_count": -1}, id="negative-count"),
    ],
)
@pytest.mark.asyncio
async def test_an_inconsistent_read_is_refused(client, extra):
    body = read("q-bad", **extra)
    r = await client.post("/prov/events", json=body)
    assert r.status_code == 422, r.text


@pytest.mark.rule("L-18", "L-19")
@pytest.mark.asyncio
async def test_retention_pseudonymises_the_served_subjects(client, factory):
    await ingest(
        client,
        read(
            "q-old",
            occurred_at=OLD.isoformat(),
            outcome="served",
            served_subject_ids=[MEMBER],
        ),
    )
    async with factory() as s:
        result = await chain.apply_retention(s, days=365)
        await s.commit()
    assert result.events == 1 and result.access_log == 1
    async with factory() as s:
        row = (await s.execute(select(DomainEventORM))).scalar_one()
        log = (await s.execute(select(AccessLogORM))).scalar_one()
    assert row.payload["served_subject_ids"] == [chain.pseudonym(MEMBER)]
    assert log.served_subject_ids == [chain.pseudonym(MEMBER)]
    verify = (await client.get("/prov/chain/verify")).json()
    assert verify["ok"] is True, verify


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_graph_carries_the_count_never_the_served_ids(client, factory):
    await ingest(client, read("q-1", outcome="served", served_subject_ids=[MEMBER]))
    async with factory() as s:
        metas = [
            n.external_meta
            for n in (await s.execute(select(ProvNodeORM))).scalars()
            if n.external_meta and "servedSubjectCount" in n.external_meta
        ]
    assert metas and metas[0]["servedSubjectCount"] == 1
    assert "servedSubjectIds" not in metas[0]


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_graph_names_admitted_subjects_only_to_their_community(
    client, rosters
):
    """A read's activity node repeats `authorized_subject_ids`: the same rule there."""
    await ingest(client, read("q-1", outcome="served", served_subject_ids=[MEMBER]))
    iri = "urn:activity:query:q-1"
    for path in ("/prov/activities", f"/prov/activities/{iri}", f"/prov/lineage/{iri}"):
        foreign = (await client.get(path, headers=FOREIGN_OPERATOR)).json()
        own = (await client.get(path, headers=COMMUNITY_OPERATOR)).json()
        assert MEMBER not in str(foreign) and NEIGHBOUR not in str(foreign), path
        assert "'authorizedSubjectCount': 2" in str(foreign), path
        assert "[" + repr(MEMBER) + ", " + repr(NEIGHBOUR) + "]" in str(own), path


# ── who sees whom (L-19) ─────────────────────────────────────────────────────


def _events(body: dict) -> list[dict]:
    return [e for e in body["@graph"] if e["@type"] == "ds:QueryExecuted"]


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_community_operator_sees_its_own_members(client, rosters):
    """The holder is the community: it registered these members itself."""
    await ingest(client, read("q-1", outcome="served", served_subject_ids=[MEMBER]))
    [event] = _events(
        (await client.get("/prov/events", headers=COMMUNITY_OPERATOR)).json()
    )
    assert event["ds:servedSubjectIds"] == [MEMBER]
    assert event["ds:servedSubjectCount"] == 1
    assert event["ds:authorizedSubjectIds"] == [MEMBER, NEIGHBOUR]
    assert event["ds:authorizedSubjectCount"] == 2
    # Asked with the operator's own token, about the operator's organisation.
    assert rosters.tokens and all(t for t in rosters.tokens)
    assert {org for org, _ in rosters.asked} == {"community-org"}

    [row] = (await client.get("/audit/log", headers=COMMUNITY_OPERATOR)).json()
    assert row["served_subject_ids"] == [MEMBER]
    assert row["subject_ids"] == [MEMBER, NEIGHBOUR]


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_another_organisations_operator_sees_counts_only(client, rosters):
    """The holder is not the community: `D-20` holds, in both lists."""
    await ingest(client, read("q-1", outcome="served", served_subject_ids=[MEMBER]))
    body = (await client.get("/prov/events", headers=FOREIGN_OPERATOR)).json()
    [event] = _events(body)
    assert "ds:servedSubjectIds" not in event
    assert "ds:authorizedSubjectIds" not in event
    assert (event["ds:servedSubjectCount"], event["ds:authorizedSubjectCount"]) == (
        1,
        2,
    )
    assert MEMBER not in str(body) and NEIGHBOUR not in str(body)

    log = (await client.get("/audit/log", headers=FOREIGN_OPERATOR)).json()
    assert log[0]["served_subject_ids"] == [] and log[0]["subject_ids"] == []
    assert (log[0]["served_subject_count"], log[0]["subject_count"]) == (1, 2)
    # The filter is not an oracle: a foreign DID matches nothing.
    probe = await client.get(
        "/audit/log", params={"subject_id": MEMBER}, headers=FOREIGN_OPERATOR
    )
    assert probe.json() == []


@pytest.mark.rule("L-19")
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(make_headers(scope="provenance.read"), id="service-token"),
        pytest.param(VIEWER, id="seat-the-registry-does-not-answer"),
    ],
)
@pytest.mark.asyncio
async def test_a_caller_the_registry_does_not_answer_sees_counts(
    client, rosters, headers
):
    if headers is VIEWER:
        # The registry refuses this seat: it holds no membership read.
        rosters.rosters = {}
    await ingest(client, read("q-1", outcome="served", served_subject_ids=[MEMBER]))
    body = (await client.get("/prov/events", headers=headers)).json()
    [event] = _events(body)
    assert "ds:servedSubjectIds" not in event
    assert event["ds:servedSubjectCount"] == 1
    assert MEMBER not in str(body)


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_filter_applies_to_old_records_too(client, rosters):
    """A record from before ADR-0031 names admitted subjects only — filtered alike."""
    await ingest(client, read("q-old-style"))
    [foreign] = _events(
        (await client.get("/prov/events", headers=FOREIGN_OPERATOR)).json()
    )
    assert "ds:authorizedSubjectIds" not in foreign
    assert foreign["ds:authorizedSubjectCount"] == 2
    assert "ds:servedSubjectCount" not in foreign
    [own] = _events(
        (await client.get("/prov/events", headers=COMMUNITY_OPERATOR)).json()
    )
    assert own["ds:authorizedSubjectIds"] == [MEMBER, NEIGHBOUR]


@pytest.mark.rule("L-19", "L-18")
@pytest.mark.asyncio
async def test_a_pseudonym_is_never_looked_up(client, factory, rosters):
    await ingest(
        client,
        read(
            "q-old",
            occurred_at=OLD.isoformat(),
            outcome="served",
            served_subject_ids=[MEMBER],
        ),
    )
    async with factory() as s:
        await chain.apply_retention(s, days=365)
        await s.commit()
    [event] = _events(
        (await client.get("/prov/events", headers=COMMUNITY_OPERATOR)).json()
    )
    assert "ds:servedSubjectIds" not in event
    assert event["ds:servedSubjectCount"] == 1
    assert not any(did.startswith("pseud:") for _, did in rosters.asked)


# ── the subject view ─────────────────────────────────────────────────────────


@pytest.mark.rule("L-11", "L-19")
@pytest.mark.asyncio
async def test_a_served_subject_sees_the_read_with_only_themselves(
    client,
    person_client,  # noqa: F811
):
    await ingest(
        client,
        read(
            "q-mine",
            outcome="served",
            purpose=["FlexibilityResearch"],
            authorized_subject_ids=[SUBJECT, NEIGHBOUR],
            served_subject_ids=[SUBJECT, NEIGHBOUR],
            unattributed_key_count=1,
        ),
        # Admitted, not served: being admitted to a read is not being in it.
        read(
            "q-admitted",
            authorized_subject_ids=[SUBJECT, NEIGHBOUR],
            served_subject_ids=[NEIGHBOUR],
            outcome="served",
        ),
        # A refusal served nobody.
        read(
            "q-refused",
            outcome="refused",
            reason="no_consent",
            row_count=0,
            authorized_subject_ids=None,
        ),
        # A pre-ADR-0031 read names admitted subjects only: not shown.
        read("q-old-style", authorized_subject_ids=[SUBJECT]),
    )
    body = (await person_client.get("/prov/my/events", headers=vc_headers())).json()
    assert body["hydra:totalItems"] == 1
    [event] = body["@graph"]
    assert event["@type"] == "ds:QueryExecuted"
    assert event["ds:servedSubjectIds"] == [SUBJECT]
    assert event["ds:consumerDid"] == CONSUMER
    assert event["ds:purpose"] == ["FlexibilityResearch"]
    for hidden in (
        "ds:authorizedSubjectIds",
        "ds:rowCount",
        "ds:unattributedKeyCount",
    ):
        assert hidden not in event
    assert NEIGHBOUR not in str(body)


@pytest.mark.rule("L-11", "L-18", "L-19")
@pytest.mark.asyncio
async def test_a_pseudonymised_read_still_reaches_its_subject(
    client,
    person_client,  # noqa: F811
    factory,
):
    await ingest(
        client,
        read(
            "q-old",
            occurred_at=OLD.isoformat(),
            outcome="served",
            served_subject_ids=[SUBJECT],
        ),
    )
    async with factory() as s:
        await chain.apply_retention(s, days=365)
        await s.commit()
    body = (await person_client.get("/prov/my/events", headers=vc_headers())).json()
    assert body["hydra:totalItems"] == 1
    assert body["@graph"][0]["ds:servedSubjectIds"] == [chain.pseudonym(SUBJECT)]


# ── the registry lookup itself ───────────────────────────────────────────────


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_the_lookup_asks_the_registry_with_the_operators_token():
    import httpx

    from provenance.services.visibility import MembershipLookup

    seen: list[tuple[str, str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        did = request.url.params["user_did"]
        org = request.url.params["organization"]
        seen.append((request.headers["authorization"], org, did))
        if org == "refused-org":
            return httpx.Response(403, json={"detail": "not yours"})
        if did == "did:web:x:down":
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"member": did == MEMBER})

    lookup = MembershipLookup(
        "http://registry.test", transport=httpx.MockTransport(answer)
    )
    found = await lookup.members(
        "op-token",
        "operator-1",
        ["community-org", "refused-org"],
        {MEMBER, NEIGHBOUR, "did:web:x:down"},
    )
    assert found == {MEMBER}
    assert {auth for auth, _, _ in seen} == {"Bearer op-token"}
    # Answers are reused per caller; refusals and outages are not cached.
    before = len(seen)
    await lookup.members("op-token", "operator-1", ["community-org"], {MEMBER})
    assert len(seen) == before


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_an_unfiltered_granted_read_lists_in_the_access_log(client):
    """A dataset with no row filter (community data) is served with no subject lists.

    The data plane reports `authorized_subject_ids: null` by contract for such a read,
    and the row keeps the null. Listing the log must still answer, with no subject named
    or counted: v0.7.0 answered 500 here.
    """
    await ingest(
        client,
        read(
            "q-open",
            data_product_id="urn:dataset:community-kpi",
            outcome="served",
            purpose=["statistics"],
            row_count=21,
            authorized_subject_ids=None,
        ),
    )
    r = await client.get(
        "/audit/log?dataset_id=urn:dataset:community-kpi", headers=COMMUNITY_OPERATOR
    )
    assert r.status_code == 200, r.text
    [entry] = r.json()
    assert entry["rows_returned"] == 21
    assert entry["subject_ids"] == []
    assert entry["subject_count"] is None
    assert entry["served_subject_ids"] is None
