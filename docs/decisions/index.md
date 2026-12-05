# Decisions

Architecture decision records: **why a technical choice was made here**, when the reason
is not derivable from the code and would otherwise be re-litigated.

An ADR is not a rule. `docs/rulebook/` holds what this dataspace has decided to do about a
blueprint obligation — those rules are measured, each one claiming an enforcement status
that `task rulebook:status` checks against the tests that name it. An ADR has no blueprint
referent and nothing measures it. ADR-0004 states the boundary.

| ADR | Decision |
|---|---|
| [ADR-0001](ADR-0001-conformance-stays-with-the-rulebook.md) | Traceability stays with the rulebook and `ds-conformance` |
| [ADR-0002](ADR-0002-agent-material-is-not-committed.md) | Agent working material is not committed |
| [ADR-0003](ADR-0003-plans-hold-intent-work-holds-progress.md) | ~~Plans hold intent, work holds progress~~ — superseded by ADR-0002 |
| [ADR-0004](ADR-0004-decisions-versus-rulebook.md) | What is an ADR and what is a rulebook rule |
| [ADR-0005](ADR-0005-knowledge-mirrors-the-tree.md) | ~~Knowledge mirrors the repository tree~~ — superseded by ADR-0002 |
| [ADR-0006](ADR-0006-defect-ledger-owns-its-namespace.md) | ~~The defect ledger owns its identifier namespace~~ — superseded by ADR-0012 |
| [ADR-0007](ADR-0007-host-gateway-binding.md) | Backend URLs use the Docker host gateway |
| [ADR-0008](ADR-0008-data-is-the-only-writable-root.md) | `data/` is the only writable root |
| [ADR-0009](ADR-0009-enumerate-by-glob.md) | Iterate, never enumerate |
| [ADR-0010](ADR-0010-integration-layer-exists-for-the-database.md) | The integration layer exists because migrations run in no unit test |
| [ADR-0011](ADR-0011-ci-provisions-a-real-realm.md) | CI provisions a real Keycloak realm rather than mocking it |
| [ADR-0012](ADR-0012-defects-are-issues.md) | Defects are issues, not a repository artifact |
| [ADR-0013](ADR-0013-governance-shape-comes-from-celine-utils.md) | The governance shape comes from `celine.governance`, not a parallel implementation |
| [ADR-0014](ADR-0014-management-api-v5-and-the-organisation-actor.md) | The management API is v5beta behind OAuth2, and an organisation can act as itself |
| [ADR-0015](ADR-0015-a-collector-registers-consent-at-the-holder.md) | A collector registers consent at the holder |
| [ADR-0016](ADR-0016-access-policy-and-contract-policy-are-two-policies.md) | The access policy and the contract policy are two policies, and membership is a credential claim |
| [ADR-0017](ADR-0017-the-sync-reconciles-and-says-so.md) | The provider sync reconciles, and its answer agrees with what happened — *amended 2026-09-20: the withdrawal is recorded, as `CatalogueWithdrawn`* |
| [ADR-0018](ADR-0018-the-edc-schema-migrates-through-edcs-own-bootstrapper.md) | The EDC schema migrates through EDC's own bootstrapper |
| [ADR-0019](ADR-0019-a-collector-says-why-it-withdrew.md) | A collector says why it withdrew |
| [ADR-0020](ADR-0020-each-withdrawal-is-its-own-record.md) | Each withdrawal is its own record, and the member's is the one presented |
| [ADR-0021](ADR-0021-an-organisation-lists-its-own-members-decisions.md) | An organisation lists its own members' decisions, every state, bounded as the per-subject read-back |
| [ADR-0022](ADR-0022-a-holder-reads-the-keys-it-serves.md) | A holder reads the data keys it serves, and their history, as keys only |
| [ADR-0023](ADR-0023-a-persons-authority-has-two-levels.md) | A person's authority has two levels: an allowlisted realm role (platform) or an organisation's own group (that organisation) |
| [ADR-0024](ADR-0024-a-person-route-takes-the-persons-login.md) | A person route takes the person's own Keycloak login, bound by the registry to the credential's subject; revocation and `exp` are required |
| [ADR-0025](ADR-0025-the-provenance-record-is-a-hash-chain-over-pseudonyms.md) | The provenance record is append-only and hash-chained over keyed pseudonyms of person ids, so retention can pseudonymise them and the chain still verifies |
| [ADR-0026](ADR-0026-an-organisation-acts-through-its-collector-client-one-audience-per-scope.md) | An organisation acts through its collector client (`svc-ds-collector-<alias>`, no EDC power), each act an optional scope with one audience the receiver checks; a suspended organisation does not act |
| [ADR-0027](ADR-0027-the-collector-asserts-whose-keys-it-registers.md) | A collector asserts, in the evidence record, whose keys it registers and on what evidence; one subject per `pod:` key at a holder; the chain carries the key and assertion digests and a read carries a `decision_ref`; the holder can suspend a key until a newer verification; the key records outlive the decision row for a stated retention period (Art. 17(3)(e)) |
| [ADR-0028](ADR-0028-a-member-who-moves-gets-a-new-did-and-takes-the-login.md) | A member who moves to another community gets a new DID (a DID is reused only while it holds a credential not revoked, a spent one is never revived); the joining collector's sync moves the login and keeps the old binding as released history; the read-back lists only the cells the caller collected; a `pod:` key's owner is a subject and its asserting organisation; nothing under the old DID is rewritten |
| [ADR-0029](ADR-0029-the-dataspaces-own-hosts-may-resolve-privately-when-listed.md) | The identity registry admits a private address for a did:web host only when the host is under a listed suffix of the dataspace's own and the address is in a listed private network; both settings or neither, empty by default; link-local, metadata, multicast, reserved and unspecified stay refused for every host. Amended: the same guard and allowance for every did:web fetch (connector and provenance through `ds_auth.address_guard`, the EDC through `DidWebGuardExtension`) |
| [ADR-0030](ADR-0030-the-consumers-organization-travels-beside-the-row-filter.md) | The consumer's organization travels in the per-query verdict as `organizations`, beside `row_filter`; it comes from the `OrganizationCredential`, requested as a DEFAULT DCP scope so EDC stores it on the provider's agreement (a participant without one exchanges nothing, accepted), and is re-checked with the issuer per request, an unknown one being an empty list rather than a `DENY`; a reissue suspends the predecessor after delivery and the holder leaves its retired copies out, reading status uncached; a layer verdict is a statement, and a malformed filter is refused rather than dropped |
| [ADR-0031](ADR-0031-the-control-plane-attributes-a-read.md) | *Proposed.* A data plane may report the keys a response served, the stated purpose, and whether the read was served or refused (with a reason code); the connector resolves the keys to DIDs against its own consent store and records DIDs only, written only when set so an old record keeps its event id; operator views name a read's subjects only when the operator's own organisation lists them (asked of the identity registry under the operator's token) and count the rest; a subject sees the reads that served them, with only themselves in each |

ADR-0007 and ADR-0008 were extracted from prose in the root agent guide; ADR-0009 to
ADR-0011 from comment blocks in `Taskfile.yml` and `.github/workflows/`. Where the rule
has a place that enforces it, it stays there and only the reasoning moves here.
