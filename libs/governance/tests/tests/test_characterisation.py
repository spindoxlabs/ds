"""What `ds.governance` resolves, pinned before it is replaced.

`ADR-0013` decides that `celine.governance` becomes the reference implementation of
the `governance.yaml` shape and ds imports it instead of restating it. The whole
claim of that migration is **behaviour does not change** — and nothing in this
repository said what the behaviour *was*. A merge rule is stated in three
docstrings and asserted for a handful of hand-written cases; no test resolves a
real file end to end and says what came out.

So this module is the safety net, and it is deliberately of a different kind from
the tests beside it. They assert *rules* — purpose is a union, `expose` can be
withdrawn. This one asserts *outcomes*: every dataset key in
[the corpus](../corpus/README.md), resolved, field by field, against a committed
snapshot. It has no opinion about whether any of it is right. Its only job is to
notice a change, so that a migration that meant to be transparent cannot quietly
not be.

Three layers, and they answer different questions:

1. **The snapshot** (`test_resolution_matches_the_snapshot`) — did *ds* change?
   Regenerate with `task -d libs/governance characterise:refresh` and read the
   diff. A diff is not a failure to be silenced; it is the answer.
2. **The second implementation** (`test_celine_resolves_the_corpus_identically`) —
   do ds and `celine.governance` already agree? Measured 2026-08-31 over 34
   dataset keys across seven files: **they agree on every shared field**. That is
   an assertion, not a note, so the day one of them moves is the day this says so.
3. **The declared divergences** (`TestDeclaredDivergences`) — where they *do*
   differ, and what each difference costs. Every one below was measured, not
   predicted. Each asserts **both** sides, so the migration cannot adopt one
   without a deliberate answer for it.

Delete this module when the migration is finished and the behaviour it pins is
`celine.governance`'s own. Until then, a red test here is the point of the
exercise working.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from celine.governance import GovernanceResolver as CelineResolver
from celine.governance import (
    dataspace_expose,
    effective_expose,
    exposure_conflict,
    parse_rule,
    row_filter_binds,
)
from celine.governance.merge import merge_rules
from ds.governance.resolver import GovernanceResolver

REPO = Path(__file__).resolve().parents[4]
CORPUS = Path(__file__).resolve().parents[1] / "corpus"
SNAPSHOT = CORPUS / "resolved.json"

#: Set by `task -d libs/governance characterise:refresh` to rewrite the snapshot.
REFRESH = os.getenv("DS_CHARACTERISATION_REFRESH") == "1"


# ── the corpus ────────────────────────────────────────────────────────────────


def corpus_files() -> dict[str, Path]:
    """Every governance file in the corpus, by the label the snapshot keys on.

    The three in-repo files are read **where they live**, not copied: a copy of the
    file the stack actually syncs would drift from it, and then this harness would
    be pinning the copy. The pipeline files are copies because their repository is not
    checked out here — see `corpus/README.md`.
    """
    files = {
        "connector/governance-rec": REPO
        / "services/connector/governance-rec/governance.yaml",
        "connector/governance-grid-operator": REPO
        / "services/connector/governance-grid-operator/governance.yaml",
        "connector/tests-fixture": REPO
        / "services/connector/tests/fixtures/governance.yaml",
    }
    for path in sorted(CORPUS.glob("pipelines/*.governance.yaml")):
        files[f"pipelines/{path.name.removesuffix('.governance.yaml')}"] = path
    return files


OVERLAY_BASE = CORPUS / "overlay/governance.yaml"
OVERLAY_NAME = "deployment"


def test_the_corpus_is_all_there():
    """A glob that matches nothing makes every parametrised test below vacuous.

    Named counts rather than a bare truthiness check, because that is the failure
    this repository keeps hitting: `test_schema_conformance.py` carried a glob that
    had matched nothing since the day it was written, and its `assert FILES` passed
    on the other glob's results throughout.
    """
    files = corpus_files()
    missing = {label: p for label, p in files.items() if not p.is_file()}
    assert not missing, f"corpus files missing: {missing}"
    assert len(files) == 7, f"expected 7 corpus files, found {sorted(files)}"
    assert OVERLAY_BASE.is_file(), f"no overlay base at {OVERLAY_BASE}"
    assert (OVERLAY_BASE.parent / f"governance.{OVERLAY_NAME}.yaml").is_file()


# ── projections ───────────────────────────────────────────────────────────────


def ds_view(rule: Any) -> dict[str, Any]:
    """Every field `ds.governance` models, flattened for comparison.

    Deliberately not `model_dump()`. A dump follows the model, so a field removed
    from the model disappears from the snapshot **and from the diff** — which is
    precisely the change this harness exists to catch. Listing the fields by hand
    means deleting one is a diff in this file, in the same commit.
    """
    return {
        "title": rule.title,
        "description": rule.description,
        "license": rule.license,
        "attribution": rule.attribution,
        "ownership": [[o.name, o.type] for o in rule.ownership],
        "access_level": rule.access_level,
        "access_requirements": rule.access_requirements,
        "classification": rule.classification,
        "tags": list(rule.tags),
        "retention_days": rule.retention_days,
        "documentation_url": rule.documentation_url,
        "source_system": rule.source_system,
        "user_filter_column": rule.user_filter_column,
        "row_filters": [
            {"handler": f.handler, "binds": f.binds, "args": f.args.model_dump()}
            for f in rule.row_filters
        ],
        "extra": rule.extra,
        "dcat": rule.dcat.model_dump(mode="json"),
        # `"policy": rule.policy.model_dump(...)` was the line below this one until
        # `the-dataspace-block-is-the-policy-block` folded the block into
        # `dataspace`. Deleting it here in the same change is the rule this
        # projection exists to follow: a `model_dump()` would have dropped the
        # block from the snapshot silently, and the whole point is that the move
        # shows up as a diff naming every field that moved and every value that
        # did not.
        "dataspace": rule.dataspace.model_dump(mode="json"),
        # Inherited from upstream's `GovernanceRule` at phase 1. Listed here the
        # day the field arrived: a field the model carries and this projection does
        # not is a field the snapshot cannot report, which would make the harness
        # blind to exactly the class of change it exists to catch.
        "expose": rule.expose,
        "ontology": rule.ontology.model_dump(mode="json") if rule.ontology else None,
    }


#: The fields both implementations model, in the spelling each one uses.
#:
#: The two spellings converged: ds restructured `purpose`, `consent_required` and
#: `contract_required` into a `policy:` block of its own before the canonical
#: placement settled, and `the-dataspace-block-is-the-policy-block` folded them
#: back. The projections are kept separate anyway — `row_filters` is typed on one
#: side and `list[dict]` on the other, and `expose` is tri-state here and coerced
#: there — so this compares facts, not field paths, exactly as it did when the
#: three were spelled differently.
def shared_view(rule: Any, *, celine: bool) -> dict[str, Any]:
    if celine:
        space = rule.dataspace
        dcat = rule.dcat.model_dump(mode="json") if rule.dcat else _EMPTY_DCAT
        return {
            "title": rule.title,
            "description": rule.description,
            "license": rule.license,
            "attribution": rule.attribution,
            "ownership": [[o.name, o.type] for o in rule.ownership],
            "access_level": rule.access_level,
            "access_requirements": rule.access_requirements,
            "classification": rule.classification,
            "tags": sorted(rule.tags),
            "retention_days": rule.retention_days,
            "documentation_url": rule.documentation_url,
            "source_system": rule.source_system,
            "user_filter_column": rule.user_filter_column,
            # Each side spelled the same way: `binds` resolved to its default,
            # `args` as declared (absent is empty). A layer verdict states
            # `binds` and no `args`, and two of them differ by `binds` alone.
            "row_filters": [
                {
                    "handler": f.get("handler"),
                    "binds": row_filter_binds(f),
                    "args": dict(f.get("args") or {}),
                }
                for f in rule.row_filters
            ],
            "extra": rule.extra,
            "dcat": dcat,
            "expose": bool(space and space.expose),
            "medallion": space.medallion if space else None,
            "purpose": sorted(space.purpose) if space else [],
            "consent_required": bool(space and space.consent_required),
            "contract_required": bool(space and space.contract_required),
        }
    return {
        "title": rule.title,
        "description": rule.description,
        "license": rule.license,
        "attribution": rule.attribution,
        "ownership": [[o.name, o.type] for o in rule.ownership],
        "access_level": rule.access_level,
        "access_requirements": rule.access_requirements,
        "classification": rule.classification,
        "tags": sorted(rule.tags),
        "retention_days": rule.retention_days,
        "documentation_url": rule.documentation_url,
        "source_system": rule.source_system,
        "user_filter_column": rule.user_filter_column,
        "row_filters": [
            {
                "handler": f.handler,
                "binds": f.binds,
                "args": f.args.model_dump(exclude_none=True),
            }
            for f in rule.row_filters
        ],
        "extra": rule.extra,
        "dcat": rule.dcat.model_dump(mode="json"),
        "expose": rule.dataspace.expose,
        "medallion": rule.dataspace.medallion,
        "purpose": sorted(rule.dataspace.purpose),
        "consent_required": rule.dataspace.consent_required,
        "contract_required": rule.dataspace.contract_required,
    }


_EMPTY_DCAT = {
    "publisher_uri": None,
    "themes": [],
    "language_uris": [],
    "spatial_uris": [],
    "accrual_periodicity": None,
    "conforms_to": None,
    "temporal": None,
}


def resolve_all() -> dict[str, dict[str, Any]]:
    """Every corpus file's every dataset key, resolved by ds."""
    out: dict[str, dict[str, Any]] = {}
    for label, path in corpus_files().items():
        resolver = GovernanceResolver.from_file(path)
        out[label] = {
            key: ds_view(resolver.resolve(key))
            for key in sorted(resolver.config.sources)
        }
    overlaid = GovernanceResolver.from_file_with_override(OVERLAY_BASE, OVERLAY_NAME)
    out["overlay/deployment"] = {
        key: ds_view(overlaid.resolve(key)) for key in sorted(overlaid.config.sources)
    }
    return out


