"""Order to Cash source adapters for the posting contract, wired by composition (#869).

O2C persists ``amount`` and ``currency`` on its ``sales_order`` and ``receivable``
entities, but no accounting period. The period of a posting is therefore never
read from O2C, from wall-clock time or from logical time: a :data:`PeriodSource`
supplied by the composition names the Record to Report (R2R) ``accounting_period``
entity that governs the O2C entity, and the effect takes that entity's ``period``
label. :func:`settlement_journal_period` is the Trading Company source: the order's
durable settlement binding names its R2R journal, and the journal names its period.

:func:`o2c_source` turns one committed O2C ``entity.state_transition`` event into a
:class:`~sose.accounting.effects.SourceEffect` when the event is one the chart may
map (``sales_order``/``invoice`` and ``receivable``/``collect``, ADR-0017).
:func:`record_o2c_postings` records the entries of those events through
:meth:`~sose.accounting.durable.DurablePostingLedger.record_in` with an
:class:`~sose.accounting.r2r.R2RPeriodGate`, inside the unit of work that holds the
transition. :class:`O2CPostingPersistence` does that for every transaction of a
persistence, so a composition opts in by handing its runtimes the wrapped store.

O2C records no refund or adjustment event, so no adapter exists for one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sose.accounting.chart import AccountingContractError, ChartOfAccounts
from sose.accounting.durable import DurablePostingLedger
from sose.accounting.effects import SourceEffect, to_minor_units
from sose.accounting.ledger import RecordOutcome
from sose.accounting.posting import post
from sose.accounting.r2r import PERIOD_ENTITY_TYPE, PeriodNotPostable, R2RPeriodGate
from sose.core.events import DomainEvent
from sose.domain.entity import Entity

O2C_DOMAIN = "order_to_cash"
TRANSITION_EVENT = "entity.state_transition"
O2C_SOURCE_EVENTS = frozenset({("sales_order", "invoice"), ("receivable", "collect")})
"""The O2C transitions whose amount the domain persists (ADR-0017 inventory)."""

PeriodSource = Callable[[Any, Entity], str]
"""Returns the id of the R2R ``accounting_period`` entity that governs an O2C entity.

It is called with the unit of work and the O2C entity, and raises
:class:`~sose.accounting.r2r.PeriodNotPostable` when the composition binds none.
"""


@dataclass(frozen=True, slots=True)
class O2CSource:
    """One O2C source effect and the R2R period entity its period came from."""

    effect: SourceEffect
    period_id: str

    def gate(self) -> R2RPeriodGate:
        return R2RPeriodGate({self.effect.period: self.period_id})


def bound_period(period_id: str) -> PeriodSource:
    """A source that binds every O2C entity to one R2R period entity."""
    if not isinstance(period_id, str) or not period_id.strip():
        raise AccountingContractError("an R2R period binding needs a period id")
    return lambda uow, entity: period_id


def settlement_journal_period(uow: Any, entity: Entity) -> str:
    """The Trading Company source: order, its settlement binding, its R2R journal's period."""
    order_id = entity.id if entity.entity_type == "sales_order" else entity.attributes.get(
        "order_id"
    )
    binding = (
        uow.get_customer_settlement_binding("order", order_id)
        if isinstance(order_id, str) and order_id else None
    )
    if binding is None:
        raise PeriodNotPostable(
            f"{entity.entity_type} {entity.id} has no settlement binding to an R2R journal"
        )
    journal = uow.get_entity("journal_entry", binding.journal_id)
    period_id = None if journal is None else journal.attributes.get("period_id")
    if not isinstance(period_id, str) or not period_id:
        raise PeriodNotPostable(f"R2R journal {binding.journal_id} names no accounting period")
    return period_id


def is_o2c_source_event(event: DomainEvent) -> bool:
    return (
        event.name == TRANSITION_EVENT
        and (event.entity_type, event.payload.get("trigger")) in O2C_SOURCE_EVENTS
    )


