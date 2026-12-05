# Provenance and logging

Which events are recorded, in what model, stored where, readable by whom, and kept how long.

Covers `DSSC-PTO-01`–`89`. This is the building block where the blueprint asks the most
questions and this platform has the largest gap — observability, one of its three named
capabilities, does not exist.

## 1. The three capabilities

`DSSC-PTO-01`, `-02`, `-03` state three required capabilities. Their status here differs
sharply and that difference is the headline of this page.

| Capability | Meaning | Status |
|---|---|---|
| **Provenance** — backward-looking: where did the data come from | PROV-O graph of entities, activities and agents | **Implemented.** The defects that stopped it rendering are closed (`L-5`, `L-7`, `L-8`, `L-12`) |
| **Traceability** — the whole path: how was the data handled and by whom | The same graph, plus the domain-event record | **Implemented.** `L-2` is closed, `DataDisclosed` has an in-repo emitter, and since 2026-08-09 every event type this rulebook names has one — see `L-1` |
| **Observability** — monitoring and troubleshooting | — | **Absent.** No metrics pipeline, no tracing, no OpenTelemetry. `/metrics` endpoints exist on all five services and are scraped by nothing. They are unauthenticated *by design* — reachability is a NetworkPolicy question, not an application one (§5 step 1) |

Note that **CEEDS drops Observability entirely** — its building block is named "Provenance
& traceability" and the concern appears nowhere in that blueprint. So this gap costs DSSC
rows and no CEEDS rows. DSSC nonetheless states the capability as required, and this
rulebook does not pretend otherwise. See §5.

## 2. Which events are recorded

`DSSC-PTO-05`–`-09` require the data space to decide, and record, which events must be
logged, for which data products, and to identify the legal and contractual requirements
that mandate specific logging.

**Decision: seventeen event types, recorded by every participant, for every data product,
without exception.** There is no per-dataset opt-out — a selective provenance record is not
evidence.

| Event | Emitted when | Plane |
|---|---|---|
| `CataloguePublished` | a provider syncs its governance file into EDC | control |
| `CatalogueWithdrawn` | a sync takes a dataset governance no longer declares off offer ([ADR-0017](../decisions/ADR-0017-the-sync-reconciles-and-says-so.md)) | control |
| `CatalogViewed` | a consumer fetches a catalogue | control |
| `AccessRequested` | a consumer asks for access | control |
| `NegotiationStarted` | a contract negotiation begins | control |
| `NegotiationFinalized` | it reaches an agreement | control |
| `NegotiationTerminated` | it ends without one | control |
| `ContractAgreementSigned` | an agreement is recorded | control |
| `TransferStarted` | a transfer process starts | control |
| `DataTransferCompleted` | it completes | control |
| `QueryExecuted` | the data plane serves rows | **data** |
| `AccessRevoked` | access is withdrawn | control |
| `ConsentGranted` | a subject grants | control |
| `ConsentRevoked` | a subject revokes, or the organisation that speaks for them withdraws (with its `reason`, `D-12a`) | control |
| `DataIngested` | an operator records a manual handover into the platform | data |
| `DataDisclosed` | data leaves the platform to a named recipient | data |
| `KeySuspension` | a holder suspends one of its data keys (`holder_change`), or a newer key assertion lifts the suspension ([ADR-0027](../decisions/ADR-0027-the-collector-asserts-whose-keys-it-registers.md)) | control |

**Control-plane events** (`PTO-08`): everything above except `QueryExecuted`,
`DataIngested` and `DataDisclosed`.
**Data-transformation events** (`PTO-09`): those three.

### What mandates the logging (`PTO-06`, `PTO-07`)

| Source | Requirement | Events that serve it |
|---|---|---|
| GDPR Art. 5(2), 7(1), 30 | accountability; demonstrating consent; records of processing | `ConsentGranted`, `ConsentRevoked`, `DataDisclosed`, `QueryExecuted`, `KeySuspension` |
| GDPR Art. 28 | processor instructions and records | `DataDisclosed`, `ContractAgreementSigned` |
| Contractual — billing and audit | who received what, under which agreement | `ContractAgreementSigned`, `DataTransferCompleted`, `QueryExecuted` |
| Data space governance | evidence that policies were enforced | the negotiation triple, `AccessRevoked` |

