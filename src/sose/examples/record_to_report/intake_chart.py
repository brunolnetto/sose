"""Charts and export columns of Record to Report's opt-in posting intake (#1077).

Registered only by jobs whose configuration sets ``posting_intake``, so the
canonical chart registry and its bytes stay unchanged. The intake's
``accounting_period`` is saved ``pending`` and enters ``open`` by its first
transition (``open_period``), so the run's transitions name it and the canonical
export carries it. Journal entries keep the canonical ``journal_entry`` chart:
``drafted``, then ``submitted`` and ``posted`` or ``rejected``.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.export import AttributeColumn
from sose.export.attributes import WHEN_OBSERVED
from sose.probability import probabilistic_transitions

PERIOD_TYPE = "accounting_period"
JOURNAL_TYPE = "journal_entry"


@probabilistic_transitions({}, excluded_events={"open_period", "prepare_close", "close", "reopen"})
class IntakePeriodChart(StateChart):
    """A period Record to Report opens when the first fact of its month arrives.

    After ``open`` it has the canonical period lifecycle; the intake does not close
    periods yet.
    """

    allow_event_without_transition = False

    pending = State(initial=True)
    open = State()
    close_ready = State()
    closed = State()
    reopened = State()

    open_period = pending.to(open)
    prepare_close = open.to(close_ready) | reopened.to(close_ready)
    close = close_ready.to(closed)
    reopen = closed.to(reopened)


def _column(name: str, column_type: str, meaning: str, value_kind: str) -> AttributeColumn:
    # ``when_observed``: canonical journal entries carry none of these attributes,
    # so their export keeps its columns (#1041).
    return AttributeColumn(JOURNAL_TYPE, name, column_type, nullable=True, meaning=meaning,
                           value_kind=value_kind, emit=WHEN_OBSERVED)


INTAKE_EXPORT_ATTRIBUTES = (
    _column("occurred_at", "timestamp", "the logical instant of the source fact; its month is the period",
            "timestamp"),
    _column("received_at", "timestamp", "the tick the fact's boundary message reached the job", "timestamp"),
    _column("amount_minor", "integer", "the fact's amount in integer minor units; null when the source did "
            "not record it", "quantity"),
    _column("posting_entry_id", "string", "the posting_entry of the fact (ADR-0017), exported with its "
            "source owner's run; null when rejected", "identifier"),
    _column("rule_id", "string", "the chart rule that mapped the fact; null when rejected", "identifier"),
    _column("rejection_reason", "string", "why the fact was not posted (unmapped, unavailable, conflict, "
            "period_closed, invalid); null when posted", "category"),
)
