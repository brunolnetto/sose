"""Customer experience of Subscription SaaS subscriptions, read from persisted records only (#747).

What the domain persists, and therefore all this module reads:

- ``saas_subscription`` entities: ``customer_id``, ``term_start_at`` (immutable
  once seeded) and their ``request_cancel`` / ``withdraw_cancel`` / ``end``
  transitions;
- ``saas_change_request`` entities: ``ordinal``, ``from_plan``, ``to_plan``,
  ``effective_at`` and their ``apply`` / ``cancel`` transitions;
- ``saas_subscription_occurrence`` entities of kind ``plan_change`` (the
  entitlement switch of one applied change) and their ``commit`` transition.

Transitions after ``observed_until`` are not read, and a subscription whose term
starts after it is not observed. No wall clock and no run-time state: the same
store gives the same experiences after a restart. Billing, payment failures,
renewals, product usage, support contacts and individual people are not
persisted by the domain, so nothing here describes them. Nothing here writes to
the store.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of

SUBSCRIPTION, CHANGE, OCCURRENCE = "saas_subscription", "saas_change_request", "saas_subscription_occurrence"
TRANSITION = "entity.state_transition"
REQUEST_CANCEL, WITHDRAW_CANCEL, END = "request_cancel", "withdraw_cancel", "end"
APPLY, CANCEL, COMMIT = "apply", "cancel", "commit"
ACTIVE, CANCELLATION_PENDING, ENDED = "active", "cancellation_pending", "ended"
_HOUR = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class PlanChangeExperience:
    """One plan change: promised instant, when it applied, when its entitlement switched."""

    change_id: str
    subscription_id: str
    ordinal: int
    from_plan: str
    to_plan: str
    effective_at: datetime
    applied_at: datetime | None
    cancelled_at: datetime | None
    provisioned_at: datetime | None

    @property
    def provisioned(self) -> bool:
        return self.applied_at is not None and self.provisioned_at is not None

    @property
    def provisioning_hours(self) -> float | None:
        """Hours from the apply transition to the commit of its entitlement switch."""
        applied, provisioned = self.applied_at, self.provisioned_at
        if applied is None or provisioned is None:
            return None
        return (provisioned - applied) / _HOUR


@dataclass(frozen=True, slots=True)
class SubscriptionExperience:
    """What one subscription's customer account lived through, by the window end.

    ``customer_id`` is the account identity the subscription declares; ``None``
    when it is missing or blank. It names an account, not a person.
    """

    subscription_id: str
    customer_id: str | None
    term_start_at: datetime
    observed_until: datetime
    cancellation_requests: int
    cancellation_withdrawals: int
    ended_at: datetime | None
    plan_changes: tuple[PlanChangeExperience, ...]

    @property
    def state(self) -> str:
        """The lifecycle state at the window end, from the transitions alone."""
        if self.ended_at is not None:
            return ENDED
        return CANCELLATION_PENDING if self.cancellation_requests > self.cancellation_withdrawals else ACTIVE

    @property
    def tenure_days(self) -> float:
        """Days from the term start to the end transition, or to the window end."""
        until = self.observed_until if self.ended_at is None else self.ended_at
        return (until - self.term_start_at) / timedelta(days=1)


def _customer(entity) -> str | None:
    value = entity.attributes.get("customer_id")
    return None if value is None or not str(value).strip() else str(value)


def _at(value) -> datetime:
    return datetime.fromisoformat(str(value))


def _transitions(persistence, end: datetime) -> dict[tuple[str, str], list[tuple[str, datetime]]]:
    """``(entity_type, entity_id) -> [(trigger, occurred_at)]`` by the window end, in time order."""
    found: dict[tuple[str, str], list[tuple[str, datetime]]] = defaultdict(list)
    for event in persistence.events():
        if event.name == TRANSITION and event.entity_type in (SUBSCRIPTION, CHANGE, OCCURRENCE) \
                and event.occurred_at <= end:
            found[(event.entity_type, event.entity_id)].append((event.payload.get("trigger"), event.occurred_at))
    for items in found.values():
        items.sort(key=lambda item: item[1])
    return found


def _first(transitions, trigger: str) -> datetime | None:
    return next((at for name, at in transitions if name == trigger), None)


def _provisioned_at(entities, transitions) -> dict[str, datetime]:
    """Change id -> commit instant of its plan-change occurrence, when committed by the end."""
    committed = {}
    for entity in entities:
        if entity.entity_type == OCCURRENCE and entity.attributes.get("kind") == "plan_change":
            at = _first(transitions.get((OCCURRENCE, entity.id), ()), COMMIT)
            if at is not None:
                committed[str(entity.attributes["change_request_id"])] = at
    return committed


def _changes(entities, transitions) -> dict[str, list[PlanChangeExperience]]:
    provisioned = _provisioned_at(entities, transitions)
    changes: dict[str, list[PlanChangeExperience]] = defaultdict(list)
    for entity in entities:
        if entity.entity_type != CHANGE:
            continue
        own, attributes = transitions.get((CHANGE, entity.id), ()), entity.attributes
        subscription_id = str(attributes["subscription_id"])
        changes[subscription_id].append(PlanChangeExperience(
            change_id=entity.id, subscription_id=subscription_id, ordinal=int(attributes["ordinal"]),
            from_plan=str(attributes["from_plan"]), to_plan=str(attributes["to_plan"]),
            effective_at=_at(attributes["effective_at"]), applied_at=_first(own, APPLY),
            cancelled_at=_first(own, CANCEL), provisioned_at=provisioned.get(entity.id),
        ))
    return changes


def subscription_experiences(persistence, *, observed_until: datetime) -> tuple[SubscriptionExperience, ...]:
    """The experience of every subscription whose term started by ``observed_until``.

    Ordered by term start, then subscription id; plan changes by ordinal.
    """
    persistence = entity_reads_of(persistence)
    entities = persistence.entities()
    transitions = _transitions(persistence, observed_until)
    changes = _changes(entities, transitions)
    experiences = []
    for entity in entities:
        if entity.entity_type != SUBSCRIPTION:
            continue
        start = _at(entity.attributes["term_start_at"])
        if start > observed_until:
            continue
        own = transitions.get((SUBSCRIPTION, entity.id), ())
        triggers = Counter(name for name, _ in own)
        experiences.append(SubscriptionExperience(
            subscription_id=entity.id, customer_id=_customer(entity), term_start_at=start,
            observed_until=observed_until, cancellation_requests=triggers[REQUEST_CANCEL],
            cancellation_withdrawals=triggers[WITHDRAW_CANCEL], ended_at=_first(own, END),
            plan_changes=tuple(sorted(changes.get(entity.id, ()), key=lambda change: change.ordinal)),
        ))
    return tuple(sorted(experiences, key=lambda e: (e.term_start_at, e.subscription_id)))
