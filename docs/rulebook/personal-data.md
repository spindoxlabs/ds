# Personal data

The rules that apply when a data product concerns a natural person.

Covers `DSSC-XCT-01`–`29`, and the parts of `DSSC-AUP` and `DSSC-PTO` that personal data
constrains.

This is the area where the platform is most developed and where the rules are most
consequential, so they are stated at more length than elsewhere.

## 1. Scope

**Decision: four declarations gate a dataset, and any one of them alone is enough.**

`classification: pii` is one of them and it is the one with a second consequence, which is
why this page used to name it as *the* switch. It is not, and the page said so for months
while the connector implemented something else. `connector.services.consent_vocabulary.requires_consent`
resolves the gate as the **disjunction** of four declarations
(`ds.governance.consent.consent_gate`):

| Declaration | Also does |
|---|---|
| `dataspace.consent_required: true` | nothing else — it is the explicit statement |
| `classification: pii` | drives the automatic ODRL prohibitions in [Policies](policies.md) §3 |
| `row_filters[]` — a filter binding a person | names the column rows are narrowed by. A filter binding an organization does not count, nor does a layer verdict (`allow_all` / `deny_all`) on either layer |
| `user_filter_column` | the legacy spelling of the same, superseded by `row_filters` (`GOV-05`) |

Those are two different consequences of `classification: pii` — gating the dataset, and
emitting the prohibitions — and this page previously read as though they were one.

**Why the disjunction matters to a reader.** Auditing *"which datasets in this deployment
are consent-gated?"* by grepping for `classification: pii` gives the wrong answer. Measured
across `celine-eu/celine-pipelines` on 2026-09-02: **zero** datasets carried
`classification: pii`, `dataspace.consent_required` was unset everywhere, and fifteen
personal datasets were gated solely by `row_filters`. By the rule this page used to state,
none of them were personal; by the rule the connector implements, all fifteen were gated.

**And to a producer.** Adding `row_filters` to a dataset silently makes it consent-gated;
removing them silently un-gates it, and the file looks *cleaner* afterwards. That direction
is now an **error** in `check_consent_coherence` — filters present with neither
`consent_required` nor `pii` is a file asserting per-subject access control while declaring
the data impersonal — so the un-gating cannot happen quietly any more.

A dataset gated by any of the four is subject to everything on this page; one gated by none
of them, is not.

`DSSC-XCT-02` requires pseudonymised data and personal data without direct identifiers to
be treated as personal data. This platform goes further in one direction and must be
honest about a limit in another:

| # | Rule | Status |
|---|---|---|
| D-1 | Pseudonymised data is personal data. A dataset keyed by device id or subject DID rather than by name is still `pii` | **Declared** — classification is the producer's declaration; nothing detects a misclassification |
| D-2 | Provenance records carry **codes, pseudonymous DIDs and hashes only — never PII** | **Enforced** by the event schemas across all sixteen types, and since 2026-09-20 at the one boundary where construction was not enough. "By construction" held for what a schema *declares* and not for what a caller *fills*: `QueryExecuted.authorized_subject_ids` is a free list of strings, and a live run put 22 raw email addresses in it. ds had handed them over itself — the data-plane row filter's `principals` must be registry-native for the handler to match rows, and in this realm a username is an email — and the data plane echoed them into its audit call. `POST /internal/audit/query` now records only `did:` values. The row filter keeps its usernames, because that is what filtering needs; the record does not get them — it gets `DataplaneRowFilter.subject_dids`, the same people as DIDs, added the same day so that a PEP has something safe to report rather than nothing. See `L-3` in [Provenance and logging](provenance-and-logging.md). **Since 2026-10-05 the pseudonymous DIDs a record holds age out too**: after the deployment's retention period they are replaced by keyed pseudonyms, and the record and its hash chain stay intact (`L-17`, `L-18`) **2026-12-04:** a read's served keys stay at the connector — provenance records only the DIDs they resolve to (`L-3`, [ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md)). |
| D-3 | A dataset may not be reclassified downward (from `pii`) without a documented assessment | **Declared** — no mechanism |
| D-3a | Any one of the four declarations above gates a dataset; they are ORed, never required together | **Enforced** — `ds.governance.consent.consent_gate`, one predicate for the ODRL offer, the PDP verdict and the compliance report. `allow_all` / `deny_all` are not a declaration (since 2026-10-18; before, the resolver dropped them on the person layer, which hid the question) |
| D-3b | A dataset declaring row-level filtering must also declare that it is personal | **Enforced** — an error in `check_consent_coherence`. Both directions of the coherence check are guarded now; until 2026-09-03 only the unenforceable one was, and a file could rest its whole protection on `row_filters` and pass |

### What a bare `ALLOW` means

`POST /internal/dataplane/authorize` answers `ALLOW` with no row filter when
`consent_gate` finds **none** of the four declarations and the dataset declares no row
filter binding an organization. An organization layer declared only as the verdict
`allow_all` gives the same bare `ALLOW`: it narrows nothing, so there is no filter to carry,
and there it is stated rather than absent. Otherwise that verdict is reached by *absence*,
not by assertion: nothing in the file said "this data is impersonal" — nothing said
anything, and the gate found nothing to object with.

**A layer verdict is a statement, not a filter.** The platform's row policy has two layers,
`person` and `organization`, and a file states what a layer does with `allow_all` (every
row) or `deny_all` (none), `binds` naming the layer (celine-utils `LAYER_HANDLERS`). Neither
is a consent declaration. `allow_all` travels nowhere — the `row_filter` slot stays empty
and the data plane applies its own declaration of the two layers. `deny_all` on either layer
answers `DENY` with `row_policy_denied`, before consent or organization is looked at:
nothing they could add changes the answer. Until 2026-10-18 the resolver silently dropped a
verdict on the person layer (it carries no `args`), so a person-layer `deny_all` read as
nothing declared and served; a malformed filter now fails the file's load instead of being
dropped.