def o2c_source(
    uow: Any,
    event: DomainEvent,
    *,
    chart: ChartOfAccounts,
    period_source: PeriodSource,
    component_id: str = O2C_DOMAIN,
) -> O2CSource | None:
    """The source effect of one O2C transition event, or ``None`` for other events.

    The amount is the entity's persisted ``amount`` in exact minor units, or ``None``
    when it has none. The period is the label of the R2R period ``period_source``
    names. ``source_event_id`` and ``occurred_at`` are the transition event's.
    """
    if not is_o2c_source_event(event):
        return None
    entity = uow.get_entity(event.entity_type, event.entity_id)
    if entity is None:
        raise AccountingContractError(f"{event.entity_type} {event.entity_id} does not exist")
    period_id = period_source(uow, entity)
    period = uow.get_entity(PERIOD_ENTITY_TYPE, period_id)
    if period is None:
        raise PeriodNotPostable(f"Record to Report period {period_id} does not exist")
    currency = entity.attributes.get("currency")
    exponent = chart.currencies.get(currency) if isinstance(currency, str) else None
    if exponent is None:
        raise AccountingContractError(f"currency {currency!r} is not in chart {chart.chart_id}")
    amount = entity.attributes.get("amount")
    effect = SourceEffect(
        owner_id=event.owner_id,
        component_id=component_id,
        domain=O2C_DOMAIN,
        entity_type=event.entity_type,
        entity_id=event.entity_id,
        event=event.payload["trigger"],
        source_event_id=event.event_id,
        occurred_at=event.occurred_at,
        period=period.attributes.get("period"),
        currency=currency,
        amount_minor=None if amount is None else to_minor_units(amount, exponent),
    )
    return O2CSource(effect=effect, period_id=period_id)


def record_o2c_postings(
    uow: Any,
    events: Iterable[DomainEvent],
    *,
    persistence: Any,
    chart: ChartOfAccounts,
    period_source: PeriodSource,
) -> tuple[RecordOutcome, ...]:
    """Record the entries of ``events`` in ``uow``, each gated by its R2R period.

    An effect without an amount is not posted; reconciliation reports it as
    unavailable. A period R2R does not hold open raises
    :class:`~sose.accounting.r2r.PeriodNotPostable`, which rolls ``uow`` back.
    """
    outcomes = []
    for event in events:
        source = o2c_source(uow, event, chart=chart, period_source=period_source)
        if source is None or not source.effect.available:
            continue
        ledger = DurablePostingLedger(persistence, chart, period_gate=source.gate())
        outcomes.append(ledger.record_in(uow, post(source.effect, chart)))
    return tuple(outcomes)


def o2c_source_effects(
    persistence: Any, *, chart: ChartOfAccounts, period_source: PeriodSource
) -> tuple[SourceEffect, ...]:
    """Rebuild the O2C source effects of a store from its committed events, for reconciliation."""
    with persistence.transaction() as uow:
        sources = (
            o2c_source(uow, event, chart=chart, period_source=period_source)
            for event in uow.events()
        )
        return tuple(source.effect for source in sources if source is not None)


class O2CPostingPersistence:
    """A persistence whose transactions post the O2C transitions they commit.

    Every other attribute is the wrapped persistence's. The entries are recorded in
    the same unit of work as the transition, after the caller's block, so the
    transition and its postings commit or roll back together.
    """

    def __init__(
        self, persistence: Any, *, chart: ChartOfAccounts, period_source: PeriodSource
    ) -> None:
        self._inner = persistence
        self._chart = chart
        self._period_source = period_source

    @property
    def wrapped(self) -> Any:
        return self._inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @contextmanager
    def transaction(self, **arguments: Any) -> Iterator[Any]:
        with self._inner.transaction(**arguments) as uow:
            already = len(uow.events())
            yield uow
            record_o2c_postings(
                uow, uow.events()[already:], persistence=self._inner,
                chart=self._chart, period_source=self._period_source,
            )


__all__ = [
    "O2C_DOMAIN",
    "O2C_SOURCE_EVENTS",
    "O2CPostingPersistence",
    "O2CSource",
    "PeriodSource",
    "bound_period",
    "is_o2c_source_event",
    "o2c_source",
    "o2c_source_effects",
    "record_o2c_postings",
    "settlement_journal_period",
]
