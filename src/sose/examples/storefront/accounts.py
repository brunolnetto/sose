"""Opt-in customer accounts of workload mode (#1021).

With ``StorefrontConfig.accounts`` set, a visit may sign in to one account of a
configured population before its session starts. Without it nothing here runs,
so canonical runs and visit-only workload runs are unchanged.

- A visit is linked with ``link_probability`` to the account drawn uniformly
  among ``size``; an account can therefore return and buy again. The session and
  the orders it places carry the ``account_id``.
- The first linked visit **registers** the account, at the visit's first step,
  before its session starts: no order of the account can predate its creation.
  The account's birth year (possibly missing: ``None``, never 0) is drawn then
  and never changes.
- Region and segment live in ``storefront_account_revision`` records. The first
  revision takes effect at the registration; a later visit of the account may
  change its region or its segment, which creates the next revision: it
  ``take_effect``\\ s at the visit's first step, and its predecessor is
  ``supersede``\\ d at the same instant. At most one revision of an account takes
  effect at one instant, so versions never have zero length.
- With the opt-in closure (#1061, ``account_closure.py``), a returning visit may
  close its account instead: the last revision ends, and the visit and every
  later one that picks the account continue as guests.
- With the opt-in checkout change (#1061), an order placed by a signed-in visit
  may change the account's region or segment at its placement: the next
  revision takes effect at the order's ``placed_at`` and supersedes the current
  one at the same instant (cause ``checkout_region_change`` or
  ``checkout_segment_change``), unless a revision already took effect then. The
  order belongs to the new version (the tie rule).

Draws are keyed, never sequential: a visit's draws by its workload index
(``sose.workload.arrivals.draw``), an account's by its number on stream
:data:`STREAM`. Every step is idempotent (a command runs at most once per
target and event), and a visit that crashed after beginning a revision resumes
it, so a restarted run equals a continuous one.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from itertools import accumulate

from sose.core.entity_reads import entity_reads_of
from sose.core.randomness import CounterRandomSource
from sose.workload.arrivals import draw

from .account_chart import ACCOUNT, ACCOUNT_REVISION
from .account_closure import closure_violations, has_open_activity
from .config import AccountPopulation
from .entities import StorefrontAccount, StorefrontAccountRevision
from .foundation import (
    CART,
    NAMESPACE,
    ORDER,
    SESSION,
    act,
    cart_id,
    entity_id,
    require,
    save_new,
    session_id,
)

STREAM = "storefront.accounts"
REGISTRATION = "registration"


def account_id(owner_id: str, stream: str, number: int) -> str:
    return entity_id(ACCOUNT, owner_id, stream, number)


def revision_id(account: str, revision: int) -> str:
    return entity_id(ACCOUNT_REVISION, account, revision)


def choose(u: float, weights: dict[str, float], exclude: str | None = None) -> str | None:
    """The label ``u`` selects among the positive weights, ``None`` when there is none."""
    labels = sorted(label for label, weight in weights.items() if weight > 0 and label != exclude)
    if not labels:
        return None
    cumulative = list(accumulate(weights[label] for label in labels))
    return labels[min(bisect_right(cumulative, u * cumulative[-1]), len(labels) - 1)]


class _Draws:
    """Keyed draws of the visits (by workload index) and of the accounts (by number)."""

    def __init__(self, run) -> None:
        self.run = run
        self.source = CounterRandomSource(root_seed=run.spec.seed)

    def visit(self, index: int, mechanism: str) -> float:
        return draw(self.run.spec, domain=self.run.domain, index=index, mechanism=mechanism)

    def account(self, number: int, mechanism: str) -> float:
        return self.source.uniform(stream=STREAM, entity_id=(ACCOUNT, self.run.spec.stream, number),
                                   mechanism=mechanism)


def _birth_year(draws: _Draws, accounts: AccountPopulation, number: int) -> int | None:
    if draws.account(number, "birth_year_missing") < accounts.birth_year_missing_probability:
        return None
    low, high = accounts.birth_years
    return min(low + int(draws.account(number, "birth_year") * (high - low + 1)), high)


class _Visit:
    """The account steps of one visit, before its session starts."""

    def __init__(self, persistence, engine, accounts: AccountPopulation, draws: _Draws, case) -> None:
        self.persistence, self.engine, self.accounts, self.draws = persistence, engine, accounts, draws
        self.visit, self.index = case.id, int(case.attributes["workload_index"])
        self.session = session_id(case.id)

    def _revision(self, account: str, revision: int, profile: dict[str, str], cause: str):
        return self.engine.context.entities.create(
            StorefrontAccountRevision, key=(NAMESPACE, account, revision), state="pending", attributes={
                "account_id": account, "revision": revision, "region": profile["region"],
                "segment": profile["segment"], "cause": cause, "visit_id": self.visit})

    def _take_effect(self, revision: int, account: str) -> None:
        act(self.engine, require(self.persistence, ACCOUNT_REVISION, revision_id(account, revision)),
            "take_effect", session=self.session, step=0)
        if revision > 1:
            act(self.engine, require(self.persistence, ACCOUNT_REVISION, revision_id(account, revision - 1)),
                "supersede", session=self.session, step=0)

    def register(self, number: int, account: str) -> None:
        owner, stream = self.engine.owner_id, self.draws.run.spec.stream
        created = self.engine.context.entities.create(
            StorefrontAccount, key=(NAMESPACE, owner, stream, number), state="pending", attributes={
                "account_number": number, "birth_year": _birth_year(self.draws, self.accounts, number)})
        profile = {"region": choose(self.draws.account(number, "region"), self.accounts.regions),
                   "segment": choose(self.draws.account(number, "segment"), self.accounts.segments)}
        save_new(self.persistence, owner, created, self._revision(account, 1, profile, REGISTRATION))
        act(self.engine, require(self.persistence, ACCOUNT, account), "register", session=self.session, step=0)
        self._take_effect(1, account)

    def _changed(self, latest, mechanism: str, probability: float) -> tuple[str, str] | None:
        """The dimension and value this visit changes, or ``None``."""
        if self.draws.visit(self.index, mechanism) >= probability:
            return None
        region = self.draws.visit(self.index, f"{mechanism}_kind") < self.accounts.region_change_share
        dimension = "region" if region else "segment"
        weights = self.accounts.regions if region else self.accounts.segments
        value = choose(self.draws.visit(self.index, f"{mechanism}_value"), weights,
                       exclude=latest.attributes[dimension])
        return None if value is None else (dimension, value)

    def _append(self, account: str, revision: int, latest, change: tuple[str, str], cause: str) -> None:
        """Begin revision ``revision + 1`` with ``change`` applied to ``latest``, now."""
        dimension, value = change
        profile = {"region": latest.attributes["region"], "segment": latest.attributes["segment"],
                   dimension: value}
        save_new(self.persistence, self.engine.owner_id,
                 self._revision(account, revision + 1, profile, f"{cause}{dimension}_change"))
        self._take_effect(revision + 1, account)

    def revise(self, account: str) -> None:
        reads = entity_reads_of(self.persistence)
        revision = latest_revision(reads, account)
        latest = require(reads, ACCOUNT_REVISION, revision_id(account, revision))
        if latest.attributes["visit_id"] == self.visit:  # resume what this visit began
            self._take_effect(revision, account)
            return
        if latest.created_at >= self.engine.context.clock.now:  # one revision per instant
            return
        change = self._changed(latest, "profile_change", self.accounts.change_probability)
        if change is not None:
            self._append(account, revision, latest, change, "")

    def revise_at_checkout(self, account: str) -> None:
        """Change the account's profile at the placement of this visit's order, now (idempotent)."""
        reads = entity_reads_of(self.persistence)
        revision = latest_revision(reads, account)
        latest = require(reads, ACCOUNT_REVISION, revision_id(account, revision))
        now = self.engine.context.clock.now
        if latest.attributes["visit_id"] == self.visit and latest.created_at == now:  # resume it
            self._take_effect(revision, account)
            return
        if latest.created_at >= now:  # one revision per instant
            return
        change = self._changed(latest, "checkout_change", self.accounts.checkout_change_probability)
        if change is not None:
            self._append(account, revision, latest, change, "checkout_")

    def close(self, account: str) -> bool:
        """Close the account now if this visit draws its closure and nothing of it is open."""
        probability = self.accounts.closure_probability
        if probability is None or self.draws.visit(self.index, "account_closure") >= probability:
            return False
        reads = entity_reads_of(self.persistence)
        if has_open_activity(reads, account, self.session):
            return False
        act(self.engine, require(reads, ACCOUNT, account), "close", session=self.session, step=0)
        self.end_history(account)
        return True

    def end_history(self, account: str) -> None:
        """End the last revision of a closed account (resumes a closure that crashed)."""
        reads = entity_reads_of(self.persistence)
        latest = require(reads, ACCOUNT_REVISION, revision_id(account, latest_revision(reads, account)))
        if latest.state == "effective":
            act(self.engine, latest, "end", session=self.session, step=0)


def latest_revision(reads, account: str) -> int:
    """The number of an account's latest revision (a registered account has one)."""
    revision = 1
    while reads.entity(ACCOUNT_REVISION, revision_id(account, revision + 1)) is not None:
        revision += 1
    return revision


