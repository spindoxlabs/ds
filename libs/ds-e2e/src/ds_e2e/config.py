from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def describe_data_plane(url: str) -> str:
    """`"dataset-api mock (docker-compose.rec.yml) at http://…:30022"`.

    Derived from the **port**, never configured, so a run cannot claim a backend
    it did not use — the property `E2E-13` earned in its first hour, when it
    revealed `.env.local` overriding the harness to a port nothing served.
    """
    port = url.rsplit(":", 1)[-1].split("/")[0]
    known = {
        "30022": "dataset-api mock (docker-compose.rec.yml)",
        "30002": "real celine dataset-api (docker-compose.dataset-api.yml)",
    }
    return f"{known.get(port, 'unrecognised data plane')} at {url}"


class E2ESettings(BaseSettings):
    # **No `env_file`** (`E2E-07`). It declared `(".env", ".env.local")`, which
    # pydantic resolves relative to the process's working directory — and the
    # harness runs from `libs/ds-e2e/`, which holds neither file. So the
    # declaration loaded nothing, ever, while reading as the thing that
    # configured the harness.
    #
    # The root files are already in the environment when it matters: the root
    # `Taskfile.yml` declares `dotenv: [".env", ".env.local"]`, so every `e2e:*`
    # task exports them before this runs. Pointing `env_file` at the repo root
    # would have made the same values arrive twice by two mechanisms with
    # different precedence — the harder thing to reason about, for no gain.
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service URLs
    connector_url: str = Field(
        "http://172.17.0.1:30001", validation_alias="CONNECTOR_URL"
    )
    consumer_connector_url: str = Field(
        "http://172.17.0.1:31001", validation_alias="CATALOG_CONNECTOR_URL"
    )
    # **30022, not 30002** (`E2E-13`). The default has to name what
    # `task docker:restart` actually starts, and that is the mock: `9a8e3e5`
    # gave it its own port permanently, because 30002 belongs to the real celine
    # `dataset-api` in `docker-compose.dataset-api.yml` — a stack `build` and
    # `docker:restart` **both skip by name**, since it builds sibling checkouts
    # whose paths are optional.
    #
    # So the sequence the root guide calls *"this must pass before e2e means
    # anything"* dialled a port nothing was listening on, and the run did not
    # fail a flow: it raised `ConnectError` out of `run_all` and produced zero
    # results.
    #
    # Running against the real data plane stays one variable away — that is
    # `T-1`, and `data_plane_label` below is the other half of it.
    dataset_api_url: str = Field(
        "http://172.17.0.1:30022", validation_alias="CONNECTOR_DATASET_API_URL"
    )
    #: Comma-separated data-plane URLs the query flows exercise (`T-1`). Both by
    #: default: the mock on :30022 and the real celine `dataset-api` on :30002.
    #: Set to one URL to run against one, and the output still names which.
    #: Whether a data plane is *expected* to expose `POST
    #: /catalogue/{id}/conformance` (`M-15`).
    #:
    #: False by default, matching the dataset-api's own `CONFORMANCE_ENABLED`:
    #: the check is off unless a deployment turns it on, and the mock does not
    #: implement it at all. `smoke` detects the endpoint from the plane's OpenAPI
    #: document and exercises it wherever it is present, so the default still
    #: verifies conformance on a plane that has it.
    #:
    #: **Set this true once a deployment has turned the feature on.** Otherwise
    #: switching it off by accident reads as a green suite — the endpoint simply
    #: stops being probed — and *a green check is not a check that ran*.
    require_conformance: bool = Field(False, validation_alias="E2E_REQUIRE_CONFORMANCE")
    e2e_data_planes: str = Field(
        "http://172.17.0.1:30022,http://172.17.0.1:30002",
        validation_alias="E2E_DATA_PLANES",
    )
    provenance_url: str = Field(
        "http://172.17.0.1:30000", validation_alias="CONNECTOR_PROVENANCE_URL_PROVIDER"
    )
    # The second provider (`D-54`, `DID-15`): a DSO that shares its own grid data
    # and has no members. Its presence is what makes "which provider" a question.
    grid_operator_connector_url: str = Field(
        "http://172.17.0.1:32001", validation_alias="CONNECTOR_URL_GRID_OPERATOR"
    )
    grid_operator_provenance_url: str = Field(
        "http://172.17.0.1:32000",
        validation_alias="CONNECTOR_PROVENANCE_URL_GRID_OPERATOR",
    )
    grid_operator_did: str = Field(
        "did:web:grid-operator.dataspaces.localhost",
        validation_alias="CONNECTOR_PARTICIPANT_DID_GRID_OPERATOR",
    )
    # Its own registry, reached **directly**. `/users/{did}/credentials` is an
    # internal-scope route and is deliberately not on the public participant
    # host — the host publishes DID documents, not credential stores.
    grid_operator_identity_registry_url: str = Field(
        "http://172.17.0.1:30008",
        validation_alias="IDENTITY_REGISTRY_URL_GRID_OPERATOR",
    )
    grid_operator_asset_id: str = Field(
        "datasets.gold.grid_capacity", validation_alias="E2E_GRID_OPERATOR_ASSET_ID"
    )
    grid_operator_counter_party_address: str = Field(
        "http://172.17.0.1:39194/protocol/2025-1",
        validation_alias="E2E_GRID_OPERATOR_COUNTER_PARTY_ADDRESS",
    )

    #: The recipient-restricted pair (`flows/recipient_restriction.py`).
    #:
    #: Both are the REC's, both `access_requirements: partner`, both `green` with
    #: a contract-based offer so no consent gate is involved. They differ in
    #: exactly one thing: whether the dev consumer is the recipient the dataset's
    #: offer names. One alone proves nothing — a restriction that hides
    #: everything and one that hides nothing both pass a single-dataset check.
    recipient_asset_id: str = Field(
        "datasets.gold.flex_forecast", validation_alias="E2E_RECIPIENT_ASSET_ID"
    )
    non_recipient_asset_id: str = Field(
        "datasets.gold.grid_forecast", validation_alias="E2E_NON_RECIPIENT_ASSET_ID"
    )

    consumer_provenance_url: str = Field(
        "http://172.17.0.1:31000", validation_alias="CONNECTOR_PROVENANCE_URL_CONSUMER"
    )
    identity_registry_url: str = Field(
        "http://172.17.0.1:30005", validation_alias="CONNECTOR_IDENTITY_REGISTRY_URL"
    )
    federated_catalog_url: str = Field(
        "http://172.17.0.1:30003", validation_alias="FEDERATED_CATALOG_URL"
    )

    # Counter-party DSP address — where the consumer EDC reaches the provider
    # EDC's protocol endpoint. Uses 172.17.0.1 so it works both when EDCs run
    # locally (task dev) and from Docker containers (host gateway).
    counter_party_address: str = Field(
        "http://172.17.0.1:19194/protocol/2025-1",
        validation_alias="E2E_COUNTER_PARTY_ADDRESS",
    )

    # Auth
    # `172.17.0.1`, not `localhost` (`E2E-07`). This was the **only** default in
    # this file on `localhost`, against the host-binding rule the root guide
    # states: `172.17.0.1` is the Docker host gateway and resolves identically
    # from the host and from a container, which is what lets a service be
    # stopped in Docker and restarted on the host with nothing else changing.
    # `localhost` resolves to two different things depending on where the
    # harness runs, so this default worked from a laptop and not from a
    # container — and the failure reads as "Keycloak is down".
    keycloak_token_url: str = Field(
        "http://172.17.0.1:9080/realms/dataspaces/protocol/openid-connect/token",
        validation_alias="KEYCLOAK_TOKEN_URL",
    )
    # The harness has its own Keycloak client. It drives endpoints belonging to
    # several different callers (provider console, onboarding service,
    # dataset-api), and borrowing svc-ds-portal for that meant the portal had to
    # carry connector.admin — which is a superset, so it silently held every
    # connector permission including the machine-identity ones. A dedicated
    # client keeps those grants visible as a test identity. Dev/CI realms only.
    service_client_id: str = Field("svc-ds-e2e", validation_alias="SVC_DS_E2E_ID")
    service_client_secret: str = Field(
        "svc-ds-e2e", validation_alias="SVC_DS_E2E_SECRET"
    )
    # The publisher — the driver's identity for `POST /provider/sync`
    # (`services/keycloak/clients.yaml`). The harness held
    # `connector.provider.write` itself until 2026-09-18, which is what made "who
    # may publish" untestable: a client holding every grant can never be refused,
    # so the perimeter had nothing to prove itself against. This one holds
    # exactly two grants and no `management-api:*`.
    publisher_client_id: str = Field(
        "svc-ds-publisher", validation_alias="SVC_DS_PUBLISHER_ID"
    )
    publisher_client_secret: str = Field(
        "svc-ds-publisher", validation_alias="SVC_DS_PUBLISHER_SECRET"
    )
    #: A governance file declaring **no** dataset, mounted beside the REC
    #: connector's own (`services/connector/e2e-governance-probe/`).
    #: `provider-withdrawal` syncs against it to prove the sync removes what
    #: governance no longer declares — the connector's real governance is
    #: read-only, so this is how the flow changes what is declared without
    #: restarting anything. The path is the connector's, not this harness's.
    withdrawal_probe_path: str = Field(
        "/governance-probe/governance.yaml",
        validation_alias="E2E_WITHDRAWAL_PROBE_GOVERNANCE",
    )
    # An identity-registry.admin-capable client, for the org-onboarding flow —
    # the portal client above only holds read/resolve scopes.
    ir_admin_client_id: str = Field(
        "svc-ds-identity-registry", validation_alias="SVC_DS_IDENTITY_REGISTRY_ID"
    )
    ir_admin_client_secret: str = Field(
        "svc-ds-identity-registry",
        validation_alias="SVC_DS_IDENTITY_REGISTRY_SECRET",
    )
    # A deliberately *under-privileged* client, for the 403 half of the contract
    # sweep. svc-ds-federated-catalog holds only catalog.read and
    # identity-registry.read (services/keycloak/clients.yaml), so it authenticates
    # everywhere and is authorised almost nowhere — exactly what a wrong-scope
    # probe needs. Using a real client rather than a forged token means the
    # assertion exercises the same JWKS verification path production uses.
    low_priv_client_id: str = Field(
        "svc-ds-federated-catalog", validation_alias="SVC_DS_FEDERATED_CATALOG_ID"
    )
    low_priv_client_secret: str = Field(
        "svc-ds-federated-catalog", validation_alias="SVC_DS_FEDERATED_CATALOG_SECRET"
    )
    # The onboarding service's own client, and the `onboarding-seam` flow uses it
    # rather than `svc-ds-e2e` **on purpose**. The service is out of this
    # repository, so what ds can assert about the seam is that the scopes
    # `services/keycloak/clients.yaml` grants this client are sufficient for the
    # calls that seam makes (the consent write excepted: that is its
    # organisation client's) — which is only an assertion if the flow authenticates
    # as the client and not as a harness identity that holds more. Both halves of
    # `plans/onboarding-seam.md` were 403s and 404s reachable no other way.
    onboarding_client_id: str = Field(
        "svc-ds-onboarding", validation_alias="SVC_DS_ONBOARDING_ID"
    )
    onboarding_client_secret: str = Field(
        "svc-ds-onboarding", validation_alias="SVC_DS_ONBOARDING_SECRET"
    )

    # The organisation clients (ADR-0014): one per organisation, `sub` = its
    # participant context. The consumer's drives the `organisation-token` flow;
    # the provider's is the *other participant's* token that flow must see
    # refused. Dev secrets are the client ids, as `org-sync` creates them.
    consumer_org_client_id: str = Field(
        "svc-ds-connector-consumer-org", validation_alias="E2E_CONSUMER_ORG_CLIENT_ID"
    )
    consumer_org_client_secret: str = Field(
        "svc-ds-connector-consumer-org",
        validation_alias="SVC_DS_CONNECTOR_CONSUMER_ORG_SECRET",
    )
    provider_org_client_id: str = Field(
        "svc-ds-connector-example-org", validation_alias="E2E_PROVIDER_ORG_CLIENT_ID"
    )
    provider_org_client_secret: str = Field(
        "svc-ds-connector-example-org",
        validation_alias="SVC_DS_CONNECTOR_EXAMPLE_ORG_SECRET",
    )
    #: The community's collector client (ADR-0026): its onboarding identity,
    #: provisioned by `org-sync` because `organizations.yaml` declares
    #: `collects_consent`. No default scope; each act is asked for alone.
    provider_collector_client_id: str = Field(
        "svc-ds-collector-example-org",
        validation_alias="E2E_PROVIDER_COLLECTOR_CLIENT_ID",
    )
    provider_collector_client_secret: str = Field(
        "svc-ds-collector-example-org",
        validation_alias="SVC_DS_COLLECTOR_EXAMPLE_ORG_SECRET",
    )
    #: The grid operator's own organisation client — the holder reading the keys
    #: its connector serves (`holder-keys`, ADR-0022).
    grid_operator_org_client_id: str = Field(
        "svc-ds-connector-grid-operator",
        validation_alias="E2E_GRID_OPERATOR_ORG_CLIENT_ID",
    )
    grid_operator_org_client_secret: str = Field(
        "svc-ds-connector-grid-operator",
        validation_alias="SVC_DS_CONNECTOR_GRID_OPERATOR_SECRET",
    )
    #: The mock data plane, named on its own. `organisation-token` queries a
    #: dataset only the mock serves, so it must reach the mock even when
    #: `E2E_DATA_PLANES` names the real plane alone (as `.env.local` does).
    #: `task docker:start` always runs the mock, on `DATASET_API_MOCK_PORT`.
    mock_data_plane_url: str = Field(
        "http://172.17.0.1:30022", validation_alias="E2E_MOCK_DATA_PLANE_URL"
    )
    #: The grid operator's own stand-in plane (`docker-compose.grid-operator.yml`),
    #: which asks the grid operator's connector for decisions — the only plane
    #: that can serve the members' readings it holds (`collector-holder`).
    grid_operator_mock_data_plane_url: str = Field(
        "http://172.17.0.1:32022",
        validation_alias="E2E_GRID_OPERATOR_MOCK_DATA_PLANE_URL",
    )
    #: The holder dataset and its two offers, as
    #: `services/connector/governance-grid-operator/` declares them.
    grid_meter_asset_id: str = Field(
        "datasets.silver.grid_meter_readings",
        validation_alias="E2E_GRID_METER_ASSET_ID",
    )
    grid_release_offer_id: str = "grid-meter-release"
    grid_use_offer_id: str = "grid-meter-flexibility"
    #: A member of the partner organisation and not of the community
    #: (`ds-e2e scenario apply`).
    partner_member_id: str = "did:web:rec.dataspaces.localhost:users:partner-member"
    #: The second community member (`identity-users-bootstrap`).
    dual_subject_id: str = "did:web:rec.dataspaces.localhost:users:dual-user"
    #: Host addresses where an EDC management API must **not** answer. EDC never
    #: checks a management token's audience, so an unpublished port is the
    #: control (ADR-0014). Empty fails the check, naming this setting: nothing
    #: would be probed. `dev:*`, whose EDCs are host JVMs and listen on the host
    #: by construction, is detected by `organisation-token`, not configured here.
    e2e_edc_management_host_urls: str = Field(
        "http://172.17.0.1:19193,http://172.17.0.1:29193,http://172.17.0.1:39193",
        validation_alias="E2E_EDC_MANAGEMENT_HOST_URLS",
    )

    # Identity.
    #
    # **These name roles in an exchange, not organisations** (`DID-15`). The
    # fixtures behind them are `rec` and `third-party`; the fields stay
    # role-shaped because every flow is written as "the provider side" and "the
    # consumer side". Where a flow needs to say *which* provider — there are two
    # — it names one explicitly, as `two_providers` does with
    # `grid_operator_did`.
    provider_did: str = Field(
        "did:web:rec.dataspaces.localhost",
        validation_alias="CONNECTOR_PARTICIPANT_DID",
    )
    consumer_did: str = Field(
        "did:web:third-party.dataspaces.localhost",
        validation_alias="CONNECTOR_CONSUMER_PARTICIPANT_DID",
    )
    # The issuer every participant enrols with. Named as a DID rather than a URL
    # because that is the only thing a joining organisation is given: it resolves
    # the document and reads the `IssuerService` entry out of it (`DID-14`).
    trust_anchor_did: str = Field(
        "did:web:trust-anchor.dataspaces.localhost",
        validation_alias="CONNECTOR_TRUST_ANCHOR_DID",
    )
    # The provider's STS client secret. **Its own** — the trust anchor mints no
    # STS secret for a participant (`D-51`), so this is a value the provider's
    # deployment chose and matches `IR_REC_STS_SECRET`.
    #
    # It now carries the dev default rather than empty. Empty made the positive
    # token-issuance assertion *skip*, and a security flow whose only positive
    # leg is skipped by default proves the refusals and nothing else: the whole
    # STS could be a function returning 401 and the flow would still be
    # green.
    provider_sts_client_secret: str = Field(
        "insecure-dev-secret", validation_alias="E2E_PROVIDER_STS_SECRET"
    )
    # StatusList2021 list id. The identity-registry provisions "1" on first use
    # (services/identity-registry/.../org_onboarding.py).
    status_list_id: str = Field("1", validation_alias="E2E_STATUS_LIST_ID")

    # The OIDC client humans log in through — oauth2-proxy's. The user-authority
    # flow needs a *user* token: every other flow uses client_credentials, so
    # until it existed nothing proved that a human's groups authorise anything.
    # `directAccessGrantsEnabled` is set on this client in the **dev** realm only,
    # which is how a test obtains a real user token without driving a browser.
    user_client_id: str = Field(
        "oauth2_proxy", validation_alias="OAUTH2_PROXY_CLIENT_ID"
    )
    user_client_secret: str = Field(
        "oauth2_proxy", validation_alias="OAUTH2_PROXY_CLIENT_SECRET"
    )
    # Dev fixtures: password equals username (services/keycloak/realm-*-dev.json).
    admin_email: str = "admin@example.test"
    admin_password: str = "admin"
    provider_email: str = "provider@example.test"
    provider_password: str = "provider"
    # A second participant's operator, holding `ds-participant-admin` **only inside
    # the `grid-operator` organisation**. It demonstrates a cross-owner refusal
    # against an asset `example-org` owns.
    grid_operator_email: str = "gridops@example.test"
    grid_operator_password: str = "gridops"
    # A seat whose only group is `legacy-provider-admin`, inside `example-org` — a
    # deliberately foreign-looking name that is **not** a ds bundle and therefore
    # grants nothing on its own. Its authority exists only if the Layer B alias map
    # translated it, which is what makes this an assertion about the wiring rather
    # than about the bundle table.
    legacy_operator_email: str = "legacy@example.test"
    legacy_operator_password: str = "legacy"
    # The owner that owns `asset_id` in the dev governance file, and one that does
    # not. The perimeter compares canonical `Owner.id`s, so both must be real
    # owners in the registry.
    owning_org: str = "example-org"
    # `owning_org`'s **alias**, which is not its id. The distinction is the whole
    # of Phase 1: `GET /admin/owners/{owner_id}` matches on `Owner.id` and 404s on
    # an alias, which a caller holding only the alias reads as *no such
    # organisation* — a startup-refusing error for a correctly configured
    # deployment. `GET /owners/resolve` is the route that answers both.
    owning_org_alias: str = "example"
    other_org: str = "grid-operator"
    consumer_password: str = "consumer"
    data_subject_password: str = "subject"

    # Test subjects
    consumer_subject_id: str = (
        "did:web:third-party.dataspaces.localhost:users:consumer-user"
    )
    consumer_email: str = "consumer@example.test"
    data_subject_id: str = "did:web:rec.dataspaces.localhost:users:data-subject"
    data_subject_email: str = "subject@example.test"
    # `E2E_ASSET_ID`, the name `Taskfile.yml:1064` already sets when it waits for
    # the federated catalogue to list the asset (`E2E-08`). `E2ESettings`
    # declares no `env_prefix`, so an un-aliased field is read from the **bare**
    # name — `ASSET_ID` — and the variable the Taskfile exports reached nothing.
    # The readiness gate and the flows could therefore wait for one asset and
    # assert on another, and agree only because both were left at the default.
    asset_id: str = Field("datasets.silver.meters_15m", validation_alias="E2E_ASSET_ID")

    # Organisation onboarding (Block D). The agreement must be seeded via
    # `ir-cli agreement import` at bootstrap; the flow asserts it exists.
    org_e2e_alias: str = "org-e2e"
    org_e2e_legal_name: str = "E2E Test Organisation"
    org_e2e_did: str = "did:web:org-e2e.dataspaces.localhost"
    org_agreement_id: str = "dataspace-participation"
    org_agreement_version: str = "1.0"

    # Consent vocabulary — must match services/connector/governance-rec/
    # sharing-offers.yaml and the ODRL profile taxonomy.
    sharing_offer_id: str = "household-energy-flexibility"
    consented_purpose: str = "FlexibilityResearch"
    # A purpose the dataset is offered for but this subject never agreed to —
    # the negative case that proves the purpose chain is enforced.
    unconsented_purpose: str = "IncentiveCalculation"

    # No EDC management URLs and no key. The harness does not talk to an EDC's
    # management API: its port is not published (plan
    # `the-management-api-is-v3-behind-one-key`, decision 1), `ds-e2e clean`
    # resets the EDC databases instead, and a flow that needs a provider's view
    # of a transfer asks the provider connector.

    #: How long to wait for a withdrawn consent to terminate a running transfer
    #: before the `consent-withdrawal` flow calls it a failure.
    #:
    #: **A harness deadline, not a platform window**, and the distinction is the
    #: whole of what was learned writing that flow. EDC's policy monitor has a
    #: `edc.policy.monitor.period` that defaults to `PT1H`, and the obvious
    #: reading — *that is how long a withdrawal takes to bite* — is **wrong**:
    #: measured on 2026-08-09 with the period at both `PT1M` and `PT1H`, four
    #: minutes after boot so no start-up pass was in play, termination landed
    #: **3s** after withdrawal both times. Whatever schedules that evaluation, it
    #: is not that setting.
    #:
    #: So this is generous on purpose: it bounds a wait, and a value near the
    #: measured latency would turn ordinary jitter into a red flow. If a run ever
    #: does exhaust it, the finding is real and belongs in the ledger — do not
    #: raise the number to make it pass.
    consent_withdrawal_timeout_seconds: float = Field(
        120.0, validation_alias="E2E_CONSENT_WITHDRAWAL_TIMEOUT_SECONDS"
    )

    #: The container serving the PDP the fail-closed flow stops (`E2E-06`).
    #:
    #: The **REC's**, and it must stay the connector `connector_url` addresses:
    #: the flow proves the container it stopped is the one that went silent by
    #: watching that URL, so a mismatch fails the flow rather than producing a
    #: refusal from a service nobody stopped.
    #:
    #: It was the grid operator's, chosen because that exchange has no consent
    #: gate and so costs one call to baseline. That convenience deleted the
    #: subject of the test: the grid operator's open offer carries only
    #: `odrl:purpose`, which the EDC evaluates in-process, so its negotiation
    #: never asks a PDP and stopping one cannot refuse it. See
    #: `flows/fail_closed.py`.
    #:
    #: A setting rather than a literal because the compose project name is
    #: configurable, and a flow that stops the wrong container — or silently
    #: stops nothing — is worse than one that fails.
    pdp_container: str = Field(
        "dataspaces-ds-connector-rec-1",
        validation_alias="E2E_PDP_CONTAINER",
    )

    #: The dataset the organisation-token flow pulls (`ADR-0014`).
    #:
    #: **Its own setting since 2026-09-17**, and that is the point. It used to
    #: borrow `fail_closed_asset_id` because the two wanted the same thing — a
    #: dataset with no consent gate, so the flow needs no subject — and when
    #: fail-closed's requirement changed (its target has to be consent-gated now,
    #: since consent is the only PDP-backed constraint left) the borrowed setting
    #: took this flow with it: the offer for the new target does not permit
    #: `GridMonitoring`, and organisation-token failed on a change that had
    #: nothing to do with it. Two flows, two reasons, two settings.
    organisation_asset_id: str = Field(
        "datasets.gold.om_weather_features",
        validation_alias="E2E_ORGANISATION_ASSET_ID",
    )

    #: The dataset the fail-closed flow negotiates for (`E2E-06`).
    #:
    #: **Consent-gated, and it has to be now.** It was
    #: `datasets.gold.om_weather_features`, chosen because it was membership-gated
    #: and needed no prior grant — and `{ns}Membership` was the operand
    #: `AccessScopeFunction` answered by calling `GET /internal/participants/check`.
    #: That call is gone (`the-owner-scope-is-a-string-nobody-grants`): membership
    #: is read off a verified credential inside the EDC JVM, so stopping the
    #: connector cannot change its answer and a refusal there would prove nothing.
    #:
    #: The consent operands are the only ones left that reach ds-connector, so the
    #: target is the consent-gated dataset and the flow establishes the grant
    #: itself before its baseline.
    fail_closed_asset_id: str = Field(
        "datasets.silver.meters_15m",
        validation_alias="E2E_FAIL_CLOSED_ASSET_ID",
    )

    #: `ds.access.scope.cache.ttl.seconds` — how long the EDC's constraint
    #: functions reuse a decision ds-connector gave them (`E2E-06`).
    #:
    #: **The window in which the platform cannot fail closed**, because there is
    #: nothing to ask. Measured on the running stack: a negotiation at ~10s of
    #: PDP downtime reached VERIFIED off a cached `true`; the same one at ~75s
    #: TERMINATED on an unfulfilled PDP-backed constraint. So the flow waits it
    #: out, and reads the same variable the EDC containers are given, or the
    #: harness would wait a number the platform is not using.
    #:
    #: The setting still bounds `ConsentPendingGuard`'s cache, which is the one
    #: this flow now waits on; `AccessScopeFunction`'s cache, which it was named
    #: for, no longer exists.
    pdp_cache_ttl_s: int = Field(
        60, validation_alias="DS_ACCESS_SCOPE_CACHE_TTL_SECONDS"
    )

    # ── The consumer's organisation on the agreement path ───────────────────
    #
    # `organization-rows` (X-17, X-18), `layer-verdicts` (X-19) and
    # `organization-reissue` (P-30, P-31). The consumer is the one the settings
    # above already name (`consumer_connector_url`, `consumer_did`, its
    # organisation client); each target below is a **provider DID and an asset
    # id**, and the provider's DSP address is read from that DID's document, so a
    # target cannot name one participant and dial another.
    #
    # **Empty by default here, set in `.env.local`, and an empty target FAILS
    # the flow, naming the setting.** Skip is not an outcome: the local stack
    # seeds every target — the REC's governance declares the three datasets
    # (`datasets.gold.org_settlements`, `dso_settlements`,
    # `withheld_settlements`) and `services/dataset-api-mock/fixtures/seed.sh`
    # loads their rows into the real dataset-api — so a run that names none is
    # a deployment that did not say what these flows assert on. The defaults
    # stay empty in code because the values are a deployment's (its provider,
    # its asset ids, its trust anchor's container), not the harness's.

    #: The `organizationId` the consumer presents in its OrganizationCredential —
    #: the only value an organization-bound dataset may serve it rows of.
    consumer_organization_id: str = Field(
        "", validation_alias="E2E_CONSUMER_ORGANIZATION_ID"
    )
    #: The consumer's owner alias at the trust anchor — what `ir-cli org
    #: reissue --alias` takes.
    consumer_organization_alias: str = Field(
        "", validation_alias="E2E_CONSUMER_ORGANIZATION_ALIAS"
    )
    #: The consumer's STS secret: `organization-reissue` asks the consumer's STS
    #: for the grant a verifier presents, as a counterparty's EDC does. The
    #: verifier is `provider_did`, with `provider_sts_client_secret`.
    consumer_sts_client_secret: str = Field(
        "insecure-dev-secret", validation_alias="E2E_CONSUMER_STS_SECRET"
    )
    #: An organization-bound dataset whose layer the consumer's organization can
    #: satisfy: `organization_match` on `org_rows_column`, no `org_type` the
    #: consumer lacks. Its person layer must not gate on consent (`allow_all`),
    #: which `layer-verdicts` also asserts on it.
    org_rows_provider_did: str = Field("", validation_alias="E2E_ORG_ROWS_PROVIDER_DID")
    org_rows_asset_id: str = Field("", validation_alias="E2E_ORG_ROWS_ASSET_ID")
    org_rows_column: str = Field("", validation_alias="E2E_ORG_ROWS_COLUMN")
    #: How many rows of the consumer's organization the dataset holds, when the
    #: deployment knows (a fixture it loaded). Unset: at least one.
    org_rows_expected: int | None = Field(
        None, validation_alias="E2E_ORG_ROWS_EXPECTED"
    )
    #: An organization-bound dataset declaring an `org_type` the consumer's
    #: credential does not carry: through an agreement it serves no rows.
    org_mismatch_provider_did: str = Field(
        "", validation_alias="E2E_ORG_MISMATCH_PROVIDER_DID"
    )
    org_mismatch_asset_id: str = Field("", validation_alias="E2E_ORG_MISMATCH_ASSET_ID")
    #: A dataset whose organization layer is `deny_all`.
    deny_all_provider_did: str = Field("", validation_alias="E2E_DENY_ALL_PROVIDER_DID")
    deny_all_asset_id: str = Field("", validation_alias="E2E_DENY_ALL_ASSET_ID")
    #: How to run the trust anchor's `ir-cli`, as an argv prefix split on
    #: whitespace — `docker exec -i <anchor container> ir-cli`, or `ir-cli` where
    #: the harness runs beside it. Needed because the reissue is an operator's
    #: command and has no HTTP route; empty fails `organization-reissue`.
    ir_cli_command: str = Field("", validation_alias="E2E_IR_CLI_COMMAND")

    # Timeouts
    poll_timeout: int = 120
    poll_interval: float = 2.0
    request_timeout: int = 30

    # DB (for cleanup — plain psycopg, not asyncpg)
    database_url: str = Field(
        "postgresql://postgres:postgres@172.17.0.1:35432",
        validation_alias="SMOKE_DATABASE_URL",
    )

    #: Which data plane this run exercised, in words (`T-1`).
    #:
    #: The data plane has two implementations and a run exercises exactly one,
    #: while *nothing in the output said which*. A green suite against the mock
    #: and a green suite against the real celine `dataset-api` are different
    #: evidence, and they were indistinguishable after the fact — which is the
    #: root guide's own warning, *a green run is only evidence about the thing
    #: that actually ran*, at the layer that costs the most to re-run.
    #:
    #: Derived from the port rather than configured, so it cannot be set to
    #: something the run did not do.
    @property
    def data_plane_label(self) -> str:
        return describe_data_plane(self.dataset_api_url)

    #: Every data plane a run should exercise — `T-1`'s remaining half.
    #:
    #: **The platform has two implementations of the query surface and a run used
    #: to exercise exactly one.** `services/dataset-api-mock` is a stand-in; the
    #: real one is the celine `dataset-api`. The root guide states the
    #: consequence: *"Both must be run, and each run must name its backend. Until
    #: that is wired, a change to either data plane needs its own check."*
    #:
    #: **One exchange covers both, measured 2026-08-09 rather than assumed.** A
    #: single EDR presented to `:30002` and `:30022` was accepted by both — 200
    #: from each, five rows and two — because both verify the same bearer and both
    #: ask the same connector's `/internal/dataplane/authorize`. So this needs no
    #: second negotiation, no second transfer and no doubled suite: the flows that
    #: query iterate this list with the credential they already hold.
    #:
    #: Absent, it falls back to the single configured plane, so a deployment
    #: running only one is unaffected and says which.
    @property
    def edc_management_host_urls(self) -> tuple[str, ...]:
        raw = (self.e2e_edc_management_host_urls or "").strip()
        return tuple(u.strip() for u in raw.split(",") if u.strip())

    @property
    def data_planes(self) -> tuple[tuple[str, str], ...]:
        raw = (self.e2e_data_planes or "").strip()
        urls = [u.strip() for u in raw.split(",") if u.strip()] or [
            self.dataset_api_url
        ]
        # Order-preserving de-duplication: a deployment where the real plane holds
        # :30002 and the mock is absent would otherwise probe one URL twice and
        # report it as two backends.
        seen: dict[str, None] = dict.fromkeys(urls)
        return tuple((describe_data_plane(u), u) for u in seen)


@lru_cache(maxsize=1)
def get_settings() -> E2ESettings:
    return E2ESettings()
