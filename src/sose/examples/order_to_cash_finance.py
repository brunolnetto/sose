"""Order to Cash billed by card and journaled by Record to Report (#1077, ADR-0006, ADR-0017).

An opt-in composition of three ordinary jobs on one persistence and one tick grid,
joined only by the shared contracts of the two shared domains:

- ``billing.payment_requested`` / ``billing.payment_outcome`` v1
  (:mod:`~sose.examples.cards_payments.payment_contract` and `payment_outcome`): each payment attempt
  of the receivable that falls due asks Cards & Payments for the payment, and the
  authorization or the decline comes back to Order to Cash, which retries a
  decline up to ``max_attempts`` and then sends the receivable to collection;
- ``ledger.postable_fact`` v1 (:mod:`~sose.examples.record_to_report.postable_fact`):
  the invoice (revenue) and the collection (cash) are journaled by Record to Report
  in the period of their instant and posted under ``sose.reference``.

Each trigger:

1. the Order to Cash job, configured with ``card_billing``, ticks: it invoices,
   marks the receivable due, requests payment attempts, and collects the
   receivable, schedules a retry or marks it overdue on an outcome received by then;
2. every payment attempt requested so far is published to ``cards_payments``;
3. the Cards & Payments job, configured with ``payment_intake``, ticks at the same
   logical instant and decides the new requests;
4. every decision so far is published back to its requester;
5. every invoice and collection so far is published to ``record_to_report``;
6. the Record to Report job, configured with ``posting_intake``, ticks and
   journals them.

An outcome decided at one tick is therefore consumed by Order to Cash at the next.
Card settlement is not posted: the collection is the one authoritative source of
that cash (ADR-0017 section 8). Every step is idempotent and reads only durable
state: a trigger retried, or the jobs rebuilt on the same persistence after a
restart, continue where the durable state stands.

:data:`FINANCE_REFERENCES` and :func:`check_finance_references` check, over the
exported rows alone, that every cross-domain reference of the three jobs resolves.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from sose.accounting.effects import to_minor_units
from sose.accounting.reference import REFERENCE_CHART
from sose.jobs.runner import SimulationJob

from .cards_payments.definition import definition as cards_definition
from .cards_payments.payment_contract import RequestSource, publish_payment_requests
from .cards_payments.payment_outcome import publish_payment_outcomes
from .fulfillment_network import _simpy
from .order_to_cash.card_billing import ATTEMPT
from .order_to_cash.definition import definition as o2c_definition
from .record_to_report.definition import definition as r2r_definition
from .record_to_report.postable_fact import PostableSource, publish_postable_facts

__all__ = ["FINANCE_REFERENCES", "OrderToCashFinance", "check_finance_references", "currency_exponent",
           "finance_sources"]

O2C = o2c_definition.name
# Rows of a reference: (child type, column) -> (parent type, parent column); a
# parent type of None is read from the child's ``*_entity_type`` column instead.
FINANCE_REFERENCES = (
    (("journal_entry", "period_id"), ("accounting_period", "entity_id")),
    (("journal_entry", "source_entity_id"), (None, "entity_id")),
    (("journal_entry", "posting_entry_id"), ("posting_entry", "entry_id")),
    (("card_payment", "request_id"), (None, "entity_id")),
    (("receivable", "payment_id"), ("card_payment", "entity_id")),
    (("o2c_payment_attempt", "receivable_id"), ("receivable", "entity_id")),
    (("o2c_payment_attempt", "payment_id"), ("card_payment", "entity_id")),
)
_TYPE_COLUMNS = {"source_entity_id": "source_entity_type", "request_id": "requester_entity_type"}


def _amount(exponent: int):
    def amount(entity) -> tuple[int, str]:
        attributes = entity.attributes
        return to_minor_units(attributes["amount"], exponent), attributes["currency"]
    return amount


def finance_sources(exponent: int) -> tuple[RequestSource, tuple[PostableSource, ...]]:
    """The payment request and the postable facts of Order to Cash, its amounts in ``exponent`` minor units."""
    amount = _amount(exponent)
    return (RequestSource(domain=O2C, entity_type=ATTEMPT, event="request", amount=amount),
            (PostableSource(domain=O2C, entity_type="sales_order", event="invoice", amount=amount),
             PostableSource(domain=O2C, entity_type="receivable", event="collect", amount=amount)))


def currency_exponent(job: SimulationJob) -> int:
    """The minor-unit exponent of an initialized Order to Cash job's currency, in ``sose.reference``."""
    return REFERENCE_CHART.currencies[json.loads(job.state().config_json)["currency"]]