| # | Rule | Status |
|---|---|---|
| L-1 | Every participant records all **seventeen** types. Recording is not optional and not per-dataset (`PTO-40`, `-41`) | **Enforced** since 2026-08-09. All seventeen have a reachable emitter in the connector, asserted by `services/connector/tests/test_prov_bridge_emitters.py`, whose `NOT_EMITTED_BY_THIS_CONNECTOR` set is now empty. `DataDisclosed` gained `POST /admin/disclosure` — previously emitted **out of this repository** by the onboarding service, which no deployment without that service recorded, and which could not satisfy `L-2` either since the hash it requires is computable only from the connector's own consent DB. **`UsageObligationFulfilled` was deleted rather than implemented**, and the reasoning is under `L-1a` — which took the count to fifteen. **`CatalogueWithdrawn` took it back to sixteen on 2026-09-20**, and for the opposite reason: the reconcile [ADR-0017](../decisions/ADR-0017-the-sync-reconciles-and-says-so.md) shipped takes a dataset off offer, and until then it did so silently — the graph's last word on that dataset was its publication, which is a record that is wrong rather than merely short. Emitted by `_withdraw_stale` in `services/connector/src/connector/services/provider_service.py`, after EDC accepts the delete and only for a dataset governance no longer declares; a dataset republished under a new asset id is still on offer and is not withdrawn **`KeySuspension` took it to seventeen on 2026-10-05** ([ADR-0027](../decisions/ADR-0027-the-collector-asserts-whose-keys-it-registers.md)): one type for a holder suspending a data key and for a newer key assertion lifting it, emitted from `POST /consent/admin/holder/keys/suspend` and `POST /consent/admin/shares`, carrying the key's digest and never the key |
| L-1a | A consumer's *self-report* that it met an obligation is not provenance, and this platform records none | **Enforced**, as a deliberate absence — decided 2026-08-09. `UsageObligationFulfilled` had a schema and a materialiser and no emitter anywhere; it is deleted. A provider cannot verify such a report — the obligations this platform declares (`notify_on_access`, `anonymize_before_use`, retention) are ones no third party can attest — so the record's only content would be that somebody said so, which is what `PROV-01` was with a hash. **Checked before deleting:** DSP has 11 messages and none is a post-agreement report in this direction, and EDC's policy monitor evaluates the *provider's own* view of the policy and accepts nothing from a counterparty — so no standard shape was declined. If a deployment ever has an obligation with a real attestor, the way back is a presented credential over the fulfilment, not a self-asserted event |
| L-2 | A `DataDisclosed` event carries a `consent_snapshot_hash` — a recomputable SHA-256 over the authorising consent tuples — proving *which* consent state backed the handover | **Enforced.** `consent_snapshot_hash` and `dataset_id` are both **required** on `DataDisclosed`, and the hash is pattern-checked as a bare lowercase SHA-256 digest — `"unknown"` and `"pending"` satisfy "the field is present" and prove nothing. The two are one requirement: a digest with no dataset id is a number nobody can recompute, and the dataset was not on the event at all. `POST /admin/disclosure` computes the hash from `consent_service.dataset_consent_snapshot` — the same function `DataIngested` uses — so the ordinary path cannot omit it, and a caller could not honestly supply one anyway. **Since 2026-08-27 that route also takes an `offer_id`**, because its caller has one and cannot have a dataset key: `D-13` keeps those out of the public projection deliberately, so an export scoped to one sharing offer had no way to name the argument the route demanded. The offer is resolved through `consent_vocabulary.datasets_for_offer` — the same authority `POST /consent/admin/shares` expands an offer with — and **one `DataDisclosed` is emitted per resolved dataset**, each with that dataset's own hash. Nothing about this rule moves: the hash stays dataset-scoped and stays recomputable. **Since 2026-08-28 it is recomputable in fact as well as in wording** — `latest_granted_rows_for_dataset` collapsed on `(subject_id, consumer_id)` and ignored `offer_id`, so a subject whose latest decision was a *decline* of one offer vanished from the snapshot along with the grant they still held on another offer over the same dataset. The hash was then **narrower than the disclosure it authorised** and depended on the order two unrelated decisions were made in, which is the one direction this rule cannot tolerate. Keyed per offer now, matching the enforcement path (`D-14`, `D-15`). That fix changed which rows are hashed and left the tuple alone. **The tuple itself changed on 2026-08-28, gaining `controller`**, which was absent: `D-11` names the consent key `(subject, purpose, controller-role)` and says matching on the controller *alone* is insufficient — making the role necessary, not the controller irrelevant — while `D-14` makes the controller decisive in as many words, since the wildcard "never admits a new controller". A dimension the wildcard refuses to cross has to be visible in the evidence, and without it two offers over one dataset agreeing on purpose and controller role but naming different controllers hashed identically. Not reachable on the offers shipped here, whose purposes separate them; reachable as soon as two controllers share a role and a purpose over one dataset, which `D-11a` does nothing to forbid. **Hashes recorded before that date were computed over the old tuple and are not migrated** — a stored digest is evidence of what it was computed over, and rewriting it to match new code destroys the property the record exists for. The tuple is still not keyed on the offer: an offer carries a consent key rather than adding a dimension to one, and a negotiated ask (`D-16`) frequently names no offer at all. Whether the hash should become offer-scoped remains a rulebook question and neither change decided it. The expansion is server-side rather than in the caller because `datasets_for_offer` returns a **list**, and a caller reading its first element is correct until a second dataset declares the same offer and then silently wrong. `services/provenance/tests/test_events_consent.py`, `services/connector/tests/test_provenance_events.py`, `ds-e2e --flow onboarding-seam` **The pull path's counterpart, since 2026-10-05:** `QueryExecuted` carries the `decision_ref` the data-plane allow returned — a SHA-256 over the agreement and the keyed indexes of the keys served — and the agreement id, so a read is tied to the grants whose `ConsentGranted.keys_digest` cover the same keys (`D-12b`). It is an access record's link, not a consent snapshot |
| L-3 | Provenance records carry codes, pseudonymous DIDs and hashes only, never PII | **Enforced** — see [Personal data](personal-data.md) D-2. **One breach measured and closed, 2026-09-20:** `QueryExecuted.authorized_subject_ids` carried raw email addresses — 22 in a single run. Not invented by the data plane: ds hands a PEP the row filter's `principals`, which are registry-native by necessity (the handler matches on them, and in this realm a username *is* an email), and the real data plane echoed that list into its audit call. `POST /internal/audit/query` now keeps only `did:` values, logging the count and the dataset and never a value. **Dropped rather than refused** — rejecting would lose the consumer, the agreement and the row count, and `services/dataset-api-mock` refuses the whole query when its audit call fails. The field is DIDs by specification, not merely by preference: `GET /audit/log?subject_id=` filters the access log on this very list, and a person asks with a DID — so an address here never matched, which made the subject's own audit query silently empty. **The record is complete again since the same day:** `DataplaneRowFilter.subject_dids` carries the consenting subjects' DIDs beside the registry-native principals, the connector fills it, and both PEPs — `services/dataset-api-mock` and the celine `dataset-api` — report it instead of the principals. The field is optional at both ends on purpose: it narrows nothing, so a decision that omits it thins the record instead of refusing the query, which is what leaves a safe rebuild order (**the data plane first, the connector second** — the reverse is a `502` on every filtered dataspace query). `services/connector/tests/test_provenance_events.py`, `services/connector/tests/test_dataplane_authorize.py`, `libs/governance/tests/test_dataplane_contract.py` **Served keys, 2026-12-04 ([ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)):** a data plane may send the typed keys of the rows in a response (`served_keys`); the connector resolves them to DIDs against its own consent store and records the DIDs only (`served_subject_ids`). A key is never stored, never logged and never counted per value; a key no current grant carries is recorded as a number (`unattributed_key_count`). `services/connector/tests/test_read_attribution.py` |
| L-4 | An event is recorded once. Re-posting the same event is a no-op, not a duplicate | **Enforced.** An event without an `event_id` now gets a key derived from its own canonical payload (`sha256:<hex>`, `occurred_at` included), so the idempotency check matches on a retry. Emission is non-fatal and therefore retried, which made a duplicate the ordinary outcome of a timeout rather than an edge case. `services/provenance/tests/test_event_idempotency.py` |
| L-5 | Every principal named in an event becomes an agent in the graph | **Enforced.** `AccessRevoked.subject_id` becomes an agent linked with `prov:role: dataSubject` — distinguishing "it was about them" from the two parties that performed it — and `acted_by` on `CataloguePublished` / `DataIngested` becomes a pseudonymous `urn:ds:principal:<issuer>:<sub>` agent, with `actedOnBehalfOf` to the owner it claimed to act for. `services/provenance/tests/test_event_agents.py` |

