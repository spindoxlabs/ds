"""What a dataset must say about itself, and whether it says the same as ds.

Two separate failures live here.

**A fixture that says too little.** `requires_consent` and `rows` were read with
`spec["…"]`, so an extra dataset omitting either raised `KeyError` out of
`/catalogue` — unauthenticated, and the first thing the portal calls. Defaulting
them would be worse than the crash: an absent `requires_consent` read as `False`
publishes a PII dataset as open.

**A fixture that says something different from governance.** The mock declared
`datasets.silver.meters_15m` keyed by subject DID in a column `sub`;
`governance.yaml` declares a `rec_registry` filter on `device_id`, and that is
what ds sends. Three vocabularies, no overlap, and nothing that could notice —
the dataset simply never returned a row, which is indistinguishable from a
subject who consented to nothing.
"""

from __future__ import annotations

import json
import pathlib

import pytest
import yaml

from dataset_api_mock.main import (
    DATASETS,
    REC_MEMBERS,
    REC_REGISTRY,
    _load_extra_datasets,
    _row_filter_spec,
)

GATED = "datasets.silver.meters_15m"
REPO = pathlib.Path(__file__).resolve().parents[3]
# `governance-rec`, not `governance`: the participant rename replaced the single
# directory with one per participant, and the REC is the participant whose
# datasets this mock stands in for. The file this test reconciles against has to
# be the one the provider actually publishes, or the reconciliation is vacuous.
GOVERNANCE = REPO / "services" / "connector" / "governance-rec" / "governance.yaml"
REC_FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "ds_e2e_rec.yaml"


# ── The fixture agrees with governance ────────────────────────────────────────


def _governance_row_filter(dataset: str) -> dict:
    doc = yaml.safe_load(GOVERNANCE.read_text())
    return doc["sources"][dataset]["row_filters"][0]


def test_the_gated_dataset_declares_the_filter_governance_declares():
    """Handler *and* column.

    ds builds the filter from `governance.yaml` and sends it here verbatim, so a
    fixture that names a different handler or a different column cannot be
    narrowed by any decision the platform is capable of producing.
    """
    declared = _row_filter_spec(DATASETS[GATED])
    expected = _governance_row_filter(GATED)
    assert declared["handler"] == expected["handler"] == REC_REGISTRY
    assert declared["args"]["column"] == expected["args"]["column"] == "device_id"


def test_the_gated_dataset_rows_carry_that_column():
    """A declaration the rows do not honour narrows to nothing just as silently."""
    column = _row_filter_spec(DATASETS[GATED])["args"]["column"]
    assert all(column in row for row in DATASETS[GATED]["rows"])


def test_no_row_is_keyed_by_a_subject_did():
    """The old vocabulary, pinned as gone.

    A DID in a payload column is also a privacy concern in its own right: it is
    personal data (rulebook `D-1`), and it is the one identifier every record
    about the subject shares, so rows carrying it can be joined to all of them.
    Rulebook `L-3`. (Until 2026-09-21 this said a DID is derived from an
    unsalted email hash. It is not: the registry's derivation is an HMAC keyed
    with its `ENCRYPTION_KEY`, and a subject DID is required to be opaque and
    non-reversible, the mapping kept in the registry that owns the member.)
    """
    for name, spec in DATASETS.items():
        for row in spec.get("rows") or []:
            assert not any(isinstance(value, str) and value.startswith("did:") for value in row.values()), (
                f"{name} carries a DID in its payload"
            )


def test_the_rec_fixture_matches_the_e2e_registry():
    """The mock and the real dataset-api must answer the same query the same way.

    They sit behind the same port depending on whether `fixtures/seed.sh` has
    run, and the members and sensors here are that file's. A drift between them
    makes a passing e2e run evidence about whichever backend happened to be up.
    """
    community = yaml.safe_load(REC_FIXTURE.read_text())["members"]
    for member in community.values():
        username = member["user_id"]
        assert username in REC_MEMBERS, f"{username} is in the e2e registry and not here"
        sensors = {asset["sensor_id"] for asset in member["assets"]["meter"].values()}
        assert set(REC_MEMBERS[username]["devices"]) == sensors