def link_account(persistence, engine, accounts: AccountPopulation | None, run, case) -> tuple[str | None, str | None]:
    """Sign the visit in to its account, registering, revising or closing it.

    Returns the account the visit is signed in to (``None`` for a guest) and the
    closed account it picked (closed now or earlier), or ``None``.
    """
    if accounts is None:
        return None, None
    draws = _Draws(run)
    index = int(case.attributes["workload_index"])
    if draws.visit(index, "account_link") >= accounts.link_probability:
        return None, None
    number = min(int(draws.visit(index, "account_pick") * accounts.size), accounts.size - 1)
    account = account_id(engine.owner_id, run.spec.stream, number)
    visit = _Visit(persistence, engine, accounts, draws, case)
    stored = entity_reads_of(persistence).entity(ACCOUNT, account)
    if stored is None or stored.state == "pending":
        visit.register(number, account)
    elif stored.state == "closed":  # a closed account signs no visit in
        visit.end_history(account)
        return None, account
    elif visit.close(account):
        return None, account
    else:
        visit.revise(account)
    return account, None


def revise_at_checkout(persistence, engine, accounts: AccountPopulation | None, run, case) -> None:
    """With ``checkout_change_probability``, the order the visit placed now may change its account."""
    if accounts is None or accounts.checkout_change_probability is None:
        return
    reads = entity_reads_of(persistence)
    session = require(reads, SESSION, session_id(case.id))
    account, cart = session.attributes.get("account_id"), reads.entity(CART, cart_id(session.id))
    order = None if account is None or cart is None else cart.attributes["order_id"]
    # A visit departs in the step that places its order (or in its recovery, at the same instant),
    # so an order on the cart of a visit still shopping was placed now.
    if order is not None:
        _Visit(persistence, engine, accounts, _Draws(run), case).revise_at_checkout(account)