### When recording fails: two correct answers, chosen by position

`L-1` says recording is not optional; `L-4` says emission is non-fatal and therefore retried.
Read together those look contradictory, and a reader who "aligns" one code path with the other
will break it. The rule that reconciles them is **where the emitter sits relative to the thing
being recorded**:

| The event describes | Correct failure policy | Where |
|---|---|---|
| Something that **has already happened** — a negotiation concluded, a transfer started | **Non-fatal, retried.** It cannot be un-happened, so refusing records nothing and loses the fact as well | `services/connector`'s `ProvBridge` |
| Something **about to happen**, which this component still controls | **Fatal.** Refuse, and there is nothing to record | a data-plane PEP's `QueryExecuted` |

A `QueryExecuted` from a PEP is the second kind: the rows are read and narrowed but not yet
returned, so a request that fails at the audit step discloses nothing. Serving them anyway
would leave a disclosure with no record, which is precisely what `L-1` forbids.

`services/dataset-api-mock` — the reference PEP — refuses, uniformly, for every shape of audit
failure. It previously had three policies for one event: a non-2xx was ignored, a connection
error was swallowed, and a token-fetch failure raised a 500. Two of the three served the rows.

## 3. The data model

`DSSC-PTO-10` requires the data space to choose a model; `-11` requires an existing open
standard; `-12` and `-13` require any extension to be a documented domain profile.

**Decision: W3C PROV-O, serialised as JSON-LD, with a documented domain profile.**

Every domain event is materialised into `prov_nodes` (Entity / Activity / Agent) and
`prov_relations` (PROV-O edges) inside a single transaction, and the validated event
payload is kept verbatim for replay.

**The domain profile** (`PTO-12`, `-13`) is the seventeen event types above plus the
platform's own vocabulary of entity and activity IRIs. It extends PROV-O rather than
replacing it: every relation is a PROV-O relation, and the extension is in *what* is named,
not *how*.

| # | Rule | Status |
|---|---|---|
| L-6 | The model is PROV-O. A participant storing logs in another model does not satisfy this rulebook | **Declared** |
| L-7 | The JSON-LD `@context` defines every relation the ingest path can produce | **Enforced, by a sweep rather than by review.** `invalidated` is defined in `PROV_CONTEXT` and accepted by `POST /prov/relations`, which used to reject the one term its own ingest path writes. **Both invalidation directions are now defined**, and they are not duplicates: `prov:invalidated` (Activity→Entity) is what `AccessRevoked` and `ConsentRevoked` write, `prov:wasInvalidatedBy` (Entity→Activity) is what `CatalogueWithdrawn` writes — and the direction decides where the fact can be found, since the lineage walk follows edges backwards in time from the thing they are about. A withdrawal on the dataset's own record sits beside the `wasGeneratedBy` its publication wrote. `services/provenance/tests/test_relation_vocabulary.py` scans the materialisers and fails on any relation the schema or the context does not also carry. `actedOnBehalfOf` and `wasInformedBy` remain accepted without a materialiser deliberately: this is a general PROV-O graph API, and the manual door should not be narrower than the vocabulary it publishes |
| L-8 | A node's PROV-O type is a property of the node, not of the position it first appeared in | **Enforced.** `upsert_node` reclassifies a node when a later event names a different type, and `relation_to_jsonld` labels each endpoint from the node's own `node_type` — `prov:entity` / `prov:activity` / `prov:agent` — instead of hardcoding subject→entity, object→activity. Direction moved to `ds:source` / `ds:target`, which is what `services/portal` now splits the graph on: the typed keys cannot carry direction when both ends share a type. `services/provenance/tests/test_jsonld_service.py`, `services/portal/tests/unit/lineage.test.ts` |
| L-9 | All principles from the Data Models building block apply to this data too (`PTO-59`) | **Declared** — see [Data models](data-models.md) |

