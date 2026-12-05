from __future__ import annotations

from ds_e2e.flows.api_contract import ApiContractFlow
from ds_e2e.flows.authz_perimeter import AuthzPerimeterFlow
from ds_e2e.flows.base import BaseFlow
from ds_e2e.flows.catalog_discovery import CatalogDiscoveryFlow
from ds_e2e.flows.chains import (
    ChainCommunityFlow,
    ChainPartnerFlow,
    ChainUnbundlingFlow,
)
from ds_e2e.flows.collector_holder import CollectorHolderFlow
from ds_e2e.flows.consent_purpose import ConsentPurposeFlow
from ds_e2e.flows.consent_request import ConsentRequestFlow
from ds_e2e.flows.consent_withdrawal import ConsentWithdrawalFlow
from ds_e2e.flows.dcp_trust import DcpTrustFlow
from ds_e2e.flows.fail_closed import FailClosedFlow
from ds_e2e.flows.holder_keys import HolderKeysFlow
from ds_e2e.flows.lineage import LineageFlow
from ds_e2e.flows.onboarding_seam import OnboardingSeamFlow
from ds_e2e.flows.org_onboarding import OrgOnboardingFlow
from ds_e2e.flows.organisation_token import OrganisationTokenFlow
from ds_e2e.flows.organization_layer import (
    LayerVerdictsFlow,
    OrganizationReissueFlow,
    OrganizationRowsFlow,
)
from ds_e2e.flows.provider_withdrawal import ProviderWithdrawalFlow
from ds_e2e.flows.recipient_restriction import RecipientRestrictionFlow
from ds_e2e.flows.semantic_model import SemanticModelFlow
from ds_e2e.flows.smoke import SmokeFlow
from ds_e2e.flows.two_providers import TwoProvidersFlow
from ds_e2e.flows.uc1 import UC1Flow
from ds_e2e.flows.uc2 import UC2Flow
from ds_e2e.flows.uc3 import UC3Flow
from ds_e2e.flows.user_authority import UserAuthorityFlow
from ds_e2e.flows.wildcard_admission import WildcardAdmissionFlow

