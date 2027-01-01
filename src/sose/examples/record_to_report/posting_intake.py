"""Record to Report journals the postable facts of any domain (#1077, ADR-0006, ADR-0017).

Opt-in through ``posting_intake`` in the configuration. The job then has no
reference journal: at each tick it

1. opens, once, the period of every ``ledger.postable_fact`` v1 message due by
   now: the month (``YYYY-MM``, UTC) of the fact's ``occurred_at``. Record to
   Report is the period authority (ADR-0017 section 8): an ``accounting_period``
   is saved ``pending`` and enters ``open`` at the tick its first fact arrives;
2. consumes those messages in production order, through the durable boundary
   protocol (claim, consume, acknowledge), whatever domain produced them. The
   consumption creates the fact's ``journal_entry`` in the same transaction, in
   the period of the fact's instant, and posts the fact through the chart of
   accounts (:data:`CHART`, ``sose.reference``) into the durable posting ledger,
   behind the period gate (:class:`~sose.accounting.r2r.R2RPeriodGate`). The
   posting entry keeps the source's owner and event, so it is exported with the
   producer's run (#1033); the journal names it in ``posting_entry_id``;
3. a fact the chart cannot post (no rule for its event, no recorded amount, a
   content conflict with an entry already stored, a closed period, an invalid
   value) is journaled and ``rejected``, with ``rejection_reason``. Nothing is
   estimated and no amount is zeroed.

The journal's ``submit`` and its ``post`` (or ``reject``) are durable work
scheduled in the consumption transaction and dispatched at once after it. After a
crash in between, the retried tick runs them at the same instant before anything
else, so the history is that of an uncrashed run.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from sose.accounting.chart import AccountingContractError
from sose.accounting.durable import DurablePostingLedger
from sose.accounting.effects import SourceEffect, ValueStatus
from sose.accounting.ledger import PostingConflict
from sose.accounting.posting import SourceUnavailable, UnmappedEffect, post
from sose.accounting.r2r import PeriodNotPostable, R2RPeriodGate
from sose.accounting.reference import REFERENCE_CHART
from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryService
from sose.core.durable import DurableScheduledItem
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.exogenous.periods import Granularity, period_of

from ..boundary_handoff import due_deliveries, lease_delivery
from .intake_chart import JOURNAL_TYPE, PERIOD_TYPE
from .postable_fact import CONTRACT_NAME, CONTRACT_VERSION

CONTRACT = (CONTRACT_NAME, CONTRACT_VERSION)
DOMAIN = "record_to_report"
KEY_PREFIX = "r2r-posting-intake"
CHART = REFERENCE_CHART
# Most specific first: every posting error is an AccountingContractError.
_REASONS = ((UnmappedEffect, "unmapped"), (SourceUnavailable, "unavailable"), (PostingConflict, "conflict"),
            (PeriodNotPostable, "period_closed"), (AccountingContractError, "invalid"))


def period_label(instant: datetime) -> str:
    """The Record to Report period of an instant: its UTC month, ``YYYY-MM`` (``exogenous.periods``)."""
    return period_of(instant, Granularity.MONTH)


def period_id(label: str) -> str:
    """The id of the intake's period ``label``; ``_create`` derives the same."""
    return deterministic_id("entity", PERIOD_TYPE, KEY_PREFIX, label)


def journal_id(message_id: str) -> str:
    """The id of the journal entry of one postable fact message."""
    return deterministic_id("entity", JOURNAL_TYPE, KEY_PREFIX, message_id)


def _create(engine, entity_type: str, key: str, state: str, attributes: dict) -> Entity:
    return engine.context.entities.create(Entity, key=(KEY_PREFIX, key), entity_type=entity_type, state=state,
                                          attributes=attributes)


def _command(engine, target: Entity, event: str, correlation_id: str):
    return engine.context.commands.create(event, target=target, due_at=engine.context.clock.now,
                                          correlation_id=correlation_id, key=(KEY_PREFIX, target.id, event))


def _due(persistence, now: datetime) -> list:
    return [delivery for _at, delivery in due_deliveries(persistence, now, domain=DOMAIN, contract=CONTRACT,
                                                         source_domain=None)]


