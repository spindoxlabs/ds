"""The reference data plane reports what it served, and why it refused (ds ADR-0031).

ds resolves the keys a response served to the subjects behind them; this plane
sends the keys of the rows **in the page**, the purpose the consumer stated, and
`outcome`. A refusal is reported best-effort with ds's reason relayed: the read
is refused whether or not that report lands, so it never changes the `403`.
"""

from __future__ import annotations

import httpx
import pytest
from ds.governance import ALLOW, DENY, DataplaneDecision
from fastapi.testclient import TestClient

from dataset_api_mock import main
from dataset_api_mock.main import GRID_PODS, SUBJECT_KEY_MATCH

GRID = "datasets.silver.grid_meter_readings"
HEADERS = {
    "Authorization": "Bearer irrelevant-the-verifier-is-stubbed",
    "Edc-Contract-Agreement-Id": "agr-1",
    "Edc-Purpose": "FlexibilityResearch",
}


def _decision(verdict: dict, *, decision: str | None = None, reason: str | None = None) -> DataplaneDecision:
    return DataplaneDecision.model_validate(
        {
            "decision": decision or verdict["decision"],
            "reason": reason if reason is not None else verdict.get("reason"),
            "agreement_id": "agr-1",
            "transfer_id": None,
            "purpose": ["FlexibilityResearch"],
            "datasets": [verdict],
            "cache": {"ttl_seconds": 30},
        }
    )


def _keyed_allow(keys: list[str]) -> dict:
    return {
        "dataset_id": GRID,
        "decision": ALLOW,
        "reason": None,
        "row_filter": {
            "handler": SUBJECT_KEY_MATCH,
            "args": {"column": "pod", "key_type": "pod"},
            "principals": [],
            "keys": keys,
            "subject_dids": ["did:web:rec.example.org:users:ex-00001", "did:web:rec.example.org:users:ex-00002"],
        },
    }


@pytest.fixture
def posted(monkeypatch):
    """Every body this plane POSTs to ds's `/internal/audit/query`."""
    bodies: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        import json

        bodies.append(json.loads(request.content))
        return httpx.Response(202, json={"status": "accepted"})

    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(answer)
        return real(*args, **kwargs)

    async def headers():
        return {"Authorization": "Bearer svc"}

    async def consumer(_bearer):
        return "did:web:third-party.dataspaces.localhost"

    monkeypatch.setattr(main.httpx, "AsyncClient", client)
    monkeypatch.setattr(main, "_internal_headers", headers)
    monkeypatch.setattr(main, "_verified_consumer", consumer)
    return bodies


def _answers(monkeypatch, decision: DataplaneDecision):
    async def authorize(**_kwargs):
        return decision

    monkeypatch.setattr(main, "_authorize", authorize)


def _query(limit: int = 50, offset: int = 0):
    return TestClient(main.app).post(
        "/query",
        json={"sql": f"SELECT * FROM {GRID}", "limit": limit, "offset": offset},
        headers=HEADERS,
    )


@pytest.mark.rule("L-19")
def test_the_served_keys_are_the_pages_not_the_filters(monkeypatch, posted):
    """Attribution is per page: the second subject's rows are not on page one."""
    _answers(monkeypatch, _decision(_keyed_allow([f"pod:{GRID_PODS[0]}", f"pod:{GRID_PODS[1]}"])))

    first = _query(limit=2)
    assert first.status_code == 200
    assert {row["pod"] for row in first.json()["items"]} == {GRID_PODS[0]}
    [body] = posted
    assert body["served_keys"] == [f"pod:{GRID_PODS[0]}"]
    assert body["purpose"] == ["FlexibilityResearch"]
    assert body["outcome"] == "served"
    # The filter's whole list is still what it was authorised for.
    assert len(body["authorized_subject_ids"]) == 2

    posted.clear()
    second = _query(limit=2, offset=2)
    assert second.status_code == 200
    assert posted[0]["served_keys"] == [f"pod:{GRID_PODS[1]}"]


@pytest.mark.rule("L-19")
def test_an_empty_page_serves_no_key(monkeypatch, posted):
    _answers(monkeypatch, _decision(_keyed_allow([f"pod:{GRID_PODS[0]}"])))
    assert _query(limit=5, offset=40).status_code == 200
    assert posted[0]["served_keys"] == []


@pytest.mark.rule("L-19")
def test_a_filter_on_principals_reports_no_keys(monkeypatch, posted):
    """No typed key per row: the plane says nothing rather than something wrong."""
    _answers(monkeypatch, _decision({"dataset_id": GRID, "decision": ALLOW}))
    assert _query().status_code == 200
    assert "served_keys" not in posted[0]
    assert posted[0]["outcome"] == "served"


@pytest.mark.rule("L-12", "L-19")
def test_a_refusal_is_reported_with_ds_reason_and_nothing_served(monkeypatch, posted):
    deny = {"dataset_id": GRID, "decision": DENY, "reason": "purpose_not_agreed", "row_filter": None}
    _answers(monkeypatch, _decision(deny))
    response = _query()
    assert response.status_code == 403
    [body] = posted
    assert body["outcome"] == "refused"
    assert body["reason"] == "purpose_not_agreed"
    assert body["purpose"] == ["FlexibilityResearch"]
    assert body["row_count"] == 0
    for absent in ("served_keys", "authorized_subject_ids", "subject_id"):
        assert absent not in body


@pytest.mark.rule("L-12", "L-19")
def test_a_failed_refusal_report_does_not_change_the_refusal(monkeypatch):
    async def consumer(_bearer):
        return "did:web:third-party.dataspaces.localhost"

    async def unreachable():
        raise main.HTTPException(502, "Keycloak unreachable")

    monkeypatch.setattr(main, "_verified_consumer", consumer)
    monkeypatch.setattr(main, "_internal_headers", unreachable)
    deny = {"dataset_id": GRID, "decision": DENY, "reason": "no_consent", "row_filter": None}
    _answers(monkeypatch, _decision(deny))
    response = _query()
    assert response.status_code == 403
    assert "no_consent" in response.text


@pytest.mark.rule("L-19")
def test_a_reason_that_is_not_a_code_is_not_relayed(monkeypatch, posted):
    deny = {"dataset_id": GRID, "decision": DENY, "reason": "Not A Code", "row_filter": None}
    _answers(monkeypatch, _decision(deny))
    assert _query().status_code == 403
    assert posted[0]["reason"] == "unspecified"