## 4. Storage and access

`DSSC-PTO-14` asks how logs are stored and who can access them; `-15` asks whether storage
is local to participants or with an independent third party; `-16` asks for clear rules on
who may access what, under which conditions; `-17` requires those rules to be technically
enforceable.

**Decision: local storage, per participant. There is no independent Observability Service
and no third-party clearing house.**

| Question | Answer |
|---|---|
| Where (`PTO-15`) | Each participant runs its own `ds-provenance` over its own database. Provider and consumer each hold their own half of the record |
| Redundancy (`PTO-75`) | Both parties to an exchange record it independently. Neither copy is authoritative over the other; a discrepancy is a governance matter, not a technical one |
| Who may read (`PTO-16`) | Three audiences, three mechanisms — below |
| Enforceability (`PTO-17`) | Scope-based authorisation on the service routes; VC-based authentication on the subject route |

| Audience | Surface | Authorisation |
|---|---|---|
| The participant's own operators | `/prov/*`, `/audit/*` | `provenance.read` / `provenance.write` |
| A data subject, about themselves | the subject-facing event view | VC-JWT, verified against the trust-anchor key |
| Another participant | **nothing** | There is no cross-participant provenance API |

**The third row is a decision, not an omission.** A participant's provenance store is not
readable by its counterparty. Evidence sharing between participants is a governance
process — a party requests, a party produces — not an API. `DSSC-PTO-81` asks that trust
between a third-party observer and all other parties be ensured; the way this platform
ensures it is by having no third-party observer.

| # | Rule | Status |
|---|---|---|
| L-10 | A participant's provenance store is not readable by another participant | **Enforced** — no such route exists |
| L-11 | A subject may read the record concerning themselves, authenticated by credential rather than by service scope | **Enforced** **Since 2026-12-04 this includes dataspace reads of their own rows** (`L-19`, [ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)): a `QueryExecuted` whose served subjects include them, projected with only themselves in it and without the admitted list, the row count or the unattributed count — the right of access (GDPR Art. 15) to who read their data, and for which purpose |
| L-12 | Mandatory P&T data can be accessed and presented on demand (`PTO-79`) | **Enforced.** The lineage graph renders edges (see `L-8`), and `access_log` is written from `QueryExecuted` — the connector's PEP route `POST /internal/audit/query` already forwards it, so the compliance log is derived from the event that arrives rather than from a second caller nothing was ever taught to make. `GET /audit/log`'s `subject_id` parameter, declared since the route was written and never applied, now narrows the log. `services/provenance/tests/test_audit_log.py` **Refusals, 2026-12-04 ([ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)):** `QueryExecuted` may state `outcome` (`served` / `refused`), a `reason` code for a refusal and the stated `purpose`; migration `0005` projects them into `access_log`, `GET /audit/log` filters on `outcome`, and the summary counts `refused_queries`. A read that states none of them is recorded exactly as before, event id included. `services/provenance/tests/test_read_records.py`, `services/provenance/tests/integration/test_read_outcome_migration.py`, `ds-e2e --flow collector-holder` |
| L-13 | A service reading provenance holds a scope that permits it, and **a write scope is not one** | **Enforced, and tightened on 2026-09-20 after the opposite was measured live.** Every read route had accepted `provenance.read` **or** `.write`, on the reasoning that *"a caller trusted to write the graph is not a narrower principal than one trusted to read it"* and that a store is one participant's anyway. Both halves failed in a deployment where two participants share one realm: three organisation clients holding `provenance.write` alone read **every event in another participant's store**, a collector's withdrawal `reason` included ([ADR-0019](../decisions/ADR-0019-a-collector-says-why-it-withdrew.md)'s amendment). A store is per participant; a **realm is not**, and only the scope stood between them. Reads now require `provenance.read` and writes `provenance.write`, stated **per route** rather than at a router — a router-level floor is ANDed with the route's, so a mixed router can only ever carry the weaker of the two, which is how this arose. The widening's original beneficiary no longer exists either: `ProvenanceClient.get_lineage` was deleted ("this client writes; it does not read"). Who reads today: an operator, through the portal, under their **own** token — `ds-admin`, `ds-participant-admin` and `ds-participant-viewer` all carry `provenance.read` — and `svc-ds-e2e` in a dev or CI realm. Who writes and no longer reads: every connector's organisation client, and the out-of-repo onboarding service. A **data subject** reads their own record through `GET /prov/my/events` and is unaffected: it is scope-free by design (`L-11`). `services/provenance/tests/test_auth.py` pins all three directions, and sweeps every route so the next one cannot be added without a scope. **Rows already written are not cleaned**: what a deployment recorded before this date it still holds |
| L-14 | Recording must not slow the data path (`PTO-83`) | **Declared** — emission is a side call; no measurement exists |

