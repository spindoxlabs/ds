"""A check that could not run is a FAIL, not a PASS with "skipped" in its detail.

Three steps used to pass while asserting only half of what they claim: the
status list absent (404), the cross-DID presentation probe with no token, and
the enumeration oracle with no foreign record to compare against. Each read as
covered in a green run. The local stack provides every one of those
preconditions, so each missing one is now a failure that says what is missing.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ds_e2e.cli import Format, _print_summary, console
from ds_e2e.config import E2ESettings
from ds_e2e.flows.authz_perimeter import AuthzPerimeterFlow
from ds_e2e.flows.dcp_trust import DcpTrustFlow
from ds_e2e.models import FlowResult


@pytest.fixture
def settings() -> E2ESettings:
    return E2ESettings(_env_file=None)


def test_an_unpublished_status_list_fails(settings: E2ESettings) -> None:
    http = MagicMock()
    http.raw.return_value = (404, None)
    result = FlowResult(flow_name="dcp-trust")
    DcpTrustFlow(settings, http)._check_status_list(result)

    (step,) = result.steps
    assert step.status == "FAIL"
    assert "E2E_STATUS_LIST_ID" in step.detail


def test_presentation_binding_without_a_token_fails(settings: E2ESettings) -> None:
    """Every refusal held, but the binding half never ran: not a pass."""
    http = MagicMock()
    http.raw.return_value = (401, None)
    result = FlowResult(flow_name="dcp-trust")
    DcpTrustFlow(settings, http)._check_presentation_binding(result, None)

    (step,) = result.steps
    assert step.status == "FAIL"
    assert "cross-DID" in step.detail


def test_enumeration_without_a_foreign_record_fails(settings: E2ESettings) -> None:
    """A fabricated id refused on its own proves nothing about someone else's."""
    http = MagicMock()
    http.raw.return_value = (404, None)
    http.post.side_effect = RuntimeError("403 Forbidden")
    result = FlowResult(flow_name="authz-perimeter")
    AuthzPerimeterFlow(settings, http)._check_enumeration(result, {})

    (step,) = result.steps
    assert step.status == "FAIL"
    assert step.data["provisioning"] == "RuntimeError: 403 Forbidden"


def test_the_summary_names_the_missing_settings() -> None:
    """A configuration failure is fixed by setting something: say what."""
    result = FlowResult(flow_name="organization-rows")
    result.fail_step(
        "configuration",
        "this deployment names no target for the flow, so nothing was asserted. "
        "Missing: E2E_ORG_ROWS_ASSET_ID",
    )
    with console.capture() as captured:
        _print_summary([result], Format.text, E2ESettings(_env_file=None))
    text = " ".join(captured.get().split())
    assert "FAIL organization-rows" in text
    assert "E2E_ORG_ROWS_ASSET_ID" in text
    assert "0 passed, 1 failed, 0 skipped" in text
