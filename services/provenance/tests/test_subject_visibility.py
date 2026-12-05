"""The single `subject_id` follows the read lists' rule in every operator view (`L-19`).

ADR-0031 filtered `authorized_subject_ids` and `served_subject_ids`; the same
person also appears alone — the `subject_id` of a consent, a revocation, a
query — in `GET /prov/events`, in an activity's `subjectId`, and as the Agent
node the graph names by that id. Each is shown only to an operator whose own
organisation lists the subject. Anyone else gets `subjectWithheld: true` in its
place, no Agent node and no edge to one, and `404` / `[]` when asking for that
subject by id — so the filter is not an oracle either.
"""

from __future__ import annotations

import urllib.parse

import pytest

from tests import FakeMembershipLookup, make_headers, make_operator_headers

MEMBER = "did:web:community.example.org:users:member-1"
COLLECTOR = "did:web:community.example.org"
HOLDER = "did:web:holder.example.org"
DATASET = "datasets.silver.grid_meters"

COMMUNITY = make_operator_headers("community-org")
FOREIGN = make_operator_headers("grid-org")
SERVICE = make_headers(scope="provenance.read")

CONSENT = {
    "event_type": "ConsentGranted",
    "event_id": "consent-1",
    "occurred_at": "2026-12-04T09:00:00Z",
    "subject_id": MEMBER,
    "dataset_id": DATASET,
    "consumer_did": "*",
    "offer_id": "grid-release",
    "purpose": ["FlexibilityResearch"],
    "controller": "community-org",
    "controller_role": "operator",
    "collector": COLLECTOR,
    "legal_basis": {
        "basis_iri": "https://w3id.org/dpv#Consent",
        "consent_text_version": "1.0",
    },
}
READ = {
    "event_type": "QueryExecuted",
    "event_id": "read-1",
    "occurred_at": "2026-12-04T10:00:00Z",
    "data_product_id": DATASET,
    "provider_did": HOLDER,
    "consumer_did": "did:web:consumer.example.org",
    "subject_id": MEMBER,
    "row_count": 1,
}
CONSENT_ACTIVITY = "urn:activity:consent-grant:consent-1"


@pytest.fixture(autouse=True)
async def recorded(client):
    client._transport.app.state.membership_lookup = FakeMembershipLookup(
        {"community-org": {MEMBER}, "grid-org": set()}
    )
    for event in (CONSENT, READ):
        r = await client.post("/prov/events", json=event)
        assert r.status_code == 201, r.text