def open_periods(persistence, engine, deliveries) -> None:
    """Open, once, the period of every due fact; a period already open is left alone."""
    with persistence.transaction() as uow:
        labels = sorted({period_label(datetime.fromisoformat(uow.get_boundary_message(d.message_id)
                                                             .payload()["occurred_at"])) for d in deliveries})
    for label in labels:
        period = entity_reads_of(persistence).entity(PERIOD_TYPE, period_id(label))
        if period is None:
            period = _create(engine, PERIOD_TYPE, label, "pending", {"period": label})
            with persistence.transaction(owner_id=engine.owner_id) as uow:
                uow.save_entity(period)
        if period.state == "pending":
            engine.dispatch(_command(engine, period, "open_period", period.id), once=True)


def _effect(payload, label: str) -> SourceEffect:
    return SourceEffect(
        owner_id=payload["owner_id"], component_id=payload["component_id"], domain=payload["domain"],
        entity_type=payload["entity_type"], entity_id=payload["entity_id"], event=payload["event"],
        source_event_id=payload["source_event_id"], occurred_at=datetime.fromisoformat(payload["occurred_at"]),
        period=label, currency=payload["currency"], amount_minor=payload["amount_minor"],
        value_status=ValueStatus(payload["value_status"]))


def _reason(error: Exception) -> str:
    return next((reason for kind, reason in _REASONS if isinstance(error, kind)), "invalid")


def post_fact(persistence, uow, payload, label: str) -> tuple[object | None, str | None]:
    """Post one fact behind the period gate: ``(entry, None)``, or ``(None, reason)`` when refused."""
    try:
        entry = post(_effect(payload, label), CHART)
        ledger = DurablePostingLedger(persistence, CHART, period_gate=R2RPeriodGate({label: period_id(label)}))
        ledger.record_in(uow, entry)
    except (AccountingContractError, ValidationError) as error:
        return None, _reason(error)
    return entry, None


class _Journal:
    """The boundary handler: journal and post one fact inside the consumption transaction."""

    def __init__(self, persistence, engine) -> None:
        self.persistence, self.engine = persistence, engine
        self.scheduled: tuple[DurableScheduledItem, ...] = ()

    def __call__(self, message, uow) -> str:
        payload = message.payload()
        occurred_at = datetime.fromisoformat(payload["occurred_at"])
        label = period_label(occurred_at)
        entry, reason = post_fact(self.persistence, uow, payload, label)
        now = self.engine.context.clock.now
        journal = _create(self.engine, JOURNAL_TYPE, message.message_id, "drafted", {
            "period_id": period_id(label), "period": label, "message_id": message.message_id,
            "source_domain": payload["domain"], "source_entity_type": payload["entity_type"],
            "source_entity_id": payload["entity_id"], "source_event": payload["event"],
            "source_event_id": payload["source_event_id"], "source_owner_id": payload["owner_id"],
            "occurred_at": occurred_at.isoformat(), "received_at": now.isoformat(),
            "amount_minor": payload["amount_minor"], "currency": payload["currency"],
            "value_status": payload["value_status"],
            "posting_entry_id": None if entry is None else entry.entry_id,
            "rule_id": None if entry is None else entry.rule_id, "rejection_reason": reason})
        uow.save_entity(journal)
        commands = tuple(_command(self.engine, journal, event, message.correlation_id)
                         for event in ("submit", "post" if entry is not None else "reject"))
        works = self.engine.scheduler.schedule_in(uow, commands)
        self.scheduled = tuple(DurableScheduledItem(work=work, command=command)
                               for work, command in zip(works, commands, strict=True))
        return journal.id


def journal_fact(persistence, engine, config, delivery) -> None:
    """Consume one postable fact, journal it, then submit and post (or reject) it."""
    now = engine.context.clock.now
    handler = _Journal(persistence, engine)
    registry = BoundaryConsumerRegistry()
    # Destination-only: the journal does not depend on which domain sent the fact.
    registry.register(destination_domain=DOMAIN, contract_name=CONTRACT[0], contract_version=CONTRACT[1],
                      handler=handler)
    service = BoundaryService(persistence)
    lease = lease_delivery(service, delivery, domain=DOMAIN, contract=CONTRACT, owner_id=engine.owner_id,
                           now=now, duration=config.tick_step)
    if lease is None:
        return
    service.consume(lease=lease, registry=registry, now=now)
    for item in handler.scheduled:
        engine.dispatch_scheduled(item)


def reconcile_intake(persistence, engine, config) -> None:
    """One tick of the posting intake: open the due facts' periods, then journal each fact."""
    deliveries = _due(persistence, engine.context.clock.now)
    open_periods(persistence, engine, deliveries)
    for delivery in deliveries:
        journal_fact(persistence, engine, config, delivery)