def test_the_unowned_device_belongs_to_nobody():
    """The negative control only controls if nothing claims it."""
    owned = {device for member in REC_MEMBERS.values() for device in member["devices"]}
    assert "ds-e2e-METER-9999" not in owned
    assert any(row["device_id"] == "ds-e2e-METER-9999" for row in DATASETS[GATED]["rows"])


CATALOGUE_FIXTURE = REC_FIXTURE.parent / "ds_e2e_catalogue.yaml"


def test_the_real_planes_catalogue_declares_the_row_policy_governance_declares():
    """Both layers, as `governance.yaml` states them, on the real dataset-api.

    `fixtures/seed.sh` imports this hand-resolved catalogue into the real
    dataset-api. It stated only the person layer, and that service refuses a
    restricted dataset whose organization layer is undeclared
    (`row_policy_undeclared`): every EDR read through the real plane was empty
    while the mock, which reads only the first filter, served it.
    """
    catalogue = yaml.safe_load(CATALOGUE_FIXTURE.read_text())["datasets"]
    declared = catalogue[GATED]["lineage"]["facets"]["governance"]["rowFilters"]
    expected = yaml.safe_load(GOVERNANCE.read_text())["sources"][GATED]["row_filters"]
    assert declared == expected


#: The organization-layer datasets: in governance and in the real plane's
#: catalogue, and nowhere in the mock (no flow sends them there).
ORGANIZATION_LAYER = (
    "datasets.gold.org_settlements",
    "datasets.gold.dso_settlements",
    "datasets.gold.withheld_settlements",
)


@pytest.mark.parametrize("dataset", ORGANIZATION_LAYER)
def test_the_organization_layer_datasets_declare_the_row_policy_governance_declares(dataset):
    """Both layers, on the real plane, exactly as governance states them.

    On the EDR path the organization layer is the real dataset-api's own
    declaration (GS-13): ds's verdict carries the consumer's organizations,
    and this catalogue alone says which column they narrow and which type
    admits them. A catalogue that dropped `org_type`, or named another column,
    would pass the consumer rows governance withholds from it.
    """
    catalogue = yaml.safe_load(CATALOGUE_FIXTURE.read_text())["datasets"]
    declared = catalogue[dataset]["lineage"]["facets"]["governance"]["rowFilters"]
    expected = yaml.safe_load(GOVERNANCE.read_text())["sources"][dataset]["row_filters"]
    assert declared == expected


def test_the_organization_layer_datasets_cover_the_three_cases():
    """A matching column, a type the dev consumer lacks, and `deny_all`."""
    doc = yaml.safe_load(GOVERNANCE.read_text())["sources"]
    layers = {name: {f["binds"]: f for f in doc[name]["row_filters"]} for name in ORGANIZATION_LAYER}
    for name in ORGANIZATION_LAYER:
        assert layers[name]["person"]["handler"] == "allow_all", name
    rows, mismatch, denied = (layers[n]["organization"] for n in ORGANIZATION_LAYER)
    assert rows["handler"] == "organization_match" and "org_type" not in rows["args"]
    assert mismatch["handler"] == "organization_match" and mismatch["args"]["org_type"]
    assert denied["handler"] == "deny_all"


def test_the_organization_layer_datasets_are_not_served_by_the_mock():
    """The real plane only: the mock implements no organization layer."""
    assert not set(ORGANIZATION_LAYER) & set(DATASETS)