# ── layer 1: the snapshot ─────────────────────────────────────────────────────


def test_resolution_matches_the_snapshot():
    """Regenerating must produce no diff.

    If this fails the resolver changed. Run
    `task -d libs/governance characterise:refresh`, **read the diff**, and decide
    whether it is the change you meant. During `ADR-0013`'s migration the answer
    for every field but the declared divergences below is *no*.
    """
    rendered = json.dumps(resolve_all(), indent=2, sort_keys=True) + "\n"
    if REFRESH:
        SNAPSHOT.write_text(rendered, encoding="utf-8")
        pytest.skip(f"snapshot rewritten: {SNAPSHOT}")
    assert SNAPSHOT.is_file(), (
        f"no snapshot at {SNAPSHOT} — create it with "
        "`task -d libs/governance characterise:refresh`"
    )
    assert SNAPSHOT.read_text(encoding="utf-8") == rendered, (
        "the resolver's output moved. Regenerate with "
        "`task -d libs/governance characterise:refresh` and read the diff."
    )


def test_the_snapshot_covers_every_dataset_key():
    """A snapshot of an empty resolution would match itself forever."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert sorted(snapshot) == sorted(list(corpus_files()) + ["overlay/deployment"])
    # 41 since 2026-09-17: 39 after the grid operator's members' readings and the
    # connector fixture's holder dataset (plan
    # `a-collector-registers-consent-at-the-holder`), plus the REC's
    # recipient-restricted pair — `datasets.gold.flex_forecast` and
    # `datasets.gold.grid_forecast`, one the dev consumer is a recipient of and
    # one it is not (`the-owner-scope-is-a-string-nobody-grants`). 44 since
    # 2026-12-05: the REC's three organization-layer datasets, the targets of
    # the `organization-rows`, `layer-verdicts` and `organization-reissue` flows.
    assert sum(len(keys) for keys in snapshot.values()) == 44, (
        "the corpus changed size — confirm that is deliberate before refreshing"
    )


# ── layer 2: the second implementation ────────────────────────────────────────


@pytest.mark.parametrize("label", sorted(corpus_files()))
def test_celine_resolves_the_corpus_identically(label: str):
    """`celine.governance` over the same file must reach the same conclusions.

    This is the measurement `ADR-0013` rests on. The two implementations were
    maintained in parallel — ds's `_merge_policy` docstring named `dataset-api`'s
    `_merge_dataspace`, a *third* copy, as its reference — and the finding is that
    the parallel maintenance held: over 34 dataset keys, every shared field agrees.
    ds's copies are both gone now; upstream's is the one that runs.

    Every difference that does exist is below, named and asserted. A failure here
    is one nobody has named yet, which makes it the interesting kind.
    """
    path = corpus_files()[label]
    ds = GovernanceResolver.from_file(path)
    celine = CelineResolver.from_file(path)
    assert sorted(ds.config.sources) == sorted(celine.config.sources)
    for key in sorted(ds.config.sources):
        assert shared_view(ds.resolve(key), celine=False) == shared_view(
            celine.resolve(key), celine=True
        ), f"{label}:{key}"


def test_celine_applies_the_overlay_identically():
    """The overlay pair, through both implementations.

    The merge is where the two were most likely to have drifted — it is the part
    each of the four parsers wrote for itself — so the deployer overlay is checked
    the same way as the base files, not assumed to follow from them.
    """
    ds = GovernanceResolver.from_file_with_override(OVERLAY_BASE, OVERLAY_NAME)
    celine = CelineResolver.from_file_with_override(OVERLAY_BASE, OVERLAY_NAME)
    assert sorted(ds.config.sources) == sorted(celine.config.sources)
    for key in sorted(ds.config.sources):
        assert shared_view(ds.resolve(key), celine=False) == shared_view(
            celine.resolve(key), celine=True
        ), key


# ── layer 3: the divergences, each measured ───────────────────────────────────


class TestDeclaredDivergences:
    """Where the two implementations disagree, and what the disagreement costs.

    Each test asserts **both** sides. The migration has to answer every one of
    them; a test that asserted only ds would let an answer be "it changed" without
    anybody deciding that.
    """

    def test_expose_is_carried_and_now_enforced(self, tmp_path):
        """[#20](https://github.com/spindoxlabs/ds/issues/20) — **closed.**

        The canonical schema has **two** exposure gates, ANDed: `expose` gates the
        catalogue and the query API, `dataspace.expose` gates the dataspace offer.
        ds modelled only the second, so `expose: false` landed in `extra` where no
        reader and no test could see it — the connector published, a consumer
        negotiated and concluded a contract, and the transfer failed at a data plane
        that was never going to serve it.

        Phase 1 carried the field. Phase 3 wired the rule, in the two places the
        defect names: `compliance.checks.check_exposure_conflict` so `validate` stops
        reporting PASS, and `provider_service._reject_unpublishable` so the sync
        refuses rather than publishing. Both **call**
        `celine.governance.exposure.exposure_conflict`; neither reimplements it,
        which is `ADR-0013` doing the job it was written for.

        This stays in the divergence class as the record of what the divergence was
        and what it cost. The assertion is now that the two implementations agree.
        """
        path = tmp_path / "governance.yaml"
        path.write_text(
            "sources:\n  a:\n    expose: false\n    dataspace:\n      expose: true\n"
        )

        ds_rule = GovernanceResolver.from_file(path).resolve("a")
        assert ds_rule.expose is False
        assert ds_rule.extra == {}
        assert ds_rule.dataspace.expose is True

        # Upstream's rule, answering on ds's own rule object because the rule *is*
        # upstream's shape now.
        assert effective_expose(ds_rule) is False
        assert dataspace_expose(ds_rule) is True
        assert exposure_conflict(ds_rule) is not None

        celine_rule = CelineResolver.from_file(path).resolve("a")
        assert exposure_conflict(ds_rule) == exposure_conflict(celine_rule)

    def test_an_unstated_expose_is_not_a_conflict(self, tmp_path):
        """What keeps phase 3 shippable ahead of the files.

        `None` means *not stated* and the catalogue gate falls back to
        `dataspace.expose`, so a file written against the old grammar cannot
        contradict itself. Measured in phase 0 and still true: **no file in the
        corpus states `expose` at all**, so nothing that ships today changes
        behaviour.
        """
        path = tmp_path / "governance.yaml"
        path.write_text("sources:\n  a:\n    dataspace:\n      expose: true\n")

        ds_rule = GovernanceResolver.from_file(path).resolve("a")
        assert ds_rule.expose is None
        assert effective_expose(ds_rule) is True
        assert exposure_conflict(ds_rule) is None

    def test_the_ds_policy_block_is_unknown_upstream(self, tmp_path):
        """`policy:` is ds's own, so upstream's *base* grammar sweeps it into `extra`.

        This was the trap phase 0 found for phase 1, and it is closed. In
        `celine-utils` 2.4 `parse_rule` split a block against the module-level
        `KNOWN_KEYS` and validated into `GovernanceRule` by name, so subclassing was
        not enough on its own: a subclass that added `policy` and reused that parser
        got a `GovernanceRuleV2` whose field was empty and whose `extra` held the
        block — the *same* silent-drop shape this migration exists to end, pointed
        the other way. ds worked around it with its own split over
        `KNOWN_KEYS | {"policy"}`.

        2.5 takes the model class and reads the keys off *its* fields, so ds passes
        `GovernanceRuleV2` and the workaround is gone. The assertion below is
        unchanged and still true, because it is not about the workaround: parsed as
        the shared shape, `policy` **is** an unknown key, and that is the honest
        answer. `extra` is where a consumer can still see what the file said.

        Deployed ds files still use `policy:` — `_fold_legacy_policy` reads it and
        folds it into `dataspace:` — so this is not hypothetical for the corpus this
        platform runs on. What changed with the fold is only where the facts land on
        ds's side; upstream still sees an unknown key, and still keeps it in `extra`
        rather than dropping it, which is what makes the deprecated spelling
        readable by both.
        """
        path = tmp_path / "governance.yaml"
        path.write_text(
            "sources:\n"
            "  a:\n"
            "    policy:\n"
            "      purpose: [P1]\n"
            "      consent:\n"
            "        required: true\n"
        )

        ds_rule = GovernanceResolver.from_file(path).resolve("a")
        assert ds_rule.dataspace.purpose == ["P1"]
        assert ds_rule.dataspace.consent_required is True
        assert ds_rule.extra == {}

        celine_rule = CelineResolver.from_file(path).resolve("a")
        assert celine_rule.extra == {
            "policy": {"purpose": ["P1"], "consent": {"required": True}}
        }

    def test_canonical_placement_wins_over_the_ds_policy_block(self, tmp_path):
        """A file stating both must behave as the schema says.

        ds-only behaviour — upstream has one placement and so cannot have a
        tie-break. Phase 2 has to keep this or a deployed file that states both
        changes meaning.
        """
        path = tmp_path / "governance.yaml"
        path.write_text(
            "sources:\n"
            "  a:\n"
            "    policy:\n"
            "      purpose: [FromPolicy]\n"
            "    dataspace:\n"
            "      purpose: [FromDataspace]\n"
        )
        rule = GovernanceResolver.from_file(path).resolve("a")
        assert rule.dataspace.purpose == ["FromDataspace"]

    def test_odrl_action_was_dropped_and_is_now_carried(self, tmp_path):
        """**Closed by phase 1**, and it was a third dropped field nobody had named.

        `dataspace.odrl_action` is in the canonical schema and in every pipeline file
        in the corpus. Before phase 1, `DataspaceSpec` had no such field and
        `dataspace` is excluded from `extra`, so ds did not merely fail to read it —
        it could not see that it had been said. `ADR-0013` names `expose` and
        `ontology` as the cost of the subset model; phase 0 found this one by
        measuring instead of predicting.

        Nothing reads it today and nothing needs to. It is carried because
        `DataspaceSpec` subclasses `DataspaceConfig`, which is the whole argument of
        the ADR working as intended: **a field ds does not read is carried by
        upstream's model instead of being dropped**, so the next reader has it.
        """
        path = tmp_path / "governance.yaml"
        path.write_text("sources:\n  a:\n    dataspace:\n      odrl_action: transfer\n")

        ds_rule = GovernanceResolver.from_file(path).resolve("a")
        assert ds_rule.dataspace.odrl_action == "transfer"
        assert (
            CelineResolver.from_file(path).resolve("a").dataspace.odrl_action
            == "transfer"
        )

    def test_ontology_never_dict_merged_and_is_now_typed(self, tmp_path):
        """**The cost `ADR-0013` states here was overstated, and phase 1 closes it.**

        The ADR says ds dict-merges `ontology` per key and so can produce a rule
        declaring both `spec` and `spec_file`, which the schema forbids. It never
        could: `extra` merges shallowly (`{**base.extra, **override.extra}`), so the
        override's whole `ontology` dict replaced the base's — the same outcome
        upstream reaches deliberately with `merge_rules`' whole replacement. Worth
        recording where it cannot go stale, because an overstated cost is still a
        wrong fact, and the argument for the migration does not need it.

        The real difference was smaller: ds had no typed field. Phase 1 inherits
        `OntologyConfig` and `merge_rules` states the whole-replacement rule
        explicitly rather than getting it by accident from a shallow dict merge —
        which is the difference between a behaviour and a coincidence.

        ds still resolves neither `spec` nor `spec_file`. That means importing the
        ontology stack, and upstream keeps resolution in the consumer for the same
        reason.
        """
        path = tmp_path / "governance.yaml"
        path.write_text(
            "defaults:\n"
            "  ontology:\n"
            "    spec: shared_map\n"
            "sources:\n"
            "  a:\n"
            "    ontology:\n"
            "      spec_file: ./local.yaml\n"
        )

        ds_rule = GovernanceResolver.from_file(path).resolve("a")
        assert ds_rule.extra == {}
        assert ds_rule.ontology.spec is None, "whole replacement, not field-wise"
        assert ds_rule.ontology.spec_file == "./local.yaml"

        celine_rule = CelineResolver.from_file(path).resolve("a")
        assert celine_rule.ontology.spec is None
        assert celine_rule.ontology.spec_file == "./local.yaml"

    def test_a_missing_file_raises_in_both(self, tmp_path):
        """**The divergence phase 0 reported upstream, and upstream took it.**

        This test used to be `..._raises_here_and_returns_empty_upstream`. `from_file`
        on an absent path returned an empty config in `celine-utils` 2.4 — the
        `CI-02` shape, and the exact behaviour ds deleted twice: `GOV-15` removed
        `auto_discover` for it, and the fix landed in ds's `from_file` on 2026-08-07
        after every `task dev:*` provider since `245ae53` had run with *no
        governance* — no datasets, no sharing offers — starting clean and logging
        nothing.

        2.5 raises, and cites that incident where it does. *Nothing was asked for*
        and *what you asked for is not there* are different states, and only the
        first is a supported mode; a caller handing over a path is always in the
        second. `auto_discover` still returns empty, which is the first.

        The assertion is kept rather than deleted: it is what would notice a
        regression, in either implementation, and the reason the behaviour exists is
        the same reason it is worth pinning.
        """
        missing = tmp_path / "nope.yaml"

        with pytest.raises(FileNotFoundError):
            GovernanceResolver.from_file(missing)

        with pytest.raises(FileNotFoundError):
            CelineResolver.from_file(missing)

    def test_a_scalar_set_to_null_in_an_override(self):
        """**Closed by phase 2, and it is the one behaviour this migration changed.**

        ds's merge was `pick(base, override)` — *override wins unless it is `None`* —
        so an overlay stating `license: null` inherited the base's licence instead of
        withdrawing it. There was no way to clear a scalar. Upstream merges on
        `exclude_unset`, which distinguishes *silent* from *said no*, and the null
        wins.

        Phase 0 declared this before it was made rather than discovering it
        afterwards, which is the only reason it is a decision and not a regression.
        It is unreachable from the corpus — `license: null` and
        `documentation_url: null` appear in every pipeline file's `defaults`, but no
        overlay states one — so the snapshot did not move by a single field when the
        merge changed underneath it.

        The change is not free-standing: `_parse_rule` had to start going through
        `model_validate` in the same phase, because `exclude_unset` is only
        meaningful if `model_fields_set` is honest, and keyword construction marks
        every field as set.
        """
        base = GovernanceResolver._parse_rule({"title": "T"})
        override = GovernanceResolver._parse_rule({"title": None})
        assert merge_rules(base, override).title is None

        assert (
            merge_rules(parse_rule({"title": "T"}), parse_rule({"title": None})).title
            is None
        )

    @pytest.mark.rule("C-10b")
    def test_malformed_row_filters_are_refused_here_and_kept_upstream(self, tmp_path):
        """ds refuses where upstream keeps the raw entry.

        ds builds `RowFilter` / `RowFilterArgs`; it used to skip anything that was not
        a dict carrying `handler` and `args`, and a filter dropped without a word is a
        dataset served unfiltered — a person filter without `args` vanished, and with
        it the consent gate. It now refuses the file, naming the entry. Upstream keeps
        `list[dict]`, so a filter missing its handler survives as a raw dict there
        (its validator, `celine-governance validate`, reports it) and a non-dict entry
        fails validation outright on both sides.
        """
        path = tmp_path / "governance.yaml"
        path.write_text(
            "sources:\n"
            "  a:\n"
            "    row_filters:\n"
            "      - handler: h1\n"
            "        args: {column: c}\n"
            "      - args: {column: c2}\n"
        )

        with pytest.raises(ValueError, match=r"row_filters\[1\] names no handler"):
            GovernanceResolver.from_file(path)

        celine_rule = CelineResolver.from_file(path).resolve("a")
        assert len(celine_rule.row_filters) == 2, (
            "kept whole, handler-less entry and all"
        )

        path.write_text("sources:\n  a:\n    row_filters: ['junk']\n")
        with pytest.raises(ValueError, match="not a mapping"):
            GovernanceResolver.from_file(path)
        with pytest.raises(Exception):
            CelineResolver.from_file(path).resolve("a")