def _transition_times(reads) -> dict[tuple[str, str], object]:
    return {(event.entity_id, event.payload.get("trigger")): event.occurred_at for event in reads.events()
            if event.name == "entity.state_transition" and event.entity_type in (ACCOUNT, ACCOUNT_REVISION)}


def _order_problems(reads, order) -> list[str]:
    account = reads.entity(ACCOUNT, order.attributes["account_id"])
    session = reads.entity(SESSION, order.attributes["session_id"])
    if account is None or account.state not in {"registered", "closed"}:
        return [f"SF-07 order {order.id} names an unregistered account"]
    problems = []
    if datetime.fromisoformat(order.attributes["placed_at"]) < account.created_at:
        problems.append(f"SF-07 order {order.id} predates its account")
    if session.attributes.get("account_id") != account.id:
        problems.append(f"SF-07 order {order.id} and its session name different accounts")
    return problems


def _history_problems(account: str, revisions: dict[int, object], times: dict) -> list[str]:
    last = len(revisions)
    if sorted(revisions) != list(range(1, last + 1)):
        return [f"SF-08 account {account} has revisions {sorted(revisions)}"]
    starts = [times.get((revisions[n].id, "take_effect")) for n in range(1, last + 1)]
    ends = [times.get((revisions[n].id, "supersede")) for n in range(1, last)]
    if starts[0] != times.get((account, "register")) or ends != starts[1:] or None in starts:
        return [f"SF-08 account {account} has a gap or an overlap between its revisions"]
    return _last_problems(account, revisions[last], starts, times)


def _last_problems(account: str, last, starts: list, times: dict) -> list[str]:
    """The last revision is effective, or ended at the closure after it took effect."""
    closed = times.get((account, "close"))
    if last.state != ("effective" if closed is None else "ended") or len(set(starts)) != len(starts):
        return [f"SF-08 account {account} has no single effective revision per instant"]
    if closed is not None and not times.get((last.id, "end")) == closed > starts[-1]:
        return [f"SF-08 account {account} did not end its last revision at its closure"]
    return []


def account_violations(persistence) -> list[str]:
    """SF-07 (linked orders), SF-08 (revision history) and SF-13 (closure) of the opt-in accounts."""
    reads = entity_reads_of(persistence)
    histories: dict[str, dict[int, object]] = {}
    problems: list[str] = []
    for entity in reads.entities():
        if entity.entity_type == ACCOUNT_REVISION:
            histories.setdefault(entity.attributes["account_id"], {})[entity.attributes["revision"]] = entity
        elif entity.entity_type == ORDER and "account_id" in entity.attributes:
            problems.extend(_order_problems(reads, entity))
    times = _transition_times(reads) if histories else {}
    for account, revisions in sorted(histories.items()):
        problems.extend(_history_problems(account, revisions, times))
    closed = {entity: at for (entity, trigger), at in times.items() if trigger == "close"}
    return problems + closure_violations(reads, closed)
