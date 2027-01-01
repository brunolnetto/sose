"""Typed Sales Pipeline entities and their attribute schema (#732).

Each class is a ``sose.domain.entity.Entity`` with a fixed ``entity_type``. Stored
attributes are configured values (keys, references, amounts) and the facts that a
transition records; derived values (whether an account is a customer, the
discount of a contract, stage durations) are never stored. Adapters other than
memory return plain ``Entity`` objects, so ``validate_entity`` checks by
``entity_type``.

Accounts, reps and quotas have no lifecycle and keep an empty ``state``. A
subscription event (#963, opt-in) is saved ``pending`` and then recorded (``record``) by its
one-step chart (#1034); its attributes are immutable once saved. A quota is
an exogenous input (``source = "exogenous"``): the simulation never writes it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from . import vocabulary as v
from .statecharts import ContractChart, LeadChart, OpportunityChart, SubscriptionEventChart

Check = Callable[[object], bool]


class SalesEntityError(ValueError):
    """A Sales Pipeline entity has an unknown type or a bad attribute."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _optional_text(value: object) -> bool:
    return value is None or _text(value)


def _marketing_lead(value: object) -> bool:
    """Absent, or the bridged marketing lead with its owner and provenance (#962)."""
    return value is None or (isinstance(value, dict) and set(value) == set(MARKETING_LEAD_KEYS)
                             and all(_text(item) for item in value.values()))