def test_every_area_of_the_rec_fixture_is_one_primary_substation():
    """rec-registry schema 0.7, which the registry enforces on import.

    An area is a `boundary` and exactly one topology node, a
    `primary_substation` with the boundary's id. A 0.5 fixture was refused with
    `invalid_area_boundary`, so `seed.sh` stopped before the real plane had a
    registry to resolve members against.
    """
    community = yaml.safe_load(REC_FIXTURE.read_text())["community"]
    nodes = {node["id"]: node for node in community.get("topology") or []}
    for name, area in community["areas"].items():
        boundary = area.get("boundary") or {}
        assert boundary.get("source") and boundary.get("id"), f"area {name} has no boundary"
        assert area["topology"] == [boundary["id"]], name
        assert nodes[boundary["id"]]["type"] == "primary_substation", name


# ── A dataset must say enough to be served ────────────────────────────────────


def _extra(tmp_path, spec: dict) -> str:
    path = tmp_path / "extra.json"
    path.write_text(json.dumps({"datasets": {"datasets.bronze.thing": spec}}))
    return str(path)


def test_a_dataset_omitting_requires_consent_is_refused(tmp_path):
    """It is not defaulted, and `False` is the direction that leaks.

    A crash at startup is loud and happens once. A dataset silently published as
    open is quiet and happens on every request.
    """
    path = _extra(tmp_path, {"asset_id": "datasets.bronze.thing", "rows": []})
    with pytest.raises(RuntimeError, match="requires_consent"):
        _load_extra_datasets(path)


def test_a_dataset_omitting_rows_is_refused(tmp_path):
    """`len(spec["rows"])` was a `KeyError` out of `/catalogue`."""
    path = _extra(tmp_path, {"asset_id": "datasets.bronze.thing", "requires_consent": False})
    with pytest.raises(RuntimeError, match="rows"):
        _load_extra_datasets(path)


def test_a_dataset_omitting_its_asset_id_is_refused(tmp_path):
    """The asset id is what the agreement names, so a wrong one makes every
    verdict about some other dataset."""
    path = _extra(tmp_path, {"requires_consent": False, "rows": []})
    with pytest.raises(RuntimeError, match="asset_id"):
        _load_extra_datasets(path)


def test_a_consent_gated_dataset_without_a_row_filter_is_refused(tmp_path):
    """ds narrows these rows by one, so a dataset without one can only be served
    whole — which for a consent-gated dataset is the entire failure."""
    path = _extra(
        tmp_path,
        {"asset_id": "datasets.bronze.thing", "requires_consent": True, "rows": []},
    )
    with pytest.raises(RuntimeError, match="row filter"):
        _load_extra_datasets(path)


def test_an_external_dataset_needs_no_local_rows(tmp_path):
    """It names its upstream query instead — the one legitimate reason to omit
    `rows`, and the reason the check is not simply "every dataset has rows"."""
    path = _extra(
        tmp_path,
        {
            "asset_id": "datasets.bronze.thing",
            "requires_consent": False,
            "source": "external",
            "external_sql": "SELECT 1",
        },
    )
    assert "datasets.bronze.thing" in _load_extra_datasets(path)


def test_every_committed_dataset_passes_the_same_check():
    """The fixtures are held to what an extra dataset is held to."""
    for name, spec in DATASETS.items():
        assert spec.get("asset_id"), name
        assert "requires_consent" in spec, name
        if spec["requires_consent"]:
            assert _row_filter_spec(spec), name


# ── The grid operator's holder dataset agrees with its governance ─────────────

GRID_GOVERNANCE = REPO / "services" / "connector" / "governance-grid-operator" / "governance.yaml"
GRID = "datasets.silver.grid_meter_readings"


def test_the_holder_dataset_declares_the_filter_its_governance_declares():
    from dataset_api_mock.main import GRID_PODS, SUBJECT_KEY_MATCH

    doc = yaml.safe_load(GRID_GOVERNANCE.read_text())
    expected = doc["sources"][GRID]["row_filters"][0]
    declared = _row_filter_spec(DATASETS[GRID])
    assert declared["handler"] == expected["handler"] == SUBJECT_KEY_MATCH
    assert declared["args"] == expected["args"] == {"column": "pod", "key_type": "pod"}
    assert {row["pod"] for row in DATASETS[GRID]["rows"]} == set(GRID_PODS)
