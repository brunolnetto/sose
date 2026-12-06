"""Sales metric derivations: catalog coverage, labels and exact values (#732)."""

from __future__ import annotations

import dataclasses
import re
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.history import QuotaFacts, read_facts
from sose.examples.sales_pipeline.metric_catalog import BY_ID, DEFINITIONS, Derivability
from sose.examples.sales_pipeline.metrics import (
    FORMULAS,
    NO_INPUTS,
    Inputs,
    Status,
    Window,
    measure,
    measure_all,
)
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence

ROOT = Path(__file__).resolve().parents[5]
PLAN = ROOT / "docs/architecture/metric-catalog-derivation.md"
JOB = "sales-metrics"
QUARTER = Window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC))
EARLY = Window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 15, tzinfo=UTC))
LATER = Window(datetime(2026, 1, 15, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC))
STAGES = Inputs({"qualification": Fraction(1, 10), "proposal": Fraction(3, 10),
                 "negotiation": Fraction(6, 10)})


@pytest.fixture(scope="module")
def facts():
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(30):
        job.run_tick(trigger_id=f"sales-{index}")
    return read_facts(store, JOB)


def _values(facts, window: Window, inputs: Inputs = NO_INPUTS) -> dict[str, object]:
    return {result.metric_id: result.value if result.status is Status.VALUE else result.status
            for result in measure_all(facts, window, inputs)}


def test_every_sales_metric_of_the_plan_is_declared_once() -> None:
    planned = set(re.findall(r"^\| `(sales\.[a-z_]+)` \|", PLAN.read_text(encoding="utf-8"),
                             re.MULTILINE))
    assert len(planned) == 20
    assert set(BY_ID) == planned
    assert len(DEFINITIONS) == len(BY_ID)
    assert set(FORMULAS) == {item.metric_id for item in DEFINITIONS
                             if item.derivability is not Derivability.NOT_DERIVABLE}


def test_the_plan_states_the_derivability_counts() -> None:
    counts = {kind: sum(1 for item in DEFINITIONS if item.derivability is kind)
              for kind in Derivability}
    assert counts == {Derivability.DERIVABLE: 13, Derivability.PROXY: 3,
                      Derivability.INPUT_DEPENDENT: 4, Derivability.NOT_DERIVABLE: 0}
    text = " ".join(PLAN.read_text(encoding="utf-8").split())
    assert ("Thirteen are derivable, three are proxies (bookings, not revenue), and four need "
            "an input") in text


def test_every_definition_states_formula_timestamp_and_evidence() -> None:
    for item in DEFINITIONS:
        assert item.formula
        if item.derivability is Derivability.NOT_DERIVABLE:
            assert item.evidence is None and item.note
            continue
        assert item.timestamp and item.evidence in set(EvidenceClass)
        if item.derivability is Derivability.PROXY:
            assert "not recognized revenue" in item.note
        if item.derivability is Derivability.INPUT_DEPENDENT:
            assert item.inputs and item.evidence is EvidenceClass.ASSUMED


def test_the_reference_quarter(facts) -> None:
    assert _values(facts, QUARTER, STAGES) == {
        "sales.average_days_to_close_won": Fraction(10),
        "sales.average_deal_size": Fraction(7_450_000, 3),
        "sales.average_revenue_per_sales_rep": Fraction(3_725_000),
        "sales.bookings": 7_450_000,
        "sales.discount_rate": Fraction(11, 160),
        "sales.expansion_revenue": 1_500_000,
        "sales.forecast_accuracy": Status.UNDEFINED,
        "sales.lead_to_opportunity_rate": Fraction(4, 5),
        "sales.lost_rate": Fraction(2, 5),
        "sales.new_logo_revenue": 5_950_000,
        "sales.opportunities_created": 5,
        "sales.opportunity_to_customer_rate": Fraction(1, 2),
        "sales.pipeline_coverage": Fraction(0),
        "sales.pipeline_value": 0,
        "sales.quota_attainment": Fraction(7_450_000, 18_000_000),
        "sales.sales_cycle_length": Fraction(18),
        "sales.sales_target": 18_000_000,
        "sales.sales_velocity": Fraction(0),
        "sales.weighted_pipeline": Fraction(0),
        "sales.win_rate": Fraction(3, 5),
    }