## 5. Observability — the open gap

**Narrowing, and no longer the same gap.** Three of the four steps below are closed; step 4
is the one left, and one of its four SLIs was already derivable. Recording that precisely,
rather than omitting the section or claiming the whole capability, is its point.

What `DSSC-PTO-03`, `-42`–`-46`, `-57`–`-63` ask for and what exists:

| Asked | Status |
|---|---|
| Transaction observability for monitoring and troubleshooting (`-03`) | **present as of 2026-08-09** — traces span the services and the DSP hop, correlated by `ds.dsp.agreement_id`; see step 3. Before that: the troubleshooting floor only.** Until `libs/ds-obs`, *no Python service configured logging at all* — the root logger dropped INFO, so every service's own `log.info` reached nobody and only failures were visible. A successful crawl and no crawl were indistinguishable in `docker logs`. That is now one configured, level-controlled format across every service (`DS_LOG_LEVEL`, `DS_LOG_FORMAT`, `DS_LOG_ACCESS_HEALTH`). It is a floor, not the capability: nothing correlates a transaction across services |
| Horizontal and vertical requirements satisfied (`-42`, `-43`) | absent |
| Security controls, audit trails, compliance documentation maintained (`-44`–`-46`) | audit trail partially — see L-12 |
| Centralised metrics collection and visualisation | **absent, but every service is now a target.** `/metrics` is served by **all five** — `ds-identity-registry` was the last without one and gained it 2026-08-07, endpoint and `metricsFromPrometheus` NetworkPolicy in the same change — and scraped by nothing: no collector is deployed and **no chart emits a ServiceMonitor**, so `global.monitoring.serviceMonitor` opens the network path and nothing walks through it. That flag is now the only thing left between the targets and a collector |
| Real-time monitoring | absent |
| Global performance metrics, SLIs, SLOs | **possible, not built.** Latency was a bare `_sum` with no `_count`, no buckets and no path label, so no quantile was derivable from any service. `libs/ds-obs` makes it a histogram, which is what an SLI needs. Nothing consumes it yet, and the three *cross-service* operations below are still unmeasurable |
| Regular reports on performance, usage and security incidents | absent |

**Minimum viable close**, in order:

1. ~~Authenticate `/metrics`~~ — **done, and not the way this said.** Exposure is a
   deployment concern, answered by the chart: `global.networkPolicy.enabled` (true by
   default) applies default-deny and `ds.networkPolicy.metricsFromPrometheus` opens the port
   to the Prometheus namespace only, gated on `global.monitoring.serviceMonitor` (false by
   default). With chart defaults `/metrics` is reachable by nobody. Requiring a Keycloak
   token instead would **break** collection — a scraper holds none — replacing a working
   production control with a broken one; see decision `D-2` under `services/connector`.
   What was actually missing was narrower: `ds-provenance`'s chart omitted the
   `metricsFromPrometheus` include the connector and federated-catalogue charts carry, so
   with `serviceMonitor` on, its pod was still refused by default-deny. Added.

   **Correction:** an earlier draft of this step said that enabling `serviceMonitor`
   "produced a ServiceMonitor". It does not — **no chart in this repository emits a
   `ServiceMonitor` resource**, and the flag gates the NetworkPolicy alone. That is part of
   step 2, not a detail of step 1.
2. A Prometheus-compatible scrape target per service with a documented metric set.
   **Half done.** `libs/ds-obs` replaced four byte-identical copies of a per-service
   `metrics.py` with one implementation, and fixed the two things that made the targets not
   worth scraping: latency is a **histogram** (`_bucket`/`_sum`/`_count`, labelled by method
   and path) instead of a bare sum, and an unmatched route reports `<unmatched>` instead of
   its raw URL — which had been minting one permanent Prometheus series per URL anyone
   tried. The redundant `ds_http_5xx_total` family is gone.

   **`ds-identity-registry` closed 2026-08-07** — it served no `/metrics` at all, so the one
   component every participant depends on for identity was the only one nothing could
   observe. Endpoint and NetworkPolicy landed together, which is the lesson `ds-provenance`
   left one step earlier: *a target needs a path to it in the same change*, or turning
   `serviceMonitor` on aims a scrape at a pod default-deny still refuses and the only signal
   is a metric that never appears. Verified live on the dev stack — request counters and the
   latency histogram labelled by **route template**, `<unmatched>` for an unrouted URL — and
   the registry's own role sweep classifies the path, so an instance that mounted it without
   classifying it refuses to start (`roles.APP_PATHS`).

   **Closed 2026-08-08.** All four service charts emit a `ServiceMonitor`, gated on the same
   `global.monitoring.serviceMonitor` flag as the NetworkPolicy — both halves or neither, since
   a policy without a monitor opens a path nothing walks through (which is what this platform
   shipped) and a monitor without a policy is refused by default-deny (which is what
   `ds-provenance` did). It selects the Service by label and scrapes the **port name** `http`,
   not a number: a ServiceMonitor naming a port that does not exist scrapes nothing and reports
   nothing, which is the same silence this closes. Off by default, because a `ServiceMonitor`
   referencing a CRD the cluster lacks is a failed install.

   **The metric set**, served by every ds service at `GET /metrics` in Prometheus text format
   `0.0.4`:

   | Metric | Type | Labels | Meaning |
   |---|---|---|---|
   | `ds_service_up` | gauge | `service` | 1 while the process serves |
   | `ds_service_uptime_seconds` | gauge | `service` | seconds since start |
   | `ds_http_requests_total` | counter | `service`, `method`, `path`, `status` | requests, by outcome |
   | `ds_http_request_duration_seconds_bucket` / `_sum` / `_count` | histogram | `service`, `method`, `path` | latency, from which a quantile is derivable |

   **`path` is the route template, never the request URL** — `/admin/participants`, not
   `/admin/participants/did:web:…`. An unmatched request reports `<unmatched>`. The distinction
   is load-bearing: the version this replaces labelled by raw URL and minted one permanent
   series per URL anyone tried, which is a cardinality leak reachable by an anonymous caller.