def _texts(value: object) -> bool:
    return isinstance(value, list) and all(_text(item) for item in value)


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def _instant(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _one_of(values: tuple[str, ...]) -> Check:
    return lambda value: value in values


def _revisions(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(item, list) and len(item) == 3 and _instant(item[0])
        and _positive(item[1]) and _instant(item[2])
        for item in value
    )


MARKETING_LEAD_KEYS = ("lead_id", "owner", "provenance")
_PIPELINE: Mapping[str, Check] = {"pipeline_id": _text}
SCHEMAS: Mapping[str, Mapping[str, Check]] = {
    v.ACCOUNT: {**_PIPELINE, "key": _text},
    v.REP: {**_PIPELINE, "key": _text, "capacity": _positive},
    v.QUOTA: {**_PIPELINE, "rep_id": _text, "period_start": _instant, "period_end": _instant,
              "amount_minor": _positive, "currency": _text,
              "source": _one_of(("exogenous",))},
    v.LEAD: {**_PIPELINE, "ordinal": _count, "account_id": _text, "rep_id": _text,
             "marketing_lead": _marketing_lead},
    v.OPPORTUNITY: {**_PIPELINE, "ordinal": _count, "kind": _one_of(v.OPPORTUNITY_KINDS),
                    "account_id": _text, "rep_id": _text, "lead_id": _optional_text,
                    "currency": _text, "amount_minor": _positive,
                    "expected_close_at": _instant, "revisions": _revisions},
    v.CONTRACT: {**_PIPELINE, "opportunity_id": _text, "account_id": _text, "currency": _text,
                 "list_amount_minor": _positive, "contract_amount_minor": _positive,
                 "term_months": _positive},
    v.SUBSCRIPTION_EVENT: {**_PIPELINE, "account_id": _text, "sequence": _count,
                           "kind": _one_of(v.SUBSCRIPTION_KINDS), "mrr_minor_numerator": _count,
                           "mrr_minor_denominator": _positive, "currency": _text,
                           "contract_ids": _texts, "owner": _text,
                           "provenance": _text},
}
# Attributes a transition records, and the state from which each must be present.
RECORDED: Mapping[str, Mapping[str, tuple[Check, frozenset[str]]]] = {
    v.LEAD: {
        "opportunity_id": (_text, frozenset({"converted"})),
        "disqualification_reason": (_one_of(v.DISQUALIFICATION_REASONS),
                                    frozenset({"disqualified"})),
    },
    v.OPPORTUNITY: {
        "contract_id": (_text, frozenset({v.WON})),
        "loss_reason": (_one_of(v.LOSS_REASONS), frozenset({v.LOST})),
    },
}
STATES: Mapping[str, tuple[str, ...]] = {
    v.ACCOUNT: ("",), v.REP: ("",), v.QUOTA: ("",),
    v.SUBSCRIPTION_EVENT: v.SUBSCRIPTION_EVENT_STATES,
    v.LEAD: v.LEAD_STATES, v.OPPORTUNITY: v.OPPORTUNITY_STATES, v.CONTRACT: v.CONTRACT_STATES,
}
INITIAL_STATES: Mapping[str, str] = {
    v.ACCOUNT: "", v.REP: "", v.QUOTA: "", v.SUBSCRIPTION_EVENT: v.SUBSCRIPTION_EVENT_STATES[0],
    v.LEAD: "new", v.OPPORTUNITY: "qualification", v.CONTRACT: "drafted",
}


@dataclass(slots=True)
class SalesAccount(Entity):
    entity_type: str = v.ACCOUNT


@dataclass(slots=True)
class SalesRep(Entity):
    entity_type: str = v.REP


@dataclass(slots=True)
class SalesQuota(Entity):
    entity_type: str = v.QUOTA


@dataclass(slots=True)
class SalesLead(Entity):
    entity_type: str = v.LEAD


@dataclass(slots=True)
class SalesOpportunity(Entity):
    entity_type: str = v.OPPORTUNITY


@dataclass(slots=True)
class SalesContract(Entity):
    entity_type: str = v.CONTRACT


@dataclass(slots=True)
class SalesSubscriptionEvent(Entity):
    entity_type: str = v.SUBSCRIPTION_EVENT


ENTITY_CLASSES: Mapping[str, type[Entity]] = {
    v.ACCOUNT: SalesAccount, v.REP: SalesRep, v.QUOTA: SalesQuota,
    v.SUBSCRIPTION_EVENT: SalesSubscriptionEvent,
    v.LEAD: SalesLead, v.OPPORTUNITY: SalesOpportunity, v.CONTRACT: SalesContract,
}
CHARTS = {v.LEAD: LeadChart, v.OPPORTUNITY: OpportunityChart, v.CONTRACT: ContractChart}
ENTITY_TYPES = tuple(EntityType(name, CHARTS[name]) for name in v.LIFECYCLE_TYPES)
# Registered only when the opt-in subscription lifecycle is configured (#1034).
SUBSCRIPTION_ENTITY_TYPE = EntityType(v.SUBSCRIPTION_EVENT, SubscriptionEventChart)


def build_registry(*, subscriptions: bool = False) -> DomainRegistry:
    """The chart registry of the three lifecycle entity types, and of subscription events."""
    registry = DomainRegistry()
    for entity_type in (*ENTITY_TYPES, *((SUBSCRIPTION_ENTITY_TYPE,) if subscriptions else ())):
        registry.register(entity_type)
    return registry


def validate_entity(entity: Entity) -> Entity:
    """Check the type, state and attributes of a Sales entity; return it unchanged."""
    schema = SCHEMAS.get(entity.entity_type)
    if schema is None:
        raise SalesEntityError(f"{entity.entity_type!r} is not a Sales Pipeline entity type")
    if entity.state not in STATES[entity.entity_type]:
        raise SalesEntityError(f"{entity.entity_type} {entity.id} has state {entity.state!r}")
    bad = sorted(name for name, check in schema.items()
                 if not check(entity.attributes.get(name)))
    if bad:
        raise SalesEntityError(f"{entity.entity_type} {entity.id} has bad attributes {bad}")
    for name, (check, states) in RECORDED.get(entity.entity_type, {}).items():
        present = name in entity.attributes
        if present != (entity.state in states) or (present and not check(entity.attributes[name])):
            raise SalesEntityError(f"{entity.entity_type} {entity.id} records {name} wrongly")
    return entity


def new_entity(entity_type: str, entity_id: str, attributes: dict[str, object],
               at: datetime) -> Entity:
    """A validated entity in its initial state, created at logical time ``at``."""
    entity = ENTITY_CLASSES[entity_type](
        id=entity_id, state=INITIAL_STATES[entity_type], attributes=attributes,
        created_at=at, updated_at=at,
    )
    return validate_entity(entity)
