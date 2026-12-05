# ADR-0031 — The control plane attributes a read, and only the community and the subject see whom it served

**Date:** 2026-12-04
**Status:** proposed
**Refines:** the query audit (`POST /internal/audit/query`, `QueryExecuted`) and the
operator views of provenance. The rules it records the reasons for are `L-3`, `L-11`,
`L-12`, `L-18` and `L-19`; it does not change `D-20`,
[ADR-0021](ADR-0021-an-organisation-lists-its-own-members-decisions.md) or
[ADR-0022](ADR-0022-a-holder-reads-the-keys-it-serves.md).

## Context

A provider's audit of dataspace reads could not answer two questions.

1. **Whose data did a granted read actually return?** A data plane reported
   `authorized_subject_ids`: the only DIDs it holds are the row filter's `subject_dids`,
   which are *everyone the consent admits*. When a read returned the rows of some of them
   (a page, a narrower query, a key with no rows), the record still named all of them. A
   community accounting to its members could not say "your data was in this read", and a
   member could not see it either.
2. **Was the read refused, and why?** The audit call had no outcome and no reason. A refusal
   could only be reported as `row_count: 0`, which the access log stored as a granted read
   that returned nothing.

**Exactness creates the linkage, whichever component computes it.** The holder's data plane
knows which keys it served in each read. If the holder's operators can also read an exact
per-read subject list, then any read that serves one key pairs that key with one DID. That
pairing is the knowledge `D-20` and ADR-0022 withhold from a holder that is not the
community. The route decides which **component** learns the pairing. Who may read the
result decides which **organisation** learns it.

The EDC version ds pins has no per-request hook in the data plane where this could be
decided: the `checkAccess` hook is dead at the pinned tag and removed on `main`. Per-read
facts therefore come from the data plane, on ds's own `/internal/*` routes, which are not
part of DSP.

## Decision

### The data plane reports keys; the connector attributes

`POST /internal/audit/query` takes four optional fields:

- `served_keys`: the typed keys of the rows **in this response**. Attribution is per page.
- `purpose`: the purpose the consumer stated. It is required with `served_keys`.
- `outcome`: `served` or `refused`.
- `reason`: a code matching `^[a-z][a-z0-9_.:-]{0,63}$`, allowed only with `refused`.

A refusal carries no rows, keys or subjects. Any inconsistent combination answers `422`.

The connector re-runs the grant lookup the authorization used: the same dataset, consumer
and purpose, consent required, and the same admitted wildcard offers. It keeps the subjects
whose keys intersect the served keys, and narrows them by the data plane's own list if one
was sent. It records **DIDs only**, as `served_subject_ids`. A served key that no current
grant carries is counted (`unattributed_key_count`) and never named. That happens when a
withdrawal races the read, or when a data plane serves a key it was not given.

No key is stored, logged or traced. The route still answers `{"status": "accepted"}`, so it
is not an oracle. The authorize response is unchanged.

### What is recorded

`QueryExecuted` gains `outcome`, `reason`, `purpose`, `served_subject_ids` and
`unattributed_key_count`, **written only when set**. An event that states none of them
serialises, and so is identified, exactly as before: its derived event id is pinned by
value in the tests. A retried event from an old connector is therefore still recognised as
a duplicate.

`authorized_subject_ids` keeps its meaning: whom the consent admitted, as the data plane
reported. `served_subject_ids` joins the person-id lists (`L-18`). It is hash-chained as a
pseudonym and pseudonymised by retention, both in the payload and in `access_log`.

Migration `0005` adds nullable `access_log` columns: `event_id`, `outcome`, `reason`,
`purpose` and `served_subject_ids`. It does no backfill. In addition:

- `GET /audit/log` filters on `outcome`;
- the summary counts `refused_queries`;
- the graph's activity node carries the **number** of served subjects, never their ids.

### Who sees whom

An operator view names a subject only when the operator's **own organisation** lists that
subject as a member. Every other subject is shown as a count. This applies to both
`served_subject_ids` and `authorized_subject_ids`, and to records written before this
decision. The operator views are `GET /prov/events`, `GET /audit/log`, the activity and
lineage routes, and the portal pages built on them.

Provenance asks the identity registry `GET /memberships/check` under the operator's own
bearer token, the precedent `IdentityRegistryLoginBinding` set. The registry bounds a person
to their own organisations, so provenance needs neither a credential nor a membership list
of its own.

The following callers see counts:

- a service token;
- a seat the registry does not answer;
- a caller during a registry outage;
- a caller asking about a retention pseudonym.

