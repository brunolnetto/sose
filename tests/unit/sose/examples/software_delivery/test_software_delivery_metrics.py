"""#735: Engineering metrics of the Software delivery domain, from persisted records only."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from sose.examples.software_delivery.config import ORIGIN
from sose.examples.software_delivery.identity import CHANGE, DEPLOYMENT, INCIDENT, RELEASE
from sose.examples.software_delivery.metric_catalog import (
    BY_ID,
    METRICS,
    OWNED_ELSEWHERE,
    MetricDefinition,
)
from sose.examples.software_delivery.metrics import DeliveryRecords, compute, compute_metrics
from sose.examples.software_delivery.workload import CASE_TYPE
from sose.persistence.memory import MemoryPersistence
from tests.support.software_delivery import WORKLOAD, WORKLOAD_CONFIG, run

T0 = datetime(2027, 3, 1, tzinfo=UTC)
H = timedelta(hours=1)
DERIVATION_ROWS = {
    "engineering.change_fail_rate", "engineering.change_lead_time", "engineering.change_volume",
    "engineering.deployment_frequency", "engineering.deployment_rework_rate",
    "engineering.error_rate", "engineering.failed_deployment_recovery_time",
    "engineering.release_success_rate", "engineering.service_availability",
}


def _records(until=T0 + 48 * H) -> DeliveryRecords:
    records = DeliveryRecords(start_at=T0, observed_until=until)
    records.deployment_kind = {"d1": "release", "d2": "release", "d3": "rollback", "d4": "release"}
    records.remediation = {"d3", "d4"}
    records.incident_cause = {"i1": "d2"}
    times = {
        (CHANGE, "submit"): {"c1": T0, "c2": T0 + H},
        (CHANGE, "deploy"): {"c1": T0 + H, "c2": T0 + 4 * H},
        (DEPLOYMENT, "go_live"): {"d1": T0 + H, "d2": T0 + 4 * H, "d3": T0 + 7 * H, "d4": T0 + 9 * H},
        (DEPLOYMENT, "verify"): {"d1": T0 + 3 * H, "d3": T0 + 7 * H, "d4": T0 + 10 * H},
        (DEPLOYMENT, "fail"): {"d2": T0 + 6 * H},
        (RELEASE, "certify"): {"r1": T0 + 3 * H},
        (RELEASE, "roll_back"): {"r2": T0 + 7 * H},
        (RELEASE, "withdraw"): {"r3": T0 + 8 * H},
        (INCIDENT, "restore"): {"i1": T0 + 7 * H},
    }
    records.times.update(times)
    return records


def _values(records) -> dict[str, object]:
    return {key: result.value for key, result in compute(records).items()}


def test_every_formula_on_a_known_record_set():
    values = _values(_records())
    assert values["engineering.change_fail_rate"] == pytest.approx(1 / 3)
    assert values["engineering.deployment_frequency"] == pytest.approx(2.0)
    assert values["engineering.deployment_rework_rate"] == pytest.approx(0.5)
    assert values["engineering.change_volume"] == 2
    assert values["engineering.change_lead_time"] == pytest.approx(2.0)
    assert values["engineering.failed_deployment_recovery_time"] == pytest.approx(1.0)
    assert values["engineering.release_success_rate"] == pytest.approx(1 / 3)
    assert values["engineering.service_availability"] == pytest.approx(1 - 1 / 48)
    assert compute(_records())["engineering.error_rate"].status == "not_derivable"
    assert set(values) == DERIVATION_ROWS


def test_a_rollback_is_a_deployment_but_never_a_failed_change():
    records = _records()
    records.times[(DEPLOYMENT, "fail")]["d3"] = T0 + 8 * H
    del records.times[(DEPLOYMENT, "verify")]["d3"]
    assert _values(records)["engineering.change_fail_rate"] == pytest.approx(1 / 3)


def test_only_the_window_counts_and_an_open_outage_runs_to_its_end():
    records = _records(until=T0 + 6.5 * H)
    records.incident_cause["i0"] = "d0"  # failed and restored before the window
    records.times[(DEPLOYMENT, "fail")]["d0"] = T0 - 2 * H
    records.times[(INCIDENT, "restore")]["i0"] = T0 - H
    values = _values(records)
    assert values["engineering.change_fail_rate"] == pytest.approx(1 / 2)
    assert values["engineering.release_success_rate"] == pytest.approx(1.0)
    assert values["engineering.service_availability"] == pytest.approx(1 - 0.5 / 6.5)
    assert compute(records)["engineering.failed_deployment_recovery_time"].status == "not_computable"


def test_overlapping_outages_are_counted_once():
    records = _records()
    records.incident_cause["i2"] = "d5"
    records.deployment_kind.update(d5="release", d6="release")
    records.times[(DEPLOYMENT, "fail")]["d5"] = T0 + 6.5 * H
    records.times[(INCIDENT, "restore")]["i2"] = T0 + 8 * H
    records.incident_cause["i3"] = "d6"
    records.times[(DEPLOYMENT, "fail")]["d6"] = T0 + 6.6 * H
    records.times[(INCIDENT, "restore")]["i3"] = T0 + 6.8 * H
    records.incident_cause["i4"] = "not-yet-failed"
    assert _values(records)["engineering.service_availability"] == pytest.approx(1 - 2 / 48)


def test_an_empty_population_is_not_computable_never_zero():
    results = compute(DeliveryRecords(start_at=T0, observed_until=T0))
    assert results.pop("engineering.change_volume").value == 0  # a count of nothing is 0
    assert results.pop("engineering.error_rate").status == "not_derivable"
    assert {r.status for r in results.values()} == {"not_computable"}
    assert results["engineering.change_fail_rate"].detail.startswith("no release deployment")


def test_the_canonical_run_is_measured_from_its_transitions():
    store = MemoryPersistence()
    run(store, ticks=64)
    results = compute_metrics(store, start_at=ORIGIN, observed_until=ORIGIN + 16 * H)
    values = {key: r.value for key, r in results.items()}
    assert values["engineering.change_lead_time"] == pytest.approx((4 + 50 / 60 + 7 + 20 / 60) / 2)
    assert values["engineering.deployment_frequency"] == pytest.approx(2 / (16 / 24))
    assert values["engineering.change_fail_rate"] == 0.0
    assert values["engineering.release_success_rate"] == 1.0
    assert values["engineering.service_availability"] == 1.0
    assert results["engineering.failed_deployment_recovery_time"].status == "not_computable"


class _View:
    """The store with its workload cases and every attribute the metrics do not declare removed."""

    KEEP = {"kind", "incident_id", "deployment_id"}

    def __init__(self, store) -> None:
        self.store = store

    def entities(self):
        return [replace(e, attributes={k: v for k, v in e.attributes.items() if k in self.KEEP})
                for e in self.store.entities() if e.entity_type != CASE_TYPE]

    def events(self):
        return [e for e in self.store.events() if e.entity_type != CASE_TYPE]


def test_metrics_read_no_decision_no_case_and_no_outcome_attribute():
    store = MemoryPersistence()
    run(store, config=WORKLOAD_CONFIG, ticks=48, workload=WORKLOAD)
    window = {"start_at": ORIGIN, "observed_until": ORIGIN + 48 * H}
    full, stripped = compute_metrics(store, **window), compute_metrics(_View(store), **window)
    assert full == stripped
    assert full["engineering.change_fail_rate"].sample_size > 5


def test_the_catalog_declares_each_derivation_row_once_with_its_evidence():
    assert {m.metric_id for m in METRICS} == DERIVATION_ROWS == set(BY_ID)
    assert set(OWNED_ELSEWHERE).isdisjoint(BY_ID)
    for metric in METRICS:
        if metric.derivability == "not_derivable":
            assert metric.missing_source and metric.evidence_class is None
        else:
            assert metric.timestamps and metric.formula and metric.evidence_class is not None
    assert BY_ID["engineering.service_availability"].derivability == "proxy"
    assert {m.metric_id for m in METRICS if m.ground_truth != "none"} == {
        "engineering.change_fail_rate", "engineering.release_success_rate"}


@pytest.mark.parametrize("kwargs, message", [
    ({"derivability": "derived", "missing_source": "x"}, "names a missing source"),
    ({"derivability": "not_derivable", "missing_source": "x"}, "has no evidence class"),
    ({"derivability": "proxy"}, "must state the assumption"),
])
def test_an_inconsistent_metric_declaration_is_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MetricDefinition("engineering.x", formula="f", unit="u", **kwargs)