**An organization filter is not lifted by the agreement.** When an ungated dataset declares
a row filter binding an organization (`binds: organization` — `organization_match`,
`member_wide`), the `ALLOW` carries that filter as declared, with no `principals`, `keys` or
`subject_dids`; of several, the first, since filters AND and a data plane refuses any one it
cannot apply. Until this was the case the verdict was bare and served every organization's
rows to any holder of an agreement.

**The consumer's organization travels beside it**, as the verdict's `organizations`. The
consumer presents its `OrganizationCredential` at negotiation (a DEFAULT DCP scope, so every
participant must hold one); EDC verifies it and stores it on the provider's agreement; the
connector keeps its `organizationId` and `organizationType` on the agreement row. Per
request, the issuer is asked whether that DID still holds a live `OrganizationCredential`
naming that organization (`/credentials/check`), and a declared `org_type` must equal the
presented `organizationType`. Any of these failing — nothing presented, two organizations
presented, the credential suspended or revoked since, the type differing — empties the list
and names the reason (`organization_unresolved`, `organization_type_mismatch`), and a data
plane applying an organization filter to an empty list serves **no rows**. The celine
`dataset-api` applies its own organization layer to the list (its GS-13); a data plane that
predates `organizations` refuses the filter as before. The authorize path logs when a
dataset serves no organization rows, so an empty result can be traced to it.