That is the safe failure in each case. `GET /audit/log?subject_id=` answers only for a
subject the caller may see named. Otherwise it would be the pairing oracle the projection
withholds.

**The single `subject_id` follows the same rule** (extension approved by the maintainer,
2026-12-04). The same person also appears alone — the `subject_id` of a consent, a
revocation, a query, of any event type — and in three places an operator reads:

- `GET /prov/events` names it only when visible, and otherwise carries
  `ds:subjectWithheld: true` in its place; `GET /prov/events?subject_id=` answers `[]` for a
  subject the caller may not see named.
- An activity's `subjectId` in the graph is withheld the same way (`subjectWithheld`).
- The graph makes a subject an **Agent node named by their id**. Its IRI is the id, so no
  projection could keep the node and withhold the id: for an operator who may not see the
  subject, the node and every edge touching it are left out of `/prov/agents`, the activity
  and entity routes and `/prov/lineage`. Asked for directly — `/prov/agents/{id}` or as a
  lineage root — it answers `404`, as an IRI never recorded does. A node is a subject's
  when some recorded event's `subject_id` is its IRI; organisations are Agents too and stay.

`user_did` (the person acting for a consumer) and `acted_by` (who decided, by opaque realm
`sub`) are not subjects of the data and are unchanged, as in `L-18` — **except** where
`user_did` *is* one of the event's subjects. A per-subject read names its subject as the
actor too (both data planes send `user_id = subject_id`, and the connector falls back to
the subject), so `GET /prov/events` withholds `user_did` as it withholds that subject, with
`ds:userWithheld: true` in its place; otherwise withholding `subject_id` would be undone by
the next field. In the graph the actor's Agent node is the subject's node, already left out.

The subject sees, in `GET /prov/my/events`, a read whose served subjects include them (or
their pseudonym). The read is projected with **only themselves** in it, without the
admitted list, the row count or the unattributed count. A read that merely admitted them,
and a refused read, do not appear.

### The reference data plane

`services/dataset-api-mock` sends the keys of the returned page for `subject_key_match`, the
stated purpose and `outcome`. It reports refusals best-effort, relaying ds's reason. A
refusal is a `403` whether or not its report lands.

## Consequences

- **Backward compatible in every order.** A data plane that sends none of the fields is
  recorded as before, with the same event id. An old connector ignores the fields. Old
  provenance drops them. New provenance with an old connector leaves the new columns `NULL`.
  The other data plane, `dataset-api`, needs no change; an optional, additive change would give it
  exact attribution on its own reads.
- **One visible change.** The operator of a holder that is not the community stops seeing
  foreign DIDs in `authorized_subject_ids`, and sees counts instead. This was a partial
  leak: a one-member consent already paired that member with the keys served.
- **Residual exposure, stated.** `row_count` and the served-subject count stay in operator
  views. On a single-member read they tell the holder how many rows that member had, and
  that one person stands behind the keys served. The holder holds those rows and keys
  already. The subject view drops `row_count`.
- A dual-role person whom the holder's own organisation also lists is visible to it.
  That organisation registered them itself.
- A community whose data another organisation holds still cannot see reads at that holder.
  That would need a collector-scoped read across participants, on the ADR-0021 pattern.
  It is left to a later decision.
- Membership answers are cached per operator, organisation and subject for 60 seconds
  (approved as is). A revoked membership can therefore stay visible for up to a minute.
- A holder that is not the community no longer sees **who** consented at it, in events or in
  the graph — only that a consent, a revocation or a read happened, by which collector, for
  which offer. That is `D-20` and ADR-0022 applied to provenance: the holder serves the keys
  and never learns whose they are. A page of `/prov/agents` can hold fewer than `limit`
  nodes when subjects are left out of it.

## Alternatives rejected

- **The pairing in the authorize response** (`keyed_subjects: [{did, keys}]`), with the data
  plane reporting the served subjects. This hands the key-to-DID pairing to the holder's data
  plane on every decision, and so to its caches and logs outside ds. It would need an
  amendment to `D-20` and ADR-0022.
- **Attribution without the visibility rule.** The holder's operators would read exact
  per-read DIDs. Together with the keys their own data plane served, that is the pairing.
- **A namespace test** (a DID inside this participant's `did:web` host counts as a member).
  Provenance has no participant setting to compare against. The test is wrong for a
  dual-role person (`D-22b`), and a lookup is exact.
- **Annotating visibility at write time.** This would change the payload of every new event,
  and leave every old record unfiltered.
- **Recording at authorize time.** The connector cannot know the served subset then.
- **Sending the keys to provenance.** Keys are personal data, and `L-3` admits none.