3. OpenTelemetry traces across the DSP exchange, correlated by agreement id.
   **Done 2026-08-09.** The three-names-for-one-agreement-id problem it waited on was
   settled by `EDCL-06`: `dsp_agreement_id` is the *shared* id, `agreement_id` is local,
   and the correlation key has to be the first.

   **One switch, two languages.** `OTEL_EXPORTER_OTLP_ENDPOINT` — OpenTelemetry's own
   variable name, deliberately not a `DS_` alias — turns tracing on for the Python services
   through `ds_obs.tracing` and for the EDCs through the OpenTelemetry Java agent, which
   `services/edc-connector/entrypoint.sh` attaches on the same condition. So a deployment
   cannot enable half an exchange, which is the one failure mode that would leave the DSP
   hop dark while everything else looked instrumented. Unset means off everywhere, and each
   process says which at startup: *"no spans arriving"* and *"never switched on"* are
   otherwise the same observation.

   **The DSP hop is the EDCs' to produce, not ours.** A negotiation runs consumer EDC →
   provider EDC and neither is instrumented in this repository's code. EDC's own decision
   record (`2022-02-07-tracing`) settles the mechanism as the Java agent and propagates W3C
   trace context across the boundary — which is why the agent is in the image rather than a
   Python span pretending to cover a hop it cannot see.

   **Correlation is by attribute, not by parent span**, and that is what makes it survive a
   real dataspace. A counterparty exports to its own backend and may run no tracing at all,
   so a trace that needs both halves joinable works in dev and nowhere else. Every span a ds
   service emits while an agreement is in scope carries `ds.dsp.agreement_id`, stamped by a
   span processor rather than by tagging call sites — a hand-kept set of tag sites is the
   shape `E2E-03` and `E2E-14` both had to fix. The consumer's and provider's spans then
   carry the same value even when their traces never meet.

   | Property | Value |
   |---|---|
   | Protocol | OTLP over HTTP (`/v1/traces`) |
   | Server spans | named by **route template**, `/health` and `/metrics` excluded |
   | Client spans | every outbound `httpx` call, in all four Python services |
   | EDC spans | the Java agent's, including the DSP hop, named per participant via `OTEL_SERVICE_NAME` (in Helm, the release name) |
| Participant | `k8s.namespace.name` on every span's resource, in Helm |
   | Correlation | `ds.dsp.agreement_id` on every span in scope |
   | Not covered | database spans. Deferred rather than half-installed: the instrumentation hooks engine *creation*, and `connector.db.engine` builds its engine at import, before any app factory runs — installing it yields a working import, no spans, and nothing saying so |

   **The two mechanisms are complementary, and it is worth knowing which does what.** The
   attribute is on ds's own spans; the EDCs' spans are the Java agent's and carry no ds
   vocabulary. Inside one deployment they still land in the same trace, because the agent
   propagates trace context across the DSP hop — so "find the agreement, then read the whole
   exchange" is one query on the attribute followed by the trace id. Across two independently
   operated participants only the attribute survives, which is why it is the recorded key.

   **Measured on the dev stack, 2026-08-09**, after a full `task e2e:all`: seven services
   reporting (`ds-connector`, `ds-identity-registry`, `ds-provenance`,
   `ds-federated-catalog`, and `edc-rec`, `edc-third-party`, `edc-grid-operator`), **12
   traces spanning two EDCs plus three ds services** — both provider pairs among them — and
   `ds.dsp.agreement_id` present on the connector's spans for every agreement the run
   signed.

   Dev runs a Jaeger all-in-one at `http://tracing.dataspaces.localhost`, in the root
   compose, for the reason step 2 learned the hard way: **a target needs something to send
   to, in the same change**, or the only signal is a span that never appears.

   In a cluster the same rule has a second half: **the target has to be reachable**. Every
   pod is default-deny on egress, so the charts pair `global.tracing.endpoint` with
   `global.tracing.egressTo`, the collector's peers. An endpoint without them fails the
   render (`docs/deployment/exposure.md`).

   **And the agent has to be on.** Measured on a staging cluster with v0.4.0: the Python
   services' spans arrived, the EDCs' never did. The ds-edc chart set the container's
   `command`, which in Kubernetes replaces the image's ENTRYPOINT, so `entrypoint.sh`
   never ran and the EDC started with the endpoint set and no agent. The chart now passes
   `args`, and names each EDC by its release (`OTEL_SERVICE_NAME`) as compose does by
   participant. Every exporter also carries `k8s.namespace.name` in
   `OTEL_RESOURCE_ATTRIBUTES`: the Python services' `service.name` is the same in every
   participant, so without it one cluster's three connectors read as one.
