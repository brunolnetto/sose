"""#734: the twelve ``hr.*`` catalog metrics: mapping, formulas and derived values."""

from __future__ import annotations

import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.foundation import ORIGIN, application_id, employee_id
from sose.examples.workforce_recruiting.history import load_history
from sose.examples.workforce_recruiting.metrics import (
    HR_METRICS,
    HrMetric,
    derive_hr_metrics,
    headcount,
    mean_headcount,
)
from sose.examples.workforce_recruiting.observability import employee_experience
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence

ROOT = Path(__file__).resolve().parents[5]
DAY = timedelta(days=1)


def _store(config=None, triggers=45):
    store = MemoryPersistence()
    job = SimulationJob(job_id="workforce-metrics",
                        definition=metric_domain_catalog().get("workforce_recruiting"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config or {})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return store


@lru_cache(maxsize=1)
def _canonical():
    return _store()


def _values(store, start=ORIGIN, end=ORIGIN + 45 * DAY):
    return {key: value.value for key, value in derive_hr_metrics(store, start=start,
                                                                   end=end).items()}


def test_the_mapping_covers_exactly_the_hr_metrics_of_the_derivation_plan():
    plan = (ROOT / "docs/architecture/metric-catalog-derivation.md").read_text(encoding="utf-8")
    hr = set(re.findall(r"`(hr\.[a-z_]+)`", plan))
    assert {metric.metric_id for metric in HR_METRICS} == hr
    assert len(HR_METRICS) == 12


def test_only_exact_and_proxy_metrics_are_derivable_and_carry_an_evidence_class():
    by_fidelity = {}
    for metric in HR_METRICS:
        by_fidelity.setdefault(metric.fidelity, set()).add(metric.metric_id)
        assert metric.formula
        if metric.derivable:
            assert metric.timestamps
        else:
            assert metric.evidence_class is None and not metric.timestamps and metric.note
    assert by_fidelity["missing"] == {
        "hr.cost_per_hire", "hr.revenue_per_employee", "hr.employee_engagement_score"}
    assert by_fidelity["proxy"] == {"hr.absenteeism_rate"}
    assert all(m.evidence_class is EvidenceClass.OBSERVED for m in HR_METRICS
               if m.fidelity == "exact")
    assert next(m for m in HR_METRICS if m.fidelity == "proxy").evidence_class is (
        EvidenceClass.ASSUMED)


@pytest.mark.parametrize("kwargs, message", [
    ({"fidelity": "assumed", "timestamps": ("t",), "note": "n"}, "unsupported fidelity"),
    ({"fidelity": "proxy", "timestamps": ("t",)}, "needs a note"),
    ({"fidelity": "missing", "timestamps": ("t",), "note": "n"}, "no timestamps"),
    ({"fidelity": "exact"}, "no timestamps"),
])
def test_a_metric_declaration_is_validated(kwargs, message):
    with pytest.raises(ValueError, match=message):
        HrMetric("hr.x", formula="f", **kwargs)


def test_canonical_values_follow_from_the_persisted_timestamps():
    values = _values(_canonical())
    assert values["hr.offer_acceptance_rate"] == 0.5       # one decline, then one accept
    assert values["hr.time_to_fill"] == 9.0                # opened day 5, filled day 14
    assert values["hr.time_to_hire"] == 8.0                # applied day 6, hired day 14
    assert values["hr.headcount"] == 0.0                   # hired day 14, exited day 46
    assert values["hr.headcount_growth_rate"] is None      # headcount(start) is 0
    assert values["hr.retention_rate"] is None
    employed_days = 32.0
    assert values["hr.absenteeism_rate"] == 2.0 / employed_days
    assert values["hr.voluntary_turnover_rate"] == pytest.approx(1 / (employed_days / 45))
    assert values["hr.involuntary_turnover_rate"] == 0.0
    for missing in ("hr.cost_per_hire", "hr.revenue_per_employee",
                    "hr.employee_engagement_score"):
        assert values[missing] is None


def test_a_window_while_employed_gives_headcount_growth_and_retention():
    store = _canonical()
    hired, exited = ORIGIN + 9 * DAY, ORIGIN + 41 * DAY
    values = _values(store, start=hired + DAY, end=hired + 20 * DAY)
    assert (values["hr.headcount"], values["hr.headcount_growth_rate"],
            values["hr.retention_rate"]) == (1.0, 0.0, 1.0)
    history = load_history(store)
    assert headcount(history, hired) == 1 and headcount(history, exited) == 0
    assert headcount(history, hired - timedelta(seconds=1)) == 0
    assert mean_headcount(history, hired, hired) == 1.0
    exit_window = _values(store, start=exited - DAY, end=exited)
    assert exit_window["hr.retention_rate"] == 0.0
    assert exit_window["hr.headcount_growth_rate"] == -1.0


def test_planned_absence_is_not_absenteeism():
    store = _store({"candidate_paths": ["accept_offer"], "absence_kind": "vacation"})
    assert _values(store)["hr.absenteeism_rate"] == 0.0
    timeline = employee_experience(store, employee_id(application_id(1)))
    assert ("start_absence", "vacation") in [(item.event, item.detail) for item in timeline]


def test_outstanding_offers_and_open_applications_are_censored_not_counted():
    store = _store({"candidate_paths": ["let_offer_expire", "accept_offer"]}, triggers=5)
    derived = derive_hr_metrics(store, start=ORIGIN, end=ORIGIN + 10 * DAY)
    assert derived["hr.offer_acceptance_rate"].value is None
    assert derived["hr.offer_acceptance_rate"].censored == 1
    assert derived["hr.time_to_hire"].censored == 2
    assert derived["hr.time_to_fill"].censored == 1


def test_an_inverted_window_and_an_unknown_employee_are_rejected():
    with pytest.raises(ValueError, match="precedes"):
        derive_hr_metrics(MemoryPersistence(), start=ORIGIN, end=ORIGIN - DAY)
    with pytest.raises(KeyError, match="unknown employee"):
        employee_experience(MemoryPersistence(), "nobody")


def test_history_can_be_scoped_to_one_owner():
    store = _canonical()
    assert load_history(store, owner_id="someone-else").of("workforce_employee") != ()
    assert all(not record.transitions
               for record in load_history(store, owner_id="someone-else").of(
                   "workforce_employee"))
    assert load_history(store, owner_id="workforce-metrics").of("workforce_employee")[
        0].entered("exited") == ORIGIN + 41 * DAY