def test_an_empty_denominator_or_a_missing_input_is_never_zero(facts) -> None:
    values = _values(facts, EARLY)
    undefined = {name for name, value in values.items() if value is Status.UNDEFINED}
    assert undefined == {
        "sales.average_days_to_close_won", "sales.average_deal_size", "sales.discount_rate",
        "sales.forecast_accuracy", "sales.lost_rate", "sales.opportunity_to_customer_rate", "sales.sales_cycle_length",
        "sales.sales_velocity", "sales.win_rate",
    }
    assert {name for name, value in values.items() if value is Status.INPUT_MISSING} == {
        "sales.pipeline_coverage", "sales.quota_attainment", "sales.sales_target",
        "sales.weighted_pipeline",
    }
    assert values["sales.pipeline_value"] == 11_500_000
    assert values["sales.lead_to_opportunity_rate"] == Fraction(3, 4)
    weighted = measure(facts, "sales.weighted_pipeline", EARLY, STAGES)
    assert (weighted.value, weighted.evidence) == (Fraction(3_450_000), EvidenceClass.ASSUMED)
    missing = measure(facts, "sales.weighted_pipeline", EARLY)
    assert (missing.value, missing.derivability) == (None, Derivability.INPUT_DEPENDENT)


def test_values_that_need_an_open_pipeline_at_the_window_start(facts) -> None:
    quota = QuotaFacts("rep", LATER.start, LATER.end, 23_000_000, "USD")
    later = dataclasses.replace(facts, quotas=(quota,))
    assert measure(later, "sales.sales_velocity", LATER).value == Fraction(447_000)
    assert measure(later, "sales.pipeline_coverage", LATER).value == Fraction(1, 2)


def test_results_carry_their_label(facts) -> None:
    proxy = measure(facts, "sales.new_logo_revenue", QUARTER)
    assert (proxy.derivability, proxy.evidence) == (Derivability.PROXY, EvidenceClass.OBSERVED)
    # A canonical run issues no forecast: undefined, never zero (#757).
    forecast = measure(facts, "sales.forecast_accuracy", QUARTER)
    assert (forecast.status, forecast.value, forecast.derivability, forecast.evidence) == (
        Status.UNDEFINED, None, Derivability.DERIVABLE, EvidenceClass.INFERABLE)
    assert "workload mode with a forecast block (#757)" in forecast.reason


def test_mixed_currencies_are_not_summed(facts) -> None:
    signed = next(item for item in facts.contracts if item.signed_at is not None)
    contracts = tuple(dataclasses.replace(item, currency="EUR") if item is signed else item
                      for item in facts.contracts)
    mixed = dataclasses.replace(facts, contracts=contracts)
    result = measure(mixed, "sales.bookings", QUARTER)
    assert (result.status, result.value) == (Status.UNDEFINED, None)
    assert "currency" in result.reason


def test_bad_inputs_and_windows_are_refused(facts) -> None:
    with pytest.raises(ValueError, match="each open stage"):
        measure(facts, "sales.weighted_pipeline", EARLY, Inputs({"proposal": Fraction(1)}))
    with pytest.raises(ValueError, match="each open stage"):
        measure(facts, "sales.weighted_pipeline", EARLY, Inputs(
            {"qualification": 0, "proposal": 2, "negotiation": 1}))
    with pytest.raises(ValueError, match="ends after it starts"):
        Window(QUARTER.end, QUARTER.start)
    with pytest.raises(ValueError, match="timezone-aware"):
        Window(datetime(2026, 1, 1), datetime(2026, 2, 1))
    assert not QUARTER.contains(None)


def test_a_not_derivable_declaration_is_never_computed(facts, monkeypatch) -> None:
    # No Sales metric is not derivable since #757; the label path stays enforced.
    from sose.examples.sales_pipeline import metrics as module

    declared = dataclasses.replace(BY_ID["sales.win_rate"], derivability=Derivability.NOT_DERIVABLE,
                                   evidence=None, note="no record")
    monkeypatch.setitem(module.BY_ID, "sales.win_rate", declared)
    result = measure(facts, "sales.win_rate", QUARTER)
    assert (result.status, result.value, result.reason) == (Status.NOT_DERIVABLE, None, "no record")