4. SLIs and SLOs for the four operations that matter: catalogue fetch, negotiation to
   agreement, transfer to first row, consent decision to negotiation resume.
   **The only step still open, and now unblocked for all four.** *Catalogue fetch* is a
   single HTTP request the histogram measures directly. The other three are cross-service
   business latencies that no per-request histogram can express — they needed step 3, which
   now exists: each is the span of a trace filtered by `ds.dsp.agreement_id`.

   **Decided 2026-08-09: adopt provisional targets, then measure reality against them.**
   The alternative — measure first, commit later — sounds more rigorous and is how a platform
   ends up with four dashboards and no obligation. A number somebody can be wrong about is
   what makes the measurement worth reading.

   | SLI | Measured from | Provisional SLO |
   |---|---|---|
   | Catalogue fetch | `ds_http_request_duration_seconds{path="/consumer/catalog"}` | p95 < **2s** |
   | Negotiation → agreement | trace span set for one `ds.dsp.agreement_id`, request → FINALIZED | p95 < **30s** |
   | Transfer → first row | trace, transfer-start → first `/internal/dataplane/authorize` | p95 < **10s** |
   | Consent decision → negotiation resume | trace, consent write → negotiation leaves `pending` | p95 < **90s** |

   **These are provisional and labelled as such.** They are engineering judgement, not
   measurement: nothing has been observed against them yet, and the point of writing them down
   is that the first month's data will move them.

   **One of them is bounded below by the platform, and that is not negotiable by an SLO.**
   `DS_ACCESS_SCOPE_CACHE_TTL_SECONDS` is 60s, and `fail-closed` measures the consequence: a
   decision the EDC has cached is reused for up to that long, so *consent decision → resume*
   cannot beat 60s by construction. A target under it would be unachievable however well the
   platform performed — the same class of error as an SLO on a path whose retry budget exceeds
   it. Tightening that one means shortening the cache first, and the cache is also the window
   in which the platform cannot fail closed.

   **Not yet decided, and it changes where these belong:** whether these are internal health
   indicators or something a participant is promised. If the latter they are a rulebook
   obligation with a counterparty; if the former they are an operations concern and this table
   is documentation. They are recorded here as the former until somebody commits them.

## 6. Governance of these rules

`DSSC-PTO-19`, `-20`, `-21` require the agreements to be governed, recorded in the rulebook,
and maintained by a defined process.

1. The event vocabulary is code (`services/provenance/src/provenance/schemas/events.py`).
   Adding an event type means adding the schema, the materialiser and the emission point in
   the same change — a schema with no materialiser produces a validated event that enters
   no graph.
2. Any change to the seventeen types is a change to this page, in the same commit.
3. Removing an event type is a breaking change for any deployment relying on it as evidence
   and requires the same notice as a protocol change.
4. Retention of the provenance record itself: **kept for the life of the deployment.** It is
   evidence about the data space, not about a participant, and survives that participant's
   departure. A deployment with a statutory retention limit must set its own and record it
   in its own agreement text. **The person ids in it are not kept in clear that long**
   (`L-18`): after the retention period — default ten years — the record stays, and those
   ids become pseudonyms.