class OrderToCashFinance:
    """Order to Cash, the card payments it requests and the journal of its facts."""

    def __init__(self, persistence, *, o2c_job_id: str = "order_to_cash", cards_job_id: str = "cards_payments",
                 r2r_job_id: str = "record_to_report", backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence

        def job(job_id, definition) -> SimulationJob:
            return SimulationJob(job_id=job_id, definition=definition, persistence=persistence,
                                 backend_factory=backend_factory)

        self.o2c = job(o2c_job_id, o2c_definition)
        self.cards = job(cards_job_id, cards_definition)
        self.r2r = job(r2r_job_id, r2r_definition)

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        """The three jobs, in the order a trigger runs them."""
        return (self.o2c, self.cards, self.r2r)

    def initialize(self, *, o2c_config: dict | None = None, cards_config: dict | None = None,
                   r2r_config: dict | None = None) -> None:
        """Initialize the three jobs on the Order to Cash tick grid, each with its intake."""
        billing = dict(o2c_config or {})
        billing["card_billing"] = billing.get("card_billing") or {}
        parsed = o2c_definition.parse_config(billing)
        if parsed.currency not in REFERENCE_CHART.currencies:
            raise ValueError(f"order_to_cash currency {parsed.currency} is not in chart "
                             f"{REFERENCE_CHART.chart_id}: its amounts cannot be read in minor units")
        grid = {"start_at": parsed.start_at, "tick_step": parsed.tick_step}
        self.o2c.initialize(billing)
        for job, config, intake in ((self.cards, cards_config, "payment_intake"),
                                    (self.r2r, r2r_config, "posting_intake")):
            values = dict(config or {})
            values[intake] = values.get(intake) or {}
            values.update(grid)
            job.initialize(values)

    def run_trigger(self, trigger_id: str, *, recover: bool = False) -> None:
        """One Order to Cash tick, its requests decided, the outcomes sent back, its facts journaled.

        With ``recover``, a trigger that failed part way is run again: the jobs that
        completed it return their result, and the one that failed recovers its tick.
        """
        request, postable = finance_sources(currency_exponent(self.o2c))
        o2c_time = self.o2c.run_trigger(trigger_id=trigger_id, recover=recover).logical_time
        publish_payment_requests(self.persistence, request, owner_id=self.o2c.job_id, until=o2c_time)
        cards_time = self.cards.run_trigger(trigger_id=f"{trigger_id}:cards", recover=recover).logical_time
        publish_payment_outcomes(self.persistence, owner_id=self.cards.job_id, until=cards_time)
        for source in postable:
            publish_postable_facts(self.persistence, source, owner_id=self.o2c.job_id, until=o2c_time)
        self.r2r.run_trigger(trigger_id=f"{trigger_id}:r2r", recover=recover)


def _targets(rows: Mapping[str, list[dict]], parent: str, column: str) -> set:
    return {row.get(column) for row in rows.get(parent, ())}


def check_finance_references(rows: Mapping[str, list[dict]]) -> dict[str, list[str]]:
    """Dangling references of the exported rows, by rule; empty when every reference resolves.

    ``rows`` maps a dataset's entity type (or ``posting_entry``) to its rows. A null
    reference is allowed only where the fact is absent: a rejected journal has no
    posting entry.
    """
    failures: dict[str, list[str]] = {}
    for (child, column), (parent, parent_column) in FINANCE_REFERENCES:
        for row in rows.get(child, ()):
            value = row.get(column)
            if value is None and column in ("posting_entry_id", "payment_id"):
                continue
            target = parent if parent is not None else row.get(_TYPE_COLUMNS[column])
            if value not in _targets(rows, target, parent_column):
                failures.setdefault(f"{child}.{column}", []).append(row["entity_id"])
    return failures
