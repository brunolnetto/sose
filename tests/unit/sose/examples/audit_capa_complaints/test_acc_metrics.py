"""Quality metric derivations: declarations, labels and exact values (#738).

Each formula is checked on a hand-built fixture where every plausible wrong
formula gives a different value than the right one: counting observations or
withdrawn nonconformities, dividing by audits instead of requirements, judging a
CAPA by its first submission or by "closed in the window", keeping cancelled
CAPAs, counting merged duplicates, an inclusive window end, or whole-day units.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import ORIGIN
from sose.examples.audit_capa_complaints.history import (
    AccFacts,
    AuditFacts,
    CapaFacts,
    ComplaintFacts,
    FindingFacts,
    Transition,
    read_facts,
)
from sose.examples.audit_capa_complaints.metric_catalog import (
    BY_ID,
    DEFINITIONS,
    Derivability,
    MetricDefinition,
    Unit,
)
from sose.examples.audit_capa_complaints.metrics import (
    FORMULAS,
    NO_INPUTS,
    Inputs,
    Status,
    Window,
    config_inputs,
    measure,
    measure_all,
)
from sose.examples.catalog import metric_domain_catalog
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence

ROOT = Path(__file__).resolve().parents[5]
PLAN = ROOT / "docs/architecture/metric-catalog-derivation.md"
T0 = datetime(2027, 4, 5, 8, tzinfo=UTC)
D = timedelta(days=1)
NONCONFORMITY = "quality.audit_nonconformity_rate"
ON_TIME = "quality.corrective_action_on_time_rate"
COMPLAINTS = "quality.customer_complaint_rate"


def _t(trigger: str, day: float, to_state: str = "x") -> Transition:
    return Transition(T0 + day * D, trigger, "y", to_state)


def _value(facts: AccFacts, metric_id: str, window: Window, inputs: Inputs = NO_INPUTS):
    result = measure(facts, metric_id, window, inputs)
    assert result.status is Status.VALUE, result
    return result.value


# --- declarations --------------------------------------------------------------------


def test_every_planned_metric_of_the_domain_is_declared_once() -> None:
    planned = re.findall(r"^\| `(quality\.[a-z_]+)` \| \d \| `audit_capa_complaints`",
                         PLAN.read_text("utf-8"), re.MULTILINE)
    assert sorted(planned) == [item.metric_id for item in DEFINITIONS]
    assert set(FORMULAS) == set(BY_ID)
    for item in DEFINITIONS:
        assert item.formula and item.timestamp and item.evidence is not None


def test_labels_state_what_rests_on_an_assumed_input() -> None:
    assert BY_ID[NONCONFORMITY].derivability is Derivability.DERIVABLE
    assert BY_ID[ON_TIME].derivability is Derivability.DERIVABLE
    complaint = BY_ID[COMPLAINTS]
    assert (complaint.derivability, complaint.evidence, complaint.inputs) == (
        Derivability.INPUT_DEPENDENT, EvidenceClass.ASSUMED, ("delivered_units_per_day",))
    assert {BY_ID[NONCONFORMITY].evidence, BY_ID[ON_TIME].evidence} == {EvidenceClass.OBSERVED}


def test_exactly_the_input_dependent_metrics_name_inputs() -> None:
    with pytest.raises(ValueError, match="input-dependent"):
        MetricDefinition("quality.x", Derivability.DERIVABLE, EvidenceClass.OBSERVED, Unit.RATIO,
                         "f", "t", inputs=("units",))
    with pytest.raises(ValueError, match="input-dependent"):
        MetricDefinition("quality.x", Derivability.INPUT_DEPENDENT, EvidenceClass.ASSUMED,
                         Unit.RATIO, "f", "t")


def test_a_window_is_aware_and_ordered() -> None:
    for start, end in ((T0, T0), (T0 + D, T0), (T0.replace(tzinfo=None), T0 + D)):
        with pytest.raises(ValueError, match="window"):
            Window(start, end)
    assert Window(T0, T0 + D / 2).days == Fraction(1, 2)


# --- audit nonconformity rate ----------------------------------------------------------

AUDIT_WINDOW = Window(T0, T0 + 10 * D)


def _audit_facts() -> AccFacts:
    audits = (
        AuditFacts("A", 20, (_t("start", 1), _t("report", 2))),
        AuditFacts("B", 10, (_t("start", 3), _t("report", 4))),
        AuditFacts("C", 7, (_t("start", 8), _t("report", 12))),  # reported after the window
        AuditFacts("D", None, (_t("start", 9),)),  # still in fieldwork
    )
    findings = (
        FindingFacts("f1", "A", T0 + D, (_t("confirm", 2),)),
        FindingFacts("f2", "A", T0 + D, (_t("confirm", 2), _t("withdraw", 5))),
        FindingFacts("f3", "A", T0 + D, (_t("note", 2),)),  # an observation
        FindingFacts("f4", "B", T0 + 3 * D, (_t("confirm", 4), _t("withdraw", 10))),
        FindingFacts("f5", "C", T0 + 9 * D, (_t("confirm", 12),)),  # raised in the window
        FindingFacts("f6", "D", T0 + 9 * D, ()),
    )
    return AccFacts(audits, findings, (), ())


def test_the_nonconformity_rate_counts_live_nonconformities_per_requirement_audited() -> None:
    # A and B are reported in the window: 30 requirements. f1 counts; f4 is withdrawn
    # exactly at the window end, so it was still a nonconformity before t; f2 was
    # withdrawn before t; f3 is an observation; f5's audit reports after the window.
    assert _value(_audit_facts(), NONCONFORMITY, AUDIT_WINDOW) == Fraction(2, 30)
    wrong = {
        "observations counted": Fraction(3, 30),
        "withdrawals ignored": Fraction(3, 30),
        "withdrawn at any time excluded": Fraction(1, 30),
        "per audit, not per requirement": Fraction(2, 2),
        "by raised_at": Fraction(3, 37),
    }
    assert Fraction(2, 30) not in wrong.values()


def test_the_nonconformity_rate_reads_the_withdrawal_as_of_the_window_end() -> None:
    later = Window(T0, T0 + 10 * D + timedelta(seconds=1))
    assert _value(_audit_facts(), NONCONFORMITY, later) == Fraction(1, 30)
    assert _value(_audit_facts(), NONCONFORMITY, Window(T0, T0 + 3 * D)) == Fraction(2, 20)
    assert _value(_audit_facts(), NONCONFORMITY, Window(T0, T0 + 13 * D)) == Fraction(2, 37)


def test_no_audit_reported_is_undefined_not_zero() -> None:
    result = measure(_audit_facts(), NONCONFORMITY, Window(T0 + 5 * D, T0 + 11 * D))
    assert (result.status, result.value) == (Status.UNDEFINED, None)
    assert "empty" in result.reason


# --- corrective action on-time rate --------------------------------------------------

CAPA_WINDOW = Window(T0, T0 + 30 * D)


def _capa(capa_id: str, due: int, *transitions: Transition, basis: str = "major") -> CapaFacts:
    return CapaFacts(capa_id, basis, T0, T0 + due * D, tuple(transitions))


def _capa_facts() -> AccFacts:
    capas = (
        # Submitted before its due date, failed its check, closed after: late.
        _capa("c1", 15, _t("approve_plan", 3), _t("submit", 10), _t("reopen", 13),
              _t("submit", 17), _t("confirm_effective", 20)),
        _capa("c2", 20, _t("submit", 17), _t("confirm_effective", 20)),  # closed at its due date
        _capa("c3", 25, _t("cancel", 8)),  # cancelled before due: not judged
        _capa("c4", 22, _t("submit", 20), _t("cancel", 23)),  # cancelled after due: missed
        _capa("c5", 35, _t("submit", 9), _t("confirm_effective", 12)),  # due after the window
        _capa("c6", 18, _t("approve_plan", 5)),  # still open at its due date: missed
        _capa("c7", 26, _t("submit", 14), _t("reopen", 17), _t("submit", 21),
              _t("confirm_effective", 24)),  # reopened once, still on time
    )
    return AccFacts((), (), (), capas)


def test_the_on_time_rate_judges_each_due_capa_by_its_effective_closure() -> None:
    assert _value(_capa_facts(), ON_TIME, CAPA_WINDOW) == Fraction(2, 5)
    wrong = {
        "first submission": Fraction(3, 5),
        "cancelled kept": Fraction(2, 6),
        "closed in window as population": Fraction(3, 4),
        "never reopened": Fraction(1, 5),
        "strictly before due": Fraction(1, 5),
    }
    assert Fraction(2, 5) not in wrong.values()


def test_a_capa_cancelled_exactly_at_its_due_date_is_not_judged() -> None:
    # "Cancelled at or before its due date" is excluded: the boundary instant counts as
    # before. A strict comparison would judge it as missed and give 1/2.
    capas = (
        _capa("on_time", 10, _t("submit", 8), _t("confirm_effective", 9)),
        _capa("cancelled_at_due", 12, _t("cancel", 12)),
    )
    assert _value(AccFacts((), (), (), capas), ON_TIME, CAPA_WINDOW) == Fraction(1, 1)


def test_the_on_time_rate_is_placed_by_the_due_date() -> None:
    assert _value(_capa_facts(), ON_TIME, Window(T0, T0 + 20 * D)) == Fraction(0, 2)
    assert _value(_capa_facts(), ON_TIME, Window(T0 + 20 * D, T0 + 40 * D)) == Fraction(3, 4)
    empty = measure(_capa_facts(), ON_TIME, Window(T0, T0 + 10 * D))
    assert empty.status is Status.UNDEFINED


# --- customer complaint rate ---------------------------------------------------------

COMPLAINT_WINDOW = Window(T0, T0 + 3 * D + D / 2)
UNITS = Inputs(delivered_units_per_day=50)


def _complaint_facts() -> AccFacts:
    complaints = (
        ComplaintFacts("k1", T0, ()),
        ComplaintFacts("k2", T0 + D, (_t("merge", 2),)),  # merged before the end
        ComplaintFacts("k3", T0 + 3 * D, (_t("merge", 3.5),)),  # merged at the end
        ComplaintFacts("k4", T0 + 3 * D + D / 2, ()),  # received at the end
        ComplaintFacts("k5", T0 - D, ()),  # before the window
        ComplaintFacts("k6", T0 + 2 * D, (_t("assign", 3),)),
    )
    return AccFacts((), (), complaints, ())


def test_the_complaint_rate_counts_distinct_complaints_per_delivered_unit() -> None:
    assert _value(_complaint_facts(), COMPLAINTS, COMPLAINT_WINDOW, UNITS) == Fraction(3, 175)
    wrong = {
        "duplicates counted": Fraction(4, 175),
        "merged at any time excluded": Fraction(2, 175),
        "inclusive end": Fraction(4, 175),
        "whole days": Fraction(3, 150),
    }
    assert Fraction(3, 175) not in wrong.values()


def test_the_complaint_rate_without_its_input_is_input_missing_never_zero() -> None:
    result = measure(_complaint_facts(), COMPLAINTS, COMPLAINT_WINDOW)
    assert (result.status, result.value) == (Status.INPUT_MISSING, None)
    assert "delivered_units_per_day" in result.reason
    assert result.derivability is Derivability.INPUT_DEPENDENT
    empty = measure(AccFacts((), (), (), ()), COMPLAINTS, COMPLAINT_WINDOW, UNITS)
    assert (empty.status, empty.value) == (Status.VALUE, Fraction(0))


# --- the canonical reference run -------------------------------------------------------


@lru_cache(maxsize=1)
def _reference() -> AccFacts:
    store = MemoryPersistence()
    job = SimulationJob(job_id="acc-metrics", definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(40):
        job.run_tick(trigger_id=f"m-{index}")
    return read_facts(store, "acc-metrics")


def test_the_reference_run_gives_exact_values() -> None:
    facts = _reference()
    whole = Window(ORIGIN, ORIGIN + 40 * D)
    units = Inputs(delivered_units_per_day=400)
    # Audits 0-2 report 20 + 10 + 15 requirements; the production-floor
    # nonconformity is withdrawn, the observations are not nonconformities.
    assert _value(facts, NONCONFORMITY, whole) == Fraction(2, 45)
    # Due: major finding (late after a failed check), minor finding (on time after
    # one), complaint 0 (on time), complaint 4 (late after two); the withdrawn
    # finding's CAPA was cancelled before its due date.
    assert _value(facts, ON_TIME, whole) == Fraction(2, 4)
    assert _value(facts, ON_TIME, Window(ORIGIN, ORIGIN + 16 * D)) == Fraction(0, 1)
    # Five complaints received, one merged as a duplicate.
    assert _value(facts, COMPLAINTS, whole, units) == Fraction(4, 400 * 40)
    # Complaint 3 is merged on day 5: before then it still counts.
    assert _value(facts, COMPLAINTS, Window(ORIGIN, ORIGIN + 5 * D), units) == Fraction(4, 2000)
    assert _value(facts, COMPLAINTS, Window(ORIGIN, ORIGIN + 6 * D), units) == Fraction(3, 2400)


def test_measure_all_labels_every_metric() -> None:
    results = measure_all(_reference(), Window(ORIGIN, ORIGIN + 40 * D))
    assert [r.metric_id for r in results] == sorted(BY_ID)
    statuses = {r.metric_id: r.status for r in results}
    assert statuses == {NONCONFORMITY: Status.VALUE, ON_TIME: Status.VALUE,
                        COMPLAINTS: Status.INPUT_MISSING}


def test_the_configuration_supplies_the_delivery_input() -> None:
    from sose.examples.audit_capa_complaints.config import AuditCapaComplaintsConfig

    assert config_inputs(AuditCapaComplaintsConfig()) == Inputs(400)
    assert config_inputs(AuditCapaComplaintsConfig(delivered_units_per_day=None)) == Inputs()


def test_a_workload_complaint_counts_from_its_arrival_not_its_creation() -> None:
    from sose.domain.entity import Entity
    from sose.examples.audit_capa_complaints.workload_chart import CASE_TYPE

    store = MemoryPersistence()
    with store.transaction() as uow:
        for name in ("arrived", "pending"):
            uow.save_entity(Entity(id=name, entity_type=CASE_TYPE, state="pending",
                                   attributes={"owner_id": "o"}, created_at=T0, updated_at=T0))
    with store.transaction() as uow:
        uow.save_entity(Entity(id="arrived", entity_type=CASE_TYPE, state="received",
                               attributes={"owner_id": "o"}, created_at=T0,
                               updated_at=T0 + D, version=1))
        uow.append_event(_arrival("arrived", T0 + D))
    facts = read_facts(store, "o")
    assert [(c.id, c.received_at) for c in facts.complaints] == [("arrived", T0 + D)]


def _arrival(entity_id: str, at: datetime):
    from sose.core.events import DomainEvent

    return DomainEvent(event_id=f"e-{entity_id}", name="entity.state_transition",
                       entity_type="acc_workload_complaint", entity_id=entity_id, occurred_at=at,
                       payload={"trigger": "arrive", "from_state": "pending",
                                "to_state": "received"}, owner_id="o")