# Ordered cheapest-and-most-fundamental first: a failing contract or trust-chain
# assertion explains most downstream failures, so `--flow all` surfaces it before
# spending minutes on DSP round trips.
FLOW_REGISTRY: dict[str, type[BaseFlow]] = {
    "api-contract": ApiContractFlow,
    "authz-perimeter": AuthzPerimeterFlow,
    "user-authority": UserAuthorityFlow,
    "dcp-trust": DcpTrustFlow,
    "consent-purpose": ConsentPurposeFlow,
    "consent-request": ConsentRequestFlow,
    # Beside `consent-request`, which covers the *interactive* path — an ask is
    # raised and a person decides. This one covers the standing path's blind
    # spot: who an offer-scoped grant already made admits without anyone being
    # asked at all.
    #
    # **Before `smoke`, and it has to be.** Its cleanup *deletes* its own
    # `household-energy-flexibility` rows rather than withdrawing them — a
    # subject withdrawal cannot be re-provisioned over since
    # `a-withdrawal-is-the-subjects-to-lift`, and leaving one here made
    # `onboarding-seam` fail with a 409 that had nothing to do with it. The
    # delete is scoped to this subject, this offer and the two consumer ids this
    # flow writes, so running it before `smoke` keeps it clear of the standing
    # wildcard `smoke` leaves for `consent-withdrawal`.
    "wildcard-admission": WildcardAdmissionFlow,
    "org-onboarding": OrgOnboardingFlow,
    # Beside `org-onboarding` because the two are neighbours by name and by
    # nothing else: that one admits an **organisation** to the dataspace, this one
    # is the seam a service crosses to admit a **person** to a REC. Conflating
    # them would be a large mistake made quietly, so they run next to each other
    # where the difference is visible.
    "onboarding-seam": OnboardingSeamFlow,
    # **Before every negotiating flow, and that is a requirement rather than a
    # preference.** It takes the provider's whole catalogue off offer and puts it
    # back, and EDC refuses to delete an asset a counterparty has negotiated for
    # (409, correctly reported). Run after `uc1`, most assets are under agreement
    # and the flow can prove very little; run here, straight after a clean, and
    # it proves the whole cycle.
    #
    # It restores in `execute` and again in `cleanup`, so a failure costs the
    # flows after it nothing.
    "provider-withdrawal": ProviderWithdrawalFlow,
    "uc1": UC1Flow,
    "uc2": UC2Flow,
    "uc3": UC3Flow,
    "chain-community": ChainCommunityFlow,
    "chain-partner": ChainPartnerFlow,
    "chain-unbundling": ChainUnbundlingFlow,
    # Beside `catalog-discovery`: both read what the provider has already
    # published rather than negotiating for it, and both need the provider sync
    # to have run. This one is read-only on every service it touches.
    "semantic-model": SemanticModelFlow,
    "catalog-discovery": CatalogDiscoveryFlow,
    "lineage": LineageFlow,
    "two-providers": TwoProvidersFlow,
    # Beside `two-providers`, and for the same reason it exists: both are about
    # *which* counterparty, and this one is about a provider choosing which
    # counterparties may see a dataset at all. Read-mostly — it negotiates twice
    # and writes no consent row — and it needs the provider sync to have run.
    "recipient-restriction": RecipientRestrictionFlow,
    "smoke": SmokeFlow,
    # After `smoke`, which leaves the scoped wildcard consent behind that this
    # flow has to out-rank with an explicit opt-out (`D-15`) — running it first
    # would assert against a subject state the suite has not produced yet.
    "consent-withdrawal": ConsentWithdrawalFlow,
    # The organisation's own token driving the same exchange (ADR-0014). After
    # the person-driven flows, whose ledger rows it never touches. It pulls
    # `organisation_asset_id` — its own setting since 2026-09-17, because it used
    # to borrow `fail_closed_asset_id` and inherited that flow's change of target
    # for reasons of its own.
    "organisation-token": OrganisationTokenFlow,
    # A collector registers its members' consent at the grid operator, and the
    # consumer organisation pulls with its own token (plan
    # `a-collector-registers-consent-at-the-holder`). After `organisation-token`,
    # whose machinery it reuses, and before `fail-closed`: it withdraws its own
    # registrations and revokes its own requests, on a different asset.
    "collector-holder": CollectorHolderFlow,
    # After `collector-holder`, on the same registrations: the grid operator
    # reads back the keys it serves (ADR-0022). Both reset what they write.
    "holder-keys": HolderKeysFlow,
    # The consumer's organisation on the agreement path (`X-17`/`X-18`, `X-19`,
    # `P-30`/`P-31`). Each revokes its own requests on the way in and out, and
    # each FAILS, naming the missing settings, where the deployment names no
    # target — the REC's governance and the real plane's seed declare all
    # three, and `.env.local` names them. `organization-reissue` last of the
    # three: it retires the consumer's credential the other two negotiate on.
    "organization-rows": OrganizationRowsFlow,
    "layer-verdicts": LayerVerdictsFlow,
    "organization-reissue": OrganizationReissueFlow,
    # **Last, and deliberately.** It stops a container and restarts it, so it is
    # the one flow whose failure mode is *the next flow fails for reasons of its
    # own*. Running it last bounds that to zero, and `runner.run_flow` calls
    # `cleanup()` in a `finally` so an exception mid-outage still restores the
    # PDP. It also has to run after `consent-request` and `smoke`: its target is
    # the consent-gated asset now, and this one revokes the requests they leave
    # behind (`REV-03`).
    "fail-closed": FailClosedFlow,
}

# The delegation chains. They assert against `ds-e2e scenario apply` fixtures
# and clean up their own consent rows, so the set is re-runnable in place.
CHAIN_FLOWS: tuple[str, ...] = (
    "chain-community",
    "chain-partner",
    "chain-unbundling",
)

# Flows that need no **EDC** and no completed data exchange — the set worth
# running on every change.
#
# Not "runs on a partial stack" (`E2E-09`): the comment said that before
# `CHAIN_FLOWS` was folded in, and the three chain flows need the delegation
# scenario applied (`task e2e:scenario:apply`, which `e2e:fast` now declares as
# a dep). They still need no EDC, so the *stated* property held while the
# implied one — "nothing to set up first" — quietly stopped being true, and the
# chains failed on missing fixtures for whoever ran `e2e:fast` first on a fresh
# stack.
FAST_FLOWS: tuple[str, ...] = (
    "api-contract",
    "authz-perimeter",
    "user-authority",
    "dcp-trust",
    "consent-purpose",
    "consent-request",
    "wildcard-admission",
    "org-onboarding",
    # Needs no EDC and no completed exchange — it asserts a control-plane seam.
    # It does write a consent row and provenance events, and withdraws the row in
    # `cleanup()`.
    "onboarding-seam",
    *CHAIN_FLOWS,
)

# The security subset: what the API refuses, rather than what it does.
SECURITY_FLOWS: tuple[str, ...] = (
    "api-contract",
    "authz-perimeter",
    "user-authority",
    "dcp-trust",
)

__all__ = [
    "FLOW_REGISTRY",
    "FAST_FLOWS",
    "SECURITY_FLOWS",
    "CHAIN_FLOWS",
    "BaseFlow",
]
