"""Who an operator may see named in a read record (rulebook `L-19`, ADR-0031).

A `QueryExecuted` names subjects twice: `authorized_subject_ids`, everyone the
consent admitted, and `served_subject_ids`, the subjects whose rows were in the
response. Shown in full to the holder's operators, an exact list pairs a served
key with a DID whenever a read serves one key — the pairing `D-20` withholds
from a holder. So an operator view shows a subject **only if the operator's own
organisation lists them as a member** in the identity registry's membership
registry, and every other subject as a count.

The lookup is the registry's `GET /memberships/check`, asked **with the
operator's own token** — the same way `GET /prov/my/events` asks `/users/me`
(`ds_auth.person_binding`). So this service needs no credential of its own, the
registry bounds a person's question to their own organisations, and:

- a holder that is the community sees its members: it registered them;
- a holder that is another organisation sees counts: `D-20` holds;
- a caller the registry does not answer — a service token, a seat without
  `identity-registry.membership.read`, an outage, a registry not configured —
  sees counts. Never more than before; the failure is the safe one.

A pseudonymised id (`L-18`) is never looked up, and is a count.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

import httpx
from ds_auth import Principal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import DomainEventORM

from .chain import PSEUDONYM_PREFIX

log = logging.getLogger(__name__)

#: How long one (caller, organisation, subject) answer is reused.
DEFAULT_TTL_SECONDS = 60.0
#: Lookups in flight per request.
_CONCURRENCY = 8


class MembershipLookup:
    """Asks the identity registry, with the caller's token, who is a member."""

    def __init__(
        self,
        base_url: str,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._ttl = ttl_seconds
        self._timeout = timeout_seconds
        self._transport = transport
        self._cache: dict[tuple[str, str, str], tuple[float, bool]] = {}

    async def members(
        self, token: str, caller: str, organisations: Iterable[str], dids: set[str]
    ) -> set[str]:
        """The DIDs in *dids* that any of *organisations* lists as a member."""
        pairs = [(org, did) for org in sorted(set(organisations)) for did in dids]
        if not pairs:
            return set()
        gate = asyncio.Semaphore(_CONCURRENCY)
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=self._timeout, transport=self._transport
        ) as client:

            async def one(org: str, did: str) -> tuple[str, bool]:
                key = (caller, org, did)
                hit = self._cache.get(key)
                if hit is not None and hit[0] > time.monotonic():
                    return did, hit[1]
                async with gate:
                    member = await self._check(client, token, org, did)
                if member is not None and self._ttl > 0:
                    self._cache[key] = (time.monotonic() + self._ttl, member)
                return did, bool(member)

            answers = await asyncio.gather(*(one(org, did) for org, did in pairs))
        return {did for did, member in answers if member}

    async def _check(
        self, client: httpx.AsyncClient, token: str, org: str, did: str
    ) -> bool | None:
        """True / False from the registry; None when it gave no answer."""
        try:
            response = await client.get(
                "/memberships/check",
                params={"user_did": did, "organization": org},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            log.warning("membership lookup unavailable: %s", type(exc).__name__)
            return None
        if response.status_code != 200:
            # 401/403: this caller may not ask about this organisation. Not
            # cached as an answer, and never logged with the subject.
            return None
        try:
            member = response.json().get("member")
        except ValueError:
            return None
        return member if isinstance(member, bool) else None

    def invalidate(self) -> None:
        self._cache.clear()


@dataclass
class Visibility:
    """The subjects one operator request may see named. Resolved once per request."""

    lookup: MembershipLookup | None = None
    token: str | None = None
    caller: str | None = None
    organisations: tuple[str, ...] = ()
    _visible: set[str] = field(default_factory=set)
    _asked: set[str] = field(default_factory=set)

    async def resolve(self, dids: Iterable[str]) -> None:
        """Ask once for every subject this request's response will name."""
        wanted = {
            d
            for d in dids
            if isinstance(d, str)
            and d.startswith("did:")
            and not d.startswith(PSEUDONYM_PREFIX)
        } - self._asked
        self._asked |= wanted
        if not wanted or self.lookup is None or not self.token:
            return
        if not self.organisations or self.caller is None:
            return
        self._visible |= await self.lookup.members(
            self.token, self.caller, self.organisations, wanted
        )

    def shows(self, did: str) -> bool:
        return did in self._visible

    def project(self, values: list | None) -> tuple[list[str] | None, int | None]:
        """``(the visible ids, how many there are in all)``; ``(None, None)`` for none."""
        if values is None:
            return None, None
        return [v for v in values if isinstance(v, str) and self.shows(v)], len(values)


def visibility_for(
    principal: Principal | None, authorization: str | None, lookup
) -> Visibility:
    """A request's `Visibility`: a person's token and organisations, or nothing."""
    if principal is None or principal.is_service or lookup is None:
        return Visibility()
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return Visibility()
    return Visibility(
        lookup=lookup,
        token=token,
        caller=principal.subject,
        organisations=tuple(org.alias for org in principal.organizations),
    )


#: The one person list a graph node carries: a `QueryExecuted` activity's
#: admitted subjects (`event_service`). The served subjects never reach the
#: graph (ADR-0031), only their number.
GRAPH_SUBJECT_LIST = "authorizedSubjectIds"
#: The single subject an activity's metadata names (`subject_id` of its event).
GRAPH_SUBJECT = "subjectId"


async def subject_iris(db: AsyncSession, iris: Iterable[str]) -> set[str]:
    """Which of these node IRIs are a recorded event's `subject_id` — a person.

    The graph makes a subject an Agent node named by their id (consent,
    revocation, key suspension). Organisations are Agents too, so the type alone
    cannot tell them apart; the event record can.
    """
    wanted = {i for i in iris if isinstance(i, str)}
    if not wanted:
        return set()
    rows = await db.execute(
        select(DomainEventORM.subject_id)
        .where(DomainEventORM.subject_id.in_(wanted))
        .distinct()
    )
    return {value for (value,) in rows}


async def project_graph(
    objs: list[dict],
    visibility: Visibility,
    db: AsyncSession | None = None,
) -> list[dict]:
    """Graph nodes and edges as an operator may see them: `/prov/events`'s rule (`L-19`).

    - a read's activity repeats `authorized_subject_ids`: filtered, with
      `authorizedSubjectCount` beside it;
    - an activity's single `subjectId` is named only when visible, and is
      otherwise replaced by `subjectWithheld: true`;
    - an Agent node **named by** a subject's id is left out, with every edge
      that touches it, unless the subject is visible. Its IRI is the id, so no
      projection of the node could keep it and withhold the id.
    """
    nodes = [o for o in objs if isinstance(o.get(GRAPH_SUBJECT_LIST), list)]
    named = [o for o in objs if isinstance(o.get(GRAPH_SUBJECT), str)]
    agents = [o["@id"] for o in objs if "Agent" in str(o.get("@type")) and "@id" in o]
    persons = await subject_iris(db, agents) if db is not None else set()
    await visibility.resolve(
        [d for o in nodes for d in o[GRAPH_SUBJECT_LIST]]
        + [o[GRAPH_SUBJECT] for o in named]
        + sorted(persons)
    )
    for o in nodes:
        shown, o["authorizedSubjectCount"] = visibility.project(o[GRAPH_SUBJECT_LIST])
        if shown:
            o[GRAPH_SUBJECT_LIST] = shown
        else:
            # As `/prov/events` does: no list rather than an empty one.
            del o[GRAPH_SUBJECT_LIST]
    for o in named:
        if not visibility.shows(o[GRAPH_SUBJECT]):
            del o[GRAPH_SUBJECT]
            o["subjectWithheld"] = True
    hidden = {iri for iri in persons if not visibility.shows(iri)}
    if not hidden:
        return objs
    return [
        o
        for o in objs
        if o.get("@id") not in hidden
        and o.get("ds:source") not in hidden
        and o.get("ds:target") not in hidden
    ]