| # | Rule | Status |
|---|---|---|
| L-15 | An event type has a schema, a materialiser and an emitter, or it does not exist | **Enforced** since 2026-08-09. `POST /webhooks/transfer-process` has a producer (`TransferEventPublisher` in `services/edc-extensions`), so `TransferStarted` and `DataTransferCompleted` are reachable on the provider side, and `DataDisclosed` has one in `POST /admin/disclosure`. `CatalogueWithdrawn` arrived with all three in one change (2026-09-20): schema, materialiser and the emitter in the sync's reconcile — which is the order this rule requires and the reason [ADR-0017](../decisions/ADR-0017-the-sync-reconciles-and-says-so.md) left it owed rather than half-adding it. `UsageObligationFulfilled` was the one type this rule said did not exist while the schema still accepted it — **the schema is gone**, and `services/provenance/tests/test_events.py` asserts the event type is now refused, which is also the guard against it returning as a write-only surface. Two schema-accepted relation types still have no materialiser (defect **P3-4**) |
| L-16 | Provenance is retained for the life of the deployment and survives a participant's departure | **Declared.** Nothing deletes a record: the `DELETE` routes are gone (`L-17`), and retention pseudonymises person ids rather than removing records (`L-18`) |
| L-17 | The event record is **append-only and tamper-evident**. No route changes or deletes a record, and every stored event is hash-chained to the one before it, so a changed, removed or reordered record is found by recomputing the chain | **Enforced** since 2026-10-05. Until then any holder of `provenance.write` could soft-delete an entity, activity or agent (`DELETE /prov/{entities,activities,agents}/{iri}` set `invalidated_at`, which hid the node from every listing), and re-posting a node overwrote its label and description. The `DELETE` routes are removed, and a `POST` naming an existing IRI answers `409` with the node unchanged, as `POST /prov/relations` already did for an edge. Each `domain_events` row carries `seq`, `prev_hash` and `record_hash = sha256(prev_hash ‖ canonical(row))`, one chain per store, appended under a Postgres advisory lock. `GET /prov/chain/verify` (`provenance.read`) and `provenance-admin verify` recompute it and name the first failing sequence number. Rows written before this date were chained by migration `0004`'s backfill: they are tamper-evident from that point on, and nothing can say whether they were changed before it. **Limits.** Truncating the newest rows is visible only against a head recorded outside the store. The graph and `access_log` are projections of the record and are not chained; `access_log` has no write route of its own since `POST /audit/log` was removed on 2026-10-05. No [EDC](../edc/index.md) module models an audit trail: EDC's own decision record on entity updates (`docs/developer/decision-records/2023-02-22-update-entities` at the pinned tag) leaves audit tables out of scope. `services/provenance/tests/test_chain.py`, `services/provenance/tests/test_nodes_surface.py`, `services/provenance/tests/integration/test_chain_backfill.py` |
| L-18 | A record's **person ids** — `subject_id`, `user_did`, `authorized_subject_ids` — are replaced by their keyed pseudonyms once the record is older than the deployment's retention period. The record stays, the chain still verifies, and the subject still reads it | **Enforced** (`PROVENANCE_PERSON_ID_RETENTION_DAYS`, applied by `provenance-admin retention` on a schedule), since 2026-10-05. The period defaults to 3650 days, ten years: the ordinary limitation period for claims under Italian law (art. 2946 c.c.), configurable per deployment and to be confirmed by the deployment's data-protection contact. It cannot be switched off: `0`, a negative value or an empty one refuses to start. The pseudonym is `HMAC-SHA256` under `PROVENANCE_SUBJECT_PSEUDONYM_KEY`, which production refuses at its dev value. **The chain hashes the pseudonym from the first write**, so pseudonymising a row changes no hash, and a row given another person's pseudonym fails verification. Retention covers the payload, the `subject_id` column, the activity node's `external_meta`, the matching `access_log` rows, and an agent node named by a person id once no newer record names that id in clear. `GET /prov/my/events` matches a subject's id and its pseudonym. The run logs counts and the cutoff, never an id. `acted_by.subject` is deliberately out of scope: it names who decided (`L-5`), not whom the data is about. The service logs the period in force at startup. The key is never rotated, because a new key fails every existing record. `services/provenance/tests/test_chain.py`, `services/provenance/tests/test_lifespan.py` **`served_subject_ids` joined the list on 2026-12-04** ([ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)): hash-chained as a pseudonym from the first write, and pseudonymised in the payload and in `access_log` by the same run. `services/provenance/tests/test_read_records.py` |
| L-19 | **Who sees a record's subjects.** An operator view — `GET /prov/events`, `GET /audit/log`, the graph routes — names a subject in `served_subject_ids`, `authorized_subject_ids`, the single `subject_id` of any event, or `user_did` when it is one of that event's subjects, only when the operator's **own organisation** lists that subject as a member in the identity registry; every other subject in a list is a count (`served_subject_count`, `authorized_subject_count`), a single one is `subjectWithheld: true`, and an Agent node named by a withheld subject's id is left out of the graph with its edges. `GET /audit/log?subject_id=` and `GET /prov/events?subject_id=` answer only for a subject the caller may see named, and `/prov/agents/{id}` and a lineage rooted at one answer `404`. A subject sees, in `GET /prov/my/events`, a read that **served** their rows, with only themselves in it — not a read that merely admitted them, and not a refused one | **Enforced** since 2026-12-04 ([ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)). Provenance asks `GET /memberships/check` of the identity registry under the **operator's own token** (as `IdentityRegistryLoginBinding` does), so the registry bounds the answer to the caller's organisations. A service token, a seat the registry does not answer, a registry outage and a retention pseudonym all fall back to counts — the safe failure. The rule applies to records written before it too. Where the holder **is** the community, its operator sees its members, which it registered itself; where it is not, `D-20` holds: the holder serves the keys and never learns whose they are. The graph carries the number of served subjects and never their ids. **Extended to the single `subject_id` on 2026-12-04** (events, the graph's `subjectId`, subject Agent nodes): a holder that is not the community sees that a consent, a revocation or a read happened, by which collector and for which offer, never whose. `services/provenance/tests/test_subject_visibility.py`, `services/provenance/tests/test_read_records.py`, `services/connector/tests/test_read_attribution.py`, `services/dataset-api-mock/tests/test_read_reporting.py`, `ds-e2e --flow collector-holder` |

## Blueprint rows

**Closed by this page:** `DSSC-PTO-01`, `-02`, `-05`, `-06`, `-07`, `-08`, `-09`, `-10`,
`-11`, `-12`, `-13`, `-14`, `-15`, `-16`, `-17`, `-19`, `-20`, `-21`, `-40`, `-41`, `-58`,
`-59`, `-75`, `-81`, `-84`.

**Open:** `DSSC-PTO-03`, `-42`–`-46`, `-57`–`-63` (observability, §5). `DSSC-PTO-83`
(declared, unmeasured). `DSSC-PTO-79` is **closed** — defect `P1-4` is fixed and `L-12` now
records how.

**Closed, and without the caveat this paragraph used to carry.** `-40` and `-41` are claimed on
all seventeen event types having a reachable emitter (`L-1`).
`UsageObligationFulfilled` was **deleted** rather than implemented (`L-1a`): a consumer's
unverifiable self-report is not provenance, and neither DSP nor EDC models one. The count
returned to sixteen on 2026-09-20 with `CatalogueWithdrawn`, which is the opposite case —
a fact the platform produces and nobody records. `KeySuspension` made it seventeen on
2026-10-05 for the same reason: a holder taking a key out of its served set is a fact about a
release that the record otherwise could not show.
