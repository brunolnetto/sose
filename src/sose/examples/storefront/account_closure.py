"""Opt-in closure of the customer accounts of workload mode (#1061).

With ``AccountPopulation.closure_probability`` set, a returning visit that signs
in to a registered account draws ``account_closure`` (keyed by its workload
index) and, below the probability, **closes** the account at its first step,
before its session starts:

- only when nothing of the account is still open: no other session of it that
  has not ended, no order of it outside ``cancelled``, ``returned`` and
  ``closed``, and no return (or return line) of those orders not yet
  ``received``. Otherwise the account stays open and the visit signs in as
  usual. So every fact of the account's orders and returns happens at or before
  the closure, and a return in course prevents it;
- the account moves to ``closed`` and its last revision ``end``\\ s at the same
  instant; no revision follows;
- the closing visit, and every later visit that picks the account, continues as
  a guest: no session, order or campaign contact names a closed account after
  its closure. Earlier orders, returns and contacts keep their ``account_id``.
  With ``closed_account_visits`` ``"leave"`` such a visit instead records the
  account as its session's ``closed_account_id`` and leaves at its first step:
  its session ends with no cart, checkout or order.

Checking what is open reads the run's records once (an O(state) scan, like the
boundary scans of #1042), only for a visit whose draw falls below the
probability. Closing is two idempotent transitions, the account first: a visit
that finds a closed account with an effective last revision ends it, so a
restarted or recovered run equals a continuous one.
"""

from __future__ import annotations

from datetime import datetime

from .contact_chart import CONTACT
from .foundation import CHECKOUT, ORDER, SESSION
from .return_chart import RETURN, RETURN_LINE

# The session attribute of a visit that picked a closed account and left (``"leave"``).
LEAVES_CLOSED = "closed_account_id"
ENDED_ORDER_STATES = frozenset({"cancelled", "returned", "closed"})
_RETURN_TYPES = (RETURN, RETURN_LINE)


def has_open_activity(reads, account: str, own_session: str) -> bool:
    """Whether ``account`` has a session (not ``own_session``), an order or a return still open."""
    orders: set[str] = set()
    returning: set[str] = set()
    for entity in reads.entities():
        kind, attributes = entity.entity_type, entity.attributes
        if kind in _RETURN_TYPES:
            if entity.state != "received":
                returning.add(attributes["order_id"])
        elif attributes.get("account_id") != account:
            continue
        elif kind == SESSION and entity.id != own_session and entity.state != "ended":
            return True
        elif kind == ORDER:
            if entity.state not in ENDED_ORDER_STATES:
                return True
            orders.add(entity.id)
    return not orders.isdisjoint(returning)


_STARTED_AT = {SESSION: "started_at", ORDER: "placed_at"}


def _start(entity) -> datetime:
    """When a session started, an order was placed or a campaign contact was recorded."""
    if entity.entity_type == CONTACT:
        return entity.created_at
    return datetime.fromisoformat(entity.attributes[_STARTED_AT[entity.entity_type]])


def _started_after(reads, closed: dict[str, datetime]) -> tuple[list[str], dict[str, str]]:
    """SF-13 problems of sessions, orders and contacts, and the account of each order and return of a closed account."""
    problems: list[str] = []
    owner: dict[str, str] = {}
    returns: dict[str, str] = {}
    for entity in reads.entities():
        account = entity.attributes.get("account_id")
        if entity.entity_type in _RETURN_TYPES:
            returns[entity.id] = entity.attributes["order_id"]
        elif entity.entity_type in (SESSION, ORDER, CONTACT) and account in closed:
            if _start(entity) >= closed[account]:
                problems.append(f"SF-13 {entity.entity_type} {entity.id} starts after account {account} closed")
            if entity.entity_type == ORDER:
                owner[entity.id] = account
    owner.update({record: owner[order] for record, order in returns.items() if order in owner})
    return problems, owner


def _purchases_of_leaving_visits(reads) -> list[str]:
    """SF-13 with ``"leave"``: a visit that picked a closed account opened no checkout and placed no order."""
    leaving = {entity.id: entity.attributes[LEAVES_CLOSED] for entity in reads.entities()
               if entity.entity_type == SESSION and LEAVES_CLOSED in entity.attributes}
    return [f"SF-13 {entity.entity_type} {entity.id} of a visit that picked closed account "
            f"{leaving[entity.attributes['session_id']]}"
            for entity in reads.entities()
            if entity.entity_type in (CHECKOUT, ORDER) and entity.attributes.get("session_id") in leaving]


def closure_violations(reads, closed: dict[str, datetime]) -> list[str]:
    """SF-13: no session, order or contact of a closed account starts at or after its closure, nothing of its orders acts after it."""
    if not closed:
        return []
    problems, owner = _started_after(reads, closed)
    problems.extend(_purchases_of_leaving_visits(reads))
    for event in reads.events():
        account = owner.get(event.entity_id) if event.name == "entity.state_transition" else None
        if account is not None and event.occurred_at > closed[account]:
            problems.append(f"SF-13 {event.entity_type} {event.entity_id} acts after account {account} closed")
    return problems