That is worth knowing when reading a decision, because it means the verdict cannot
distinguish *a producer who considered this and declared it impersonal* from *a producer who
never filled the fields in*. Making the open path positive — requiring an explicit
`consent_required: false` before the unfiltered path is taken — would turn silence into a
refusal instead of a permission, which is the rule `DataplaneRowFilter`'s `extra="forbid"`
already applies one layer down. It is **not** implemented: it is a fail-closed change that
refuses datasets which pass today and needs every deployment's governance updated first, so
it is a decision this page has to take before it is code
([#21](https://github.com/spindoxlabs/ds/issues/21), direction 3). Open. The statement now
exists — `allow_all` on the person layer says exactly "no person is behind these rows", and
the platform's validator requires both layers on every non-`open` dataset — but ds does not
yet *require* it before the unfiltered path.

Which declaration gated a dataset is recorded at the decision point — `consent_gate` names
its signals and the authorize path logs them — so a verdict can be traced back to the line
in `governance.yaml` that produced it. The verdict's own `reason` is a token a PEP matches
on and does not carry them.

**The limit worth stating plainly:** classification is asserted, not derived. If a producer
declares a personal dataset `green`, none of the protections on this page apply and nothing
in the platform will notice.

**One narrow exception, since 2026-09-03.** A dataset carrying a subject-keyed row filter is
evidence the platform *could* notice, and `check_consent_coherence` now does — not by
deriving the classification, which stays the producer's declaration, but by refusing the
combination as incoherent. Whether `classification` should be derivable at all is a separate
question and is deliberately still open
([#21](https://github.com/spindoxlabs/ds/issues/21), direction 4).

## 2. Legal bases

`DSSC-XCT-04` requires legitimate grounds; `DSSC-XCT-05` requires purpose limitation;
`DSSC-XCT-06` requires a cross-organisational consent management capability where consent
is the basis.

**Decision: the legal basis is declared per sharing offer, using DPV IRIs, and it
determines the user interface.**

| Legal basis | DPV IRI | Treatment |
|---|---|---|
| Consent | `https://w3id.org/dpv#Consent` | The subject gets a control. Grant and revoke are both real actions |
| Contract | `https://w3id.org/dpv#Contract` | **Disclosed, never asked.** Contract-based processing is not a choice, and offering a toggle that changes nothing is worse than not offering one |

| # | Rule | Status |
|---|---|---|
| D-4 | Only `dpv:Consent` offers get a UI control | **Enforced** |
| D-5 | A **covered processor** — same controller, same operation, acting under a data processing agreement (GDPR Art. 28) — is disclosed, never asked. `POST /consent/request` returns 409 and `/internal/consent/check` returns `should_ask: false`, so the pending guard does not park a negotiation on a question that has no answer | **Enforced** |
| D-6 | A legal basis other than consent or contract requires legal analysis and appropriate protection measures before it is added to the vocabulary (`DSSC-XCT-07`, `-08`) | **Declared** — the vocabulary is closed; adding a basis is a code change |

## 3. Purpose limitation

**The purpose vocabulary is the mechanism, and it is deliberately narrow.**

`dataspace.purpose[]` on a dataset is the **only** runtime declaration of what that dataset may
be used for. `tags` are DCAT-AP keywords: a topic is not a reason for processing. One meter
dataset serves incentive calculation, flexibility research and cost optimisation, so
mapping `meters → <a purpose>` is a category error, and `tag_to_purpose` exists only as an
authoring hint for scaffolding.

| # | Rule | Status |
|---|---|---|
| D-7 | An empty `purpose[]` is **never** a wildcard for personal data. The person was never told the use, so consent would fail GDPR Art. 4(11). Fail closed — and this applies to the *requested* purpose too, not only the declared one | **Enforced** |
| D-8 | Purpose matching follows the local `broader` chain only, never the DPV mapping | **Enforced** — see [Policies](policies.md) §2.1 |
| D-9 | Consent to a child purpose does not cover its parent | **Enforced** |
| D-10 | A purpose not in the active profile is a 422 at consent-write time, not a silently ignored value | **Enforced** — `consent_vocabulary.py` |

## 4. The consent key

**Decision: a consent record is keyed by (subject, purpose, recipient-role).**

The third element is the one that is easy to get wrong. **A controller is not a legal
entity.** A distribution system operator's grid-operations function and its metering
function are distinct controllers of the same readings: metering holds them, operations
wants them for planning, and consent to one is not consent to the other. `recipient_role`
is what makes that boundary checkable — a request arriving in the metering role is refused
against a row consented for operations, even though the recipient matches.

**Renamed 2026-09-17**, from `controller` / `controller_role`. That name meant the recipient,
the subject's home organisation and the GDPR Art. 4(7) controller at once, and only the first
reading held in every offer of a real four-hop chain. The values, the key and every stored row
are unchanged; the deprecated spellings are still read from a governance file.

**Decision, 2026-08-08: the role vocabulary is declared by the producer, in
`recipient_roles` beside the sharing offers.** It is not a participant attribute. A
participant's `roles` are DSP capacities — the identity-registry pins them to
`{provider, consumer}` — and an unbundled controller function is a data-protection fact about
one legal entity, not a capacity in the protocol. `D-11a` was checked against participant
roles until this date and was therefore **unsatisfiable**: no legal `recipient_role` could be
in that set, so the check either compared against an empty set and passed on anything, or
failed every offer that named a role. It compared against an empty set everywhere, which is
why nothing noticed. Declaring it beside the offers also makes it checkable offline, by the
producer's own gate, which is where a producer's declaration belongs.

| # | Rule | Status |
|---|---|---|
| D-11 | The consent key is (subject, purpose, recipient-role). Matching on the recipient alone is insufficient | **Enforced.** The field was `recipients.controller` / `controller_role` until 2026-09-17 and carries the same values under the names that say what they are — the DSP consumer, ODRL 2.2's `odrl:recipient`, the DSSC data recipient. The key is the same tuple, so no stored consent changed meaning and nobody was asked again (migration `0013`, and `user_visible_facts` keeps the payload key it had). Matching on the legal entity alone is still insufficient: a grid operator's grid-operations and metering functions are distinct controllers under unbundling rules |
| D-11a | An offer's `recipient_role` must be one the file declares in `recipient_roles`, and an offer naming a recipient that *is* unbundled must say which function | **Enforced** — `offer-recipient`, both directions errors (`libs/governance/src/ds/governance/compliance/consent_checks.py`). Checked offline, so it runs in `compliance.yml` on every change rather than only against a live registry |
| D-12 | A consent record carries a `legal_basis` evidence record: the DPV basis IRI, the consent-text version, the locale, a SHA-256 of the rendered text, the `user_visible_hash` and a submission reference — and, **when a collector registers data keys, its `key_assertion`** that the keys are the subject's (`D-12b`). **Codes and hashes only, never PII** | **Enforced** — surfaced on `GET /consent/my`, `/consent/status` and `/internal/consent/check`. The key assertion since 2026-10-05 ([ADR-0027](../decisions/ADR-0027-the-collector-asserts-whose-keys-it-registers.md)): `extra="forbid"`, digests and codes only — no fiscal code, no supply point, no hash of either |
| D-12b | **A holder releases a key's data on a collector's evidenced assertion, to one subject at a time, and can show it.** A collector registering typed keys asserts that they are the subject's: under which responsibility statement (version and SHA-256 of its text), by which method (`uploaded-document` or `offline-with-evidence`; a plain offline check is refused), when (`verified_at`, not in the future), by which operator (a pseudonym only the collector resolves) and on which evidence (at least one file digest). The holder's offer governance declares whether it is required and which methods it accepts; undeclared, it is required for a `pod:` key outside `DS_ENV=dev`. **One subject per `pod:` key at a holder** — a second is a `409`, released when the last grant carrying the key ends. `ConsentGranted` carries the assertion, `assertion_ref` and `keys_digest` (digests over the keyed blind indexes, never the keys); a data-plane allow carries `decision_ref`, which the data plane echoes with the agreement into `QueryExecuted`. **The holder may suspend a key** (`reason: holder_change`), which takes it out of the served set until a grant verified after the suspension; the collector sees it as suspended. The key ledger, owners, assertions and lifted suspensions **outlive the decision row** for the key-record retention period (default ten years, pending counsel) under GDPR Art. 17(3)(e), and only an operator's purge removes them after it | **Enforced** since 2026-10-05 ([ADR-0027](../decisions/ADR-0027-the-collector-asserts-whose-keys-it-registers.md)) — `services/connector/tests/test_key_assertion.py`, `test_release_link.py`, `test_key_record_retention.py`, `tests/integration/test_key_owners_on_postgres.py`; `services/provenance/tests/test_events_key_assertion.py`; `libs/governance` `test_sharing.py`. **What it does not prove:** that the supply point *is* the subject's — the platform holds no register of customers of record, and the holder runs no lookup. It records who asserted it and on what, and makes that party answerable. The suspension narrows the keys a row filter carries; a dataset matched on usernames is not narrowed by it. `ds-e2e` sends the assertion in `collector-holder` and `holder-keys`; no e2e flow exercises the suspension live yet |
| D-12a | **An organisation's own withdrawal may say why; nobody else's does, and no read returns it.** `POST /consent/admin/shares` takes an optional `reason` only with `enabled: false` and `decided_by: "collector"` (a membership ending) — on a grant, a relayed withdrawal or an operator's act it is a `422`. It is one line of at most 200 characters, and an `@` is refused. It is stored as the row's `revocation_reason` and carried by the holder's own `ConsentRevoked` event; it is never written to `message`, which every consent read projects | **Enforced** since 2026-09-19 ([ADR-0019](../decisions/ADR-0019-a-collector-says-why-it-withdrew.md)). *Who*: a relayed withdrawal is the member's (`D-15c`), so the organisation's words would be filed as the cause of a decision it did not take. *Length and `@`*: the value reaches provenance, where `D-2` admits codes, DIDs and hashes only — a cause is a line, a paragraph is a notes field, and the `@` check is the obvious case `AdminShareLegalBasis` already refuses, not every case. *Exposure*: `revocation_reason` is projected by no route — not the writer's answer, not `GET /consent/admin/subject-shares`, which another organisation speaking for the same member may call. Who sees it is the holder, in its own record and provenance store, and the subject, through `GET /prov/my/events`; no cross-participant provenance route exists |
| D-13 | The rendered-text hash is what proves *what the person was shown*. A translation may never widen a coverage window, change a resolution or invent a legal basis — the codes are authoritative and the frontend translates them | **Enforced** by construction: `GET /ns/sharing-offers` serves codes plus an English fallback, and dataset keys are not in the public projection. **A caller that needs the mapping is served by a route, never by the projection.** `POST /admin/disclosure` accepts an `offer_id` and resolves it through `consent_vocabulary.datasets_for_offer` server-side, so an offer-scoped export can be recorded without the keys ever being published — the alternative, adding them to the offer payload, would publish operator detail to the internet because that surface is unauthenticated by design |

### The scoped wildcard

The onboarding wizard records a subject's standing consent after approval via
`POST /consent/admin/shares`, naming an **offer**, not a dataset. The connector expands it
into `consumer_id = "*"` rows. The same route is how a **collector** — the organisation a
member belongs to — registers that member's decision at the organisation holding their data,
with the keys the data is stored under (`D-20`, `D-21`, [ADR-0015](../decisions/ADR-0015-a-collector-registers-consent-at-the-holder.md)).

**A decision about an offer is wildcard-scoped whoever records it.** The subject's own route,
`POST /consent/my/shares` with an `offer_id`, writes the same rows — a person deciding in the
portal and an operator recording that same decision at onboarding are one decision, and they
are one row. It keyed those rows on the connector's negotiation counterparty until 2026-09-09,
which is a transfer fact and not the party a member discloses to: every audience read asks
about the offer's controller and answered `[]`, so an export ran against a consent it could not
see. Naming a `consumer_id` explicitly is still a decision about one party (D-15).

**The same cell, and still not the same authority.** Because both routes write the same
row, a service provisioning an offer and a person deciding it in the portal land in one
cell — where the later decision has always won. That is right for two decisions by the same
authority and wrong across authorities, which is what D-15c settles: `decided_by` records
who took each decision, and a service cannot re-open one the person took (issue #34).

**On the `dataset_id` form, grants and withdrawals part company — deliberately.** *Stopping*
names no party, so it is a statement about every party and is written against the wildcard:
`/my-data`'s "Stop" is the blanket control, and pinning it to the negotiation counterparty made
it the *weakest* control on the page, invisible to every reader asking about anyone else.
*Enabling* stays aimed at the configured counterparty, because a bare dataset grant names no
offer and therefore carries no controller and no controller-role — and a wildcard row with
neither would authorise any party in any role for the purpose. Grants are aimed; withdrawals
spread (D-15a, D-15b).

| # | Rule | Status |
|---|---|---|
| D-14 | The wildcard admits any party **inside the circle** for that controller and purpose. It never admits a new controller and never a new purpose | **Enforced** since 2026-09-15. Both halves now hold. *A new purpose* is refused: every reader matches the row's purpose, and an empty purpose admits nothing (`D-7`). *A new recipient* is refused by `circle.admits_wildcard`, which admits the offer's recipient — resolved from `recipients.recipient` through the owner registry, since the offer names an alias and a requester is a DID — or a processor inside that recipient's circle, and nobody else. A joint controller is asked, not admitted: `covered_processor` is `inside and capacity == PROCESSOR`, and EDPB 05/2020 para 65 asks that controllers relying on the original consent all be named. One decision serves `/internal/consent/check`, `/internal/dataplane/authorize` and, through the first of those, `AgreementConsentFunction`, so the control plane, the data plane and the in-flight monitor cannot drift. `GET /consent/admin/shares` applies the same decision since 2026-09-16; until then it listed wildcard subjects for any consumer, so the audience it reported before a disclosure could include people the data plane would then refuse (issue #37). **It was *Partly enforced* between 2026-09-14 and 2026-09-15**: the circle was consulted only when consent was *absent*, so a wildcard grant reached any consumer holding an agreement for the purpose, and the refusal the rule names was the one case never evaluated. The narrowing gates only the direction in which a wildcard row *grants* — it still denies whatever it outranks, or a withdrawal would stop reaching the very parties this rule excludes (`D-15a`). The recipient is also in the `L-2` consent fingerprint (see `L-2` in [Provenance and logging](provenance-and-logging.md)). **Since 2026-09-17 the same declaration is also enforced by EDC**, where a dataset opts into it: `recipients.recipient` is what the `odrl:recipient` access-policy constraint is derived from, so D-14's admission and `C-21`'s visibility read one statement rather than two that can disagree — the plan's *one rule, one implementation*. The two are not redundant: the access policy decides whether a counterparty may negotiate at all, the wildcard decides whether a standing consent covers it, and a dataset that does not opt in is restricted by the consent layer alone. **Since 2026-09-17 an offer may be admitted only together with another** (`requires_offers`): where both are bound to the dataset, a grant of the dependent offer admits nobody unless the required offer admits them too, read with its own purpose and role; withdrawing the required offer withdraws the dependent admission and leaves the dependent row. A required offer bound elsewhere is not checked at this connector, and the compliance gate says so per dataset. The same procedure serves every reader above, and the registration route reports what is still missing |
| D-15 | A per-party row overrides the wildcard. An explicit grant and an explicit **opt-out** both win | **Enforced** |
| D-15a | **A grant applies only within the scope it names; a withdrawal applies to everything it covers, and between the two the later decision wins.** So a blanket "stop sharing" closes a per-party grant made before it, and a per-party grant made after it stands. Ties resolve to the withdrawal | **Enforced** since 2026-09-09. D-15 alone gave a per-party grant precedence *whenever* it was written, so a targeted grant from March outranked a withdrawal made today and the blanket control was the weakest one on the page — which Art. 7(3) rules out, withdrawal being no easier than the grant it undoes. Recency enters only between a withdrawal and a grant at a wider scope: an older per-party **grant** still outranks a newer wildcard grant (`decided_at` on the audience read depends on it). **Known limit, accepted 2026-09-25:** where the subject's own withdrawal and a later collector's withdrawal both stand in a cell ([ADR-0020](../decisions/ADR-0020-each-withdrawal-is-its-own-record.md)), the comparison uses the presented row — the subject's — so a per-party grant made between the two survives the collector's withdrawal. It behaved the same before ADR-0020, when the collector's row was not stored. No collector writes per-party cells, so it is reachable only through a subject approving a consumer's ask directly; it is to be decided with whatever surface first exposes that approval, together with what a collector's withdrawal means |
| D-15b | An explicit per-party **opt-out** is never revived by a broader grant, whenever that grant was made. Only a later decision naming that same party can lift it | **Enforced** — the sticky half of D-15a, and the reason the rule is not simply "the newest row wins". Grants are aimed; withdrawals spread |
| D-15c | **A withdrawal may only be lifted by the authority that made it, or by the subject.** A decision the data subject took themselves is theirs to re-open; a service, an operator or a collector that would overwrite one is refused (`409`), naming the withdrawal. **A withdrawal an organisation relays from its member is the member's** (`decided_by="subject"`), so no later provision lifts it. A withdrawal a collector took on its own (`decided_by="collector"`) may be lifted by that collector or the subject — not by another collector, and not by the holder's services; a collector may not lift a withdrawal the holder's services or operators made. A withdrawal the holder's own authority made — its organisation client, its operator, or the retired plain-service path (`decided_by="service"`) — may be lifted by that same authority, because it is the same authority deciding again. The one exception is an operator sending `override_subject_withdrawal` — a declared act with its own evidence, stored on the row and stamped `decided_by="operator"` | **Enforced** since 2026-09-09. D-15a/b are about **scope** — which of two rows at different scopes wins. This is about **authority**, and it is a different question with a different answer: inside one cell the later row has always won, so `POST /consent/admin/shares` appended a fresh `granted` row over a person's withdrawal and nothing refused, warned or recorded it — with a caller-supplied evidence record attached, which made the provenance trail read as a consent proven at a moment the person had already said stop (issue #34). `ConsentRequestORM.decided_by` is what the rule reads; it defaults to `subject` for rows written before it, which over-protects a service's own historical withdrawals and never a person's. **Since 2026-09-17** its value space is a database constraint (`subject`, `service`, `operator`, `collector`, migration 0012), and the row names the registering organisation (`collector`) so a collector's own withdrawal is attributable to that collector. **Since 2026-09-21 each withdrawal is its own record** ([ADR-0020](../decisions/ADR-0020-each-withdrawal-is-its-own-record.md)): a withdrawal over another authority's standing withdrawal, in either order, is a row of its own with its own time and reason, and the standing row is left as written. Whenever the subject's own withdrawal stands, it is the row every reader presents, and lifting the cell needs authority over every withdrawal standing in it, so only the subject or the evidenced override lifts it. A subject's withdrawal used to be re-stamped over a collector's row, keeping the collector's time and reason (which also dated the subject's blanket stop too early for `D-15a`), and a collector's withdrawal over the subject's was not recorded at all |

## 5. Asking, granting and revoking

**A consumer asks by negotiating, not by calling an API.**

There is no cross-participant consent API, and its absence is a design decision worth
recording. A provider-side negotiation for a consent-gated dataset is parked by
`ConsentPendingGuard`; the connector records the ask from EDC's **DCP-verified**
`counterPartyId` and the offer's asset and purpose constraints. The subject decides through
`/consent/my/*`; a grant clears `pending` through a resume endpoint in this repository's EDC
extension and the negotiation continues.

The reason: DSP already carries the requester's identity, cryptographically. Re-deriving it
from a header proved it more weakly. `POST /consent/request` survives only as the
provider-local seeding route for an operator or the portal, authenticated as a service.

| # | Rule | Status |
|---|---|---|
| D-16 | The identity recorded against a consent ask is the DCP-verified counterparty, never a self-asserted header | **Enforced** |
| D-17 | Revocation terminates a **running** transfer, not merely future ones — **when it removes the last consent for that consumer and dataset**. While anyone else still consents, the transfer continues and the row filter drops the withdrawing subject's rows | **Enforced, and asserted live since 2026-08-09.** The qualifier is not a weakening: `AgreementConsentFunction.inFlight` asks `consent.check("", dataset, consumer, purposes)` — **no subject named** — so what a running transfer needs is that *somebody* still consents. One person withdrawing must not cut off everyone else's lawfully shared data, and it does not. Two enforcement points, on two clocks, both measured: the per-query row filter drops that subject within the same second, and the transfer process reaches `TERMINATED` **3s** after the last consent goes. `ds-e2e --flow consent-withdrawal` asserts both, reading the terminal state from the **provider EDC** rather than inferring it from a 403 — a 403 is also what an unrelated denial produces — and it establishes the last-consenter precondition explicitly, because inheriting it from whatever ran before is how the first version of that flow passed alone and failed in the suite. `FailClosedTest` covers the unit case. See [Policies](policies.md) A-12 |
| D-18 | A pending question that nobody can answer must not park a negotiation forever. A covered processor, and a purpose the offer does not carry, both resolve without asking. **At a holder whose subjects' decisions are registered by a collector**, the member cannot see the holder's asks: they are listed to the collector in its per-subject read-back, which answers by registering the offer decision, and the TTL sweep still bounds them | **Enforced** for the covered-processor case. The holder's asks reach the collector through `GET /consent/admin/subject-shares` (2026-09-17); a registration does not resume a parked negotiation, so the consumer negotiates again, and an unanswered ask ends at the sweep. The failure mode is real and has occurred: a policy published with no purpose constraint parked every negotiation on a question nobody could answer, with no error and no log |
| D-19 | A subject may see every consent they hold and every ask outstanding against them. **One subject's decisions at two connectors** — their own community's and a holder's where the community registered them — are both visible to them: the first directly, the second through the organisation that speaks for them | **Enforced** — `/consent/my/*`, authenticated by VC-JWT rather than by service scope. A member's credential names their own participant, so a holder's `/consent/my/*` does not serve them; their community reads the holder's record for them one subject at a time (`GET /consent/admin/subject-shares`) and shows it. `ds-e2e --flow collector-holder` reads it back live |

## 6. Natural-person identity

`DSSC-XCT-09` requires the identity management capability to deal with natural persons.

**Declared 2026-09-17: an organisation's automation may negotiate for personal datasets, and
that is not a deviation.** `XCT-09` asks for a *capability*, which ds has: member credentials
and subject DIDs, below. It does not require every actor to be a natural person. An
organisation's own client (its batch jobs) may negotiate and transfer where a legal basis or
contractual agreement exists, on three conditions:

- the act is attributable: provenance records the client that acted and the organisation, a
  legal person and the accountable party, that it acted for;
- what the token can obtain is limited by the provider's policy (recipient, purpose, contract),
  so the EDC agreement drives and the token is only the operational means;
- the token never reads a person's consents (`D-20`).

Which person configured the automation is an administrative record, not a protocol
requirement.

| Aspect | Decision |
|---|---|
| Identifier | A subject DID, `did:web:<participant>:users:<id>` — in the namespace of the organisation that holds their credentials (`D-22a`), with an opaque `<id>` (`D-22c`) — mapped from a Keycloak user |
| Credential | `DataSubjectCredential`, issued by the trust anchor |
| Authentication to subject surfaces | VC-JWT headers (`X-Subject-Id` + `X-User-VC`) verified against the trust-anchor key, with `exp` and the anchor's signed status register required, **plus the subject's own Keycloak login token**, bound to the credential's subject by the registry's Keycloak mapping (since 2026-10-05, [ADR-0024](../decisions/ADR-0024-a-person-route-takes-the-persons-login.md)). It is **not** the scope-based service guard, and a service token beside the credential is refused outside dev |
| Role composition | Additive. The same person may hold `DataSubject` and `ConsumerUser` |
| Community role | A `communityRole` claim on the credential — `consumer`, `prosumer`. Distinct from the `role` claim above, which is the *protocol* role a verifier checks |

| # | Rule | Status |
|---|---|---|
| D-20 | Subject-facing surfaces authenticate the subject's credential, never a service's scope. A service token — an organisation's own included — must not be able to read one person's consents. **Amended 2026-09-17:** an organisation's own client token may negotiate and transfer on `/consumer/*` for its own participant only, holding EDC's scope for the call, and every such act records the client and the organisation it acted for (`XCT-09`). **Amended again 2026-09-17:** an organisation that a holder accepts as a **consent collector** (a relation in the identity registry) may write its own members' decisions at that holder and read back those members' decisions one at a time — never another organisation's members, never a roster, never `/consent/my/*`. **Only an organisation's own client registers consent**: a plain service token and a participant operator's seat are both refused, and a person reaches the route only through `connector.admin`, for the evidenced override. **Amended 2026-09-25:** that read-back may also be a **list per offer** (`GET /consent/admin/decisions`), every state, under the same bound and nothing weaker — the acceptance check, a membership check per subject, and only the decisions that organisation collected. It reaches no subject the one-at-a-time read does not; anyone else's cross-subject read is still the audience permission, and the audience still lists grants only. **Amended 2026-10-01:** the **holder** — this connector's own organisation client, the deployment operator, or a person granted `connector.consent.holder.read` for this participant — may read the typed keys its own data plane serves per offer, and their history, as **keys only**: never a subject, a count of subjects or a reason. A collector and a plain service token are refused ([ADR-0022](../decisions/ADR-0022-a-holder-reads-the-keys-it-serves.md)) | **Enforced** — `/consent/my/*` and `/consent/status` take only the VC-JWT path; `/consumer/*` takes a `ConsumerUser` VC-JWT or the organisation token, which is refused (`403`) when its `sub` names another participant or it lacks the scope, and gets no owner-perimeter pass. Provenance attributes the act to `acted_by` (the client) on behalf of the participant DID. `ds-e2e --flow organisation-token` asserts both directions live ([ADR-0014](../decisions/ADR-0014-management-api-v5-and-the-organisation-actor.md)). The collector exception is checked per call — accepted for this holder, the subject a member of the collector — and `ds-e2e --flow collector-holder` refuses an unlisted organisation, another organisation's member and both participant operator seats live ([ADR-0015](../decisions/ADR-0015-a-collector-registers-consent-at-the-holder.md)). The list form refuses an unaccepted caller rather than answering empty, drops a subject who is no longer a member, lists no other organisation's registration, and presents the row the per-subject read presents; the same flow checks it live ([ADR-0021](../decisions/ADR-0021-an-organisation-lists-its-own-members-decisions.md)). The holder's key read refuses a collector, another organisation, a plain service token and a participant seat without the permission, returns no subject, and lists exactly the served keys; `services/connector/tests/test_consent_holder_keys.py` and `ds-e2e --flow holder-keys` assert it live ([ADR-0022](../decisions/ADR-0022-a-holder-reads-the-keys-it-serves.md)) **Amended 2026-10-05:** the per-subject read-back (`GET /consent/admin/subject-shares`) lists only the cells the calling organisation **collected** — the predicate `GET /consent/admin/decisions` already used — with the member's own decision in them and the open asks (`D-18`); another organisation's cells are not listed, not even as a state. Membership is checked *now*, and a DID can carry history from an organisation the person left; the deployment operator reads every cell ([ADR-0028](../decisions/ADR-0028-a-member-who-moves-gets-a-new-did-and-takes-the-login.md), `services/connector/tests/test_member_moves.py`). **Per-read attribution respects it (2026-12-04):** the holder's data plane reports the keys it served and the **connector** resolves them; provenance shows the holder's operator only the subjects its own organisation lists as members, and every other subject as a count, so a holder that is not the community still never pairs a key with a person (`L-19`, [ADR-0031](../decisions/ADR-0031-the-control-plane-attributes-a-read.md); `ds-e2e --flow collector-holder` checks it live). The same holds for the single `subject_id` of every provenance event and the graph's subject Agent nodes: such a holder's operator sees that a member consented, withdrew or was read, by which collector, never who. |
| D-21 | Membership in an owner organisation is checked against the registry at consent-write time, not read from a JWT claim. The portal reads claims for UX; **data access decisions always go through the registry API**. **The organisation is the one the writer speaks for** — the collecting organisation for a collector, the connector's own for its services — never the offer's recipient | **Enforced** — since 2026-09-17 `POST /consent/admin/shares` asks `/memberships/check` against the owner the registry names for the writer's DID (`GET /consent-collectors/check`); it asked against the offer's recipient, which is the wrong organisation whenever the recipient is not the members' own |
| D-22 | A path-bearing subject DID must resolve, and its document asserts **no verification method** — the person holds no key | **Enforced.** The service itself serves the did:web path form (`/{path}/did.json`), so resolution no longer depends on an edge-proxy rewrite. The document carries `id` and nothing it cannot back: a subject presents nothing and signs nothing, so a key would be read by nobody. The DID must still resolve because it is what consent records, provenance events and `credentialSubject.id` point at |
| D-22a | A person's DID sits in the namespace of the organisation that holds their credentials — `did:web:<participant>:users:<id>` — and **that** organisation publishes it | **Enforced** (`DID-11` step 2). It was `did:web:users.<anchor-domain>:<id>`, which said every person in the dataspace belonged to the trust anchor; the party that onboarded them, vouches for them and answers for them is their REC. A custodian learns of a person by *receiving their credential*, which is what creates the row it then publishes **Since 2026-10-05** a DID is reused for a person only while it holds a credential not revoked (a second role shares it); a person released and onboarded again is issued a **new** DID in the issuing organisation's namespace, a spent DID is never issued again (`409`), and the login moves to the new DID through that organisation's sync, the old binding kept as released history. Nothing recorded under the old DID is rewritten ([ADR-0028](../decisions/ADR-0028-a-member-who-moves-gets-a-new-did-and-takes-the-login.md)). |
| D-54 | **What a person is in their community is a credential claim, not a database column.** `communityRole` on their `DataSubjectCredential`, changed by reissue (`P-28`) | **Enforced** — `organization_memberships.role` is dropped (migration 0017). It was written by three code paths and read by none, so it could go stale with nothing noticing, and a sharing offer could not gate on it. As a claim it is checkable: `admitted_by: [{credential_claim: {claim: communityRole, value: prosumer}}]`, evaluated by `circle.py::_holds_credential_claim` against `GET /credentials/check`. **`communityRole`, not `role`** — `role` carries the protocol role (`DataSubject`, `ConsumerUser`) that ds-connector and ds-provenance check as `required_roles`, and reusing it would 403 the holder out of every route they could previously reach |
| D-55 | A claim constraint is evaluated **where the state lives**, and only an *active* credential satisfies one | **Enforced** — `_claims_match` in `api/v1/credentials.py` runs behind the `status == "active"` filter, so a superseded credential's signed JSON still says `communityRole: consumer` and does not admit anyone. A half-specified filter (`claim` without `value`) is a **422**, never "any value": widening a query silently is the failure class this endpoint replaced |
| D-56 | **A person's credential is short-lived and renewed by the registry, invisibly to them.** A `DataSubjectCredential` lives 30 days (an explicit lifetime is capped at 90). Before it expires the trust anchor issues a **successor** — same subject, DID, role, organisation and claims; a new id and status-list index — delivered only to the linked organisation's custodian, and leaves the predecessor to expire rather than revoking it. It renews **only from a live predecessor, for a live member**: not revoked or suspended, a DID neither spent nor deactivated (a released identity is never revived), the organisation verified, the membership standing — re-checked in the transaction that inserts. Whatever retires a person's credentials retires every live one, successor included, and the newest is the one presented | **Enforced** — `ir-cli credential renew` (daily; exit 1 on any failed renewal or delivery), `services/identity-registry/src/identity_registry/services/renewal.py`, `services/identity-registry/tests/test_credential_renewal.py`, and on Postgres `services/identity-registry/tests/integration/test_credential_renewal_pg.py` (a renewal waits for a release holding the membership row and then refuses; two racing runs issue one successor). `/users/resolve` lists the newest first, which is what the portal presents. A role transition during the overlap suspends both. Organisation and participant credentials keep the year-long lifetime: nothing renews them. **Residual:** an expired credential older than the grace period (30 days) is renewed only by an operator (`--subject`), and a caller that stored a credential id at issuance holds the first-issued id, not the current one |
| D-22b | **One human, one identifier**, however many organisations hold credentials about them | **Enforced.** Roles are additive and issuance is per role, so deriving the DID from each call's organisation would give a dual-role person two identifiers — splitting their consent records, memberships and provenance in half, silently. The first organisation to onboard them decides where they live; custody still follows each credential |
| D-22c | **A subject id is opaque, and whoever generates one must not make it revealing.** The `<id>` in `did:web:<participant>:users:<id>` is a one-shot identifier: nothing converts it back to the person, and the mapping from a person to their DID lives in the registry that owns the member (a community registry's user id ↔ DID, say), never in the DID. The rule binds the **generator** — any caller that passes `subject_id` to `POST /admin/credentials/data-subject` or `--subject-id` to `ir-cli credential issue-data-subject`: the id must not reveal the person. Not an email or its local part, not a member code or a username another system resolves, not a date-bearing reference. Beyond that the format is not limited, and the registry does not validate it. The registry itself generates none: `POST /users/resolve` answers an unmapped person with a 404 and takes no `derive` (the query form that carried it, `GET /users/resolve`, was removed on 2026-10-05) | **Declared** since 2026-09-21. A caller-side rule, so nothing in ds can check it: `subject_did_for` joins the id into the DID verbatim, by decision — the format stays open and only revealing ids are ruled out, and "revealing" has no checkable form (a member code and a random token are both short strings). The registry's own generator, `derive_email_subject_id` (`email-` and the first 96 bits of an HMAC-SHA256 of the normalised email, keyed with `IDENTITY_REGISTRY_ENCRYPTION_KEY`), was removed on 2026-10-01: an id derived from an address ties a DID to something the person can change, and every caller now mints its own (a random UUID is the simple compliant choice). The `email-<24hex>` ids it issued before that stay valid: each was stored with its DID and mapping at first issuance and never re-derived, so they resolve and verify as before (`test_an_email_derived_did_issued_before_the_removal_still_resolves`). A caller that passes a revealing id breaks this rule and is not stopped **2026-10-05:** a caller re-onboarding a released person sends a **new** id. The same id in the next organisation's namespace mints a new, valid DID whose suffix links it to the old one for anyone who sees both; in the same namespace it names the spent DID and is refused (`409`, [ADR-0028](../decisions/ADR-0028-a-member-who-moves-gets-a-new-did-and-takes-the-login.md)). |

## 7. The intermediary question

`DSSC-XCT-17` requires acknowledging that some intermediation activities fall under the
Data Governance Act; `DSSC-XCT-26` requires an intermediary in a consumer-to-intermediary-to-business
flow to have means to manage consent on behalf of natural persons.

**Decision: this platform is an intermediary in the DGA sense when a deployment operates it
on behalf of data subjects, and it provides the consent-management means `XCT-26` requires.**
Whether a given deployment triggers DGA notification obligations is that deployment's legal
assessment, not a property of the software. What the software guarantees:

- consent is managed per subject, per purpose, per controller-role, with evidence
- the operator cannot fabricate a consent without producing a `legal_basis` record naming
  the text version and its hash
- every grant, revocation and disclosure is recorded as a PROV-O event

**`DSSC-XCT-27`** — an anonymisation capability that can prove effective anonymisation for
the non-personal / anonymised intermediation case — **does not exist**. A deployment
needing it must anonymise before ingest. Recorded in
[Scope and deviations](scope-and-deviations.md) §2.

## 8. Subject rights

| Right | How it is served | Status |
|---|---|---|
| Access — what is held about me | `GET /consent/my`, plus the subject-facing provenance view | **Enforced** |
| Withdrawal of consent | `/consent/my/*` revoke; terminates running transfers | **Enforced** in design (see D-17) |
| Erasure | Via the retention duty on the consumer's side (`odrl:delete` with `delayPeriod`), and the provider's own retention. **Not** the holder's record of what it released on whose assertion: the key ledger, key owners and key assertions are kept for the key-record retention period after the key stopped being carried, under GDPR Art. 17(3)(e), and erasing a decision row leaves them (`D-12b`) | **Declared** — the obligation is expressed in the policy; nothing verifies the consumer performed it. The Art. 17(3)(e) retention is enforced by construction (`ON DELETE SET NULL`, purge only after the period); its length is pending legal counsel |
| Transparency of recipients | The sharing offer names the controller and the processor category, and `GET /consent/my` shows what is granted to whom | **Enforced** |
| Objection / opt-out | An explicit opt-out row overriding the wildcard | **Enforced** |

`DSSC-XCT-08` requires "appropriate data protection measures, such as guaranteeing data
subjects' rights to delete personal data". **The honest statement is that erasure is
contractual, not technical**: once rows have been transferred under an agreement, this
platform expresses the deletion duty and records the disclosure, and cannot compel deletion
on a consumer's premises.

## Blueprint rows

**Closed by this page:** `DSSC-XCT-02`, `-04`, `-05`, `-06`, `-07`, `-08`, `-09`, `-17`,
`-26`.

**Open:** `DSSC-XCT-27` (anonymisation capability — out of scope, §7). **D-17 is now
enforced** — `P1-1` is closed, so revocation reaches a running transfer rather than only a
future one. **D-22 is enforced** — `P1-6` is closed: the service serves the did:web path form
itself rather than depending on an edge-proxy rewrite.

**Beyond the blueprint:** the recipient-role dimension of the consent key (D-11), the
scoped wildcard with opt-out precedence (D-14, D-15), the disclosed-processor rule (D-5),
the rendered-text hash (D-12, D-13) and revocation reaching a running transfer (D-17) are
not asked for by DSSC. They are recorded here because they are rules participants must
follow, not because a row requires them.