def _quoted(iri: str) -> str:
    return urllib.parse.quote(iri, safe="")


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_events_name_the_subject_only_to_their_community(client):
    own = (await client.get("/prov/events", headers=COMMUNITY)).json()["@graph"]
    assert {e["ds:subjectId"] for e in own} == {MEMBER}
    assert not any("ds:subjectWithheld" in e for e in own)

    for headers in (FOREIGN, SERVICE):
        body = (await client.get("/prov/events", headers=headers)).json()
        assert len(body["@graph"]) == 2
        assert all(e.get("ds:subjectWithheld") is True for e in body["@graph"])
        assert MEMBER not in str(body)
        # Everything else about the events is still there.
        consent = next(e for e in body["@graph"] if e["@type"] == "ds:ConsentGranted")
        assert consent["ds:collector"] == COLLECTOR


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_asking_by_subject_answers_only_their_community(client):
    own = await client.get(
        "/prov/events", params={"subject_id": MEMBER}, headers=COMMUNITY
    )
    assert own.json()["hydra:totalItems"] == 2
    for headers in (FOREIGN, SERVICE):
        probe = await client.get(
            "/prov/events", params={"subject_id": MEMBER}, headers=headers
        )
        assert probe.status_code == 200
        assert probe.json()["@graph"] == [] and probe.json()["hydra:totalItems"] == 0


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_an_activity_withholds_its_subject(client):
    iri = _quoted("urn:activity:query:read-1")
    [own] = (await client.get(f"/prov/activities/{iri}", headers=COMMUNITY)).json()[
        "@graph"
    ]
    assert own["subjectId"] == MEMBER
    [foreign] = (await client.get(f"/prov/activities/{iri}", headers=FOREIGN)).json()[
        "@graph"
    ]
    assert "subjectId" not in foreign and foreign["subjectWithheld"] is True
    listed = (await client.get("/prov/activities", headers=FOREIGN)).json()
    assert MEMBER not in str(listed)


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_the_subjects_agent_node_is_left_out_with_its_edges(client):
    own = (await client.get("/prov/agents", headers=COMMUNITY)).json()["@graph"]
    assert MEMBER in {n["@id"] for n in own}

    foreign = (await client.get("/prov/agents", headers=FOREIGN)).json()["@graph"]
    ids = {n["@id"] for n in foreign}
    assert MEMBER not in ids
    # Organisations are agents too, and stay.
    assert COLLECTOR in ids

    assert (
        await client.get(f"/prov/agents/{_quoted(MEMBER)}", headers=FOREIGN)
    ).status_code == 404
    assert (
        await client.get(f"/prov/agents/{_quoted(MEMBER)}", headers=COMMUNITY)
    ).status_code == 200

    lineage = f"/prov/lineage/{_quoted(CONSENT_ACTIVITY)}?direction=both&max_depth=3"
    own_graph = (await client.get(lineage, headers=COMMUNITY)).json()["@graph"]
    assert any(item.get("ds:target") == MEMBER for item in own_graph)
    foreign_body = (await client.get(lineage, headers=FOREIGN)).json()
    assert MEMBER not in str(foreign_body)
    assert any(item.get("@id") == CONSENT_ACTIVITY for item in foreign_body["@graph"])

    # Asked for as the root: as absent as an IRI that was never recorded.
    root = await client.get(f"/prov/lineage/{_quoted(MEMBER)}", headers=FOREIGN)
    assert root.status_code == 404


@pytest.mark.rule("L-19")
@pytest.mark.asyncio
async def test_the_registry_is_asked_once_per_subject_per_request(client):
    lookup = client._transport.app.state.membership_lookup
    await client.get("/prov/events", headers=FOREIGN)
    assert [did for _, did in lookup.asked] == [MEMBER]


@pytest.mark.rule("L-19", "D-20")
@pytest.mark.asyncio
async def test_a_subject_named_as_the_actor_is_withheld_too(client):
    """A per-subject read names its subject twice: `subject_id` and `user_did`.

    Both data planes send `user_id = subject_id`, and the connector falls back to
    the subject, so the operator view withheld `subject_id` and printed the same
    DID as `ds:userDid`. An actor who is not a subject of the event — a person
    of the consumer's — stays named.
    """
    actor = "did:web:consumer.example.org:users:analyst"
    for event in (
        {**READ, "event_id": "read-self", "user_did": MEMBER},
        {
            **READ,
            "event_id": "read-served",
            "subject_id": None,
            "user_did": MEMBER,
            "served_subject_ids": [MEMBER],
        },
        {**READ, "event_id": "read-analyst", "user_did": actor},
    ):
        r = await client.post("/prov/events", json=event)
        assert r.status_code == 201, r.text

    params = {"event_type": "QueryExecuted"}
    own = (await client.get("/prov/events", params=params, headers=COMMUNITY)).json()
    assert MEMBER in {e.get("ds:userDid") for e in own["@graph"]}

    for headers in (FOREIGN, SERVICE):
        body = (await client.get("/prov/events", params=params, headers=headers)).json()
        assert MEMBER not in str(body)
        withheld = [e for e in body["@graph"] if e.get("ds:userWithheld") is True]
        assert len(withheld) == 2
        assert actor in {e.get("ds:userDid") for e in body["@graph"]}
