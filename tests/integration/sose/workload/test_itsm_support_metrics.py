"""#700 PR 2: ITSM support metrics from persisted records, and the offered-load claim."""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache

import pytest

import sose.examples.itsm.workload_metrics as metrics_module
import sose.workload.driver as driver_module
from sose.examples.itsm.workload import RESERVATION_RELEASED, RESERVATION_TYPE
from sose.examples.itsm.workload_metrics import job_support_metrics
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import assess_job, pool_results
from tests.integration.sose.workload.test_itsm_workload import WORKLOAD, _job, _run

OFFERED = "workload.mechanistic.offered_load"
T0 = datetime.fromisoformat("2026-05-01T00:00:00+00:00")

# Hand-checkable run: one agent, a 30-minute handle time, four incidents at
# 00:05, 00:15, 00:25 and 00:35, no escalation, no reopen, 15-minute ticks.
# The reconciler assigns at tick boundaries, so the agent serves the incidents
# back to back over [00:15, 02:15]:
#   incident  arrive  triage  assign  resolved
#   1         00:05   00:15   00:15   00:45
#   2         00:15   00:15   00:45   01:15
#   3         00:25   00:30   01:15   01:45
#   4         00:35   00:45   01:45   02:15
SMALL = {
    "arrival": {"kind": "deterministic", "interval": "PT10M", "offset": "PT5M"},
    "horizon": {"max_cases": 4},
    "attributes": {"handle_minutes": {"kind": "constant", "value": 30}},
    "decisions": {"outcome": {"escalate": 0.0}, "closure": {"reopen": 0.0}},
}
SMALL_CONFIG = {"tick_step": "PT15M", "support_agent_capacity": 1, "sla_delay": "PT45M"}
FIRST_RESPONSE = (10.0, 30.0, 50.0, 70.0)
RESOLUTION = (40.0, 60.0, 80.0, 100.0)


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _small(triggers=12, restart=False, **config):
    return _run(workload=SMALL, config={**SMALL_CONFIG, **config}, triggers=triggers, restart=restart)


@lru_cache(maxsize=1)
def _small_metrics():
    return job_support_metrics(_small()[1])


def test_hand_checked_durations_volume_and_rates():
    metrics = _small_metrics()
    assert (metrics.window_start, metrics.window_end) == (T0, _at(180))
    assert metrics.volume == 4
    assert metrics.first_response.values == FIRST_RESPONSE and metrics.first_response.censored == 0
    assert metrics.first_response.mean == 40.0 and metrics.first_response.maximum == 70.0
    assert metrics.resolution.values == RESOLUTION and metrics.resolution.unit == "minutes"
    assert (metrics.escalation.numerator, metrics.escalation.denominator) == (0, 4)
    assert (metrics.reopen.numerator, metrics.reopen.denominator, metrics.reopen.value) == (0, 4, 0.0)


def test_sla_breach_uses_the_configured_deadline():
    metrics = _small_metrics()
    # sla_delay is read from the job configuration: 45 minutes; incidents 3 and 4 breach.
    assert metrics.sla_delay == timedelta(minutes=45)
    assert (metrics.sla_breach.numerator, metrics.sla_breach.denominator, metrics.sla_breach.pending) == (2, 4, 0)
    # A response exactly at the deadline meets it: incident 2 responds at 30 minutes.
    exact = job_support_metrics(_small(sla_delay="PT30M")[1]).sla_breach
    assert (exact.numerator, exact.denominator) == (2, 4)


def test_backlog_counts_open_unassigned_incidents_over_time():
    metrics = _small_metrics()
    assert metrics.backlog == (
        (T0, 0), (_at(5), 1), (_at(25), 2), (_at(35), 3), (_at(45), 2), (_at(75), 1), (_at(105), 0),
    )
    # 00:15: incident 1 is assigned and incident 2 arrives at the same instant.
    assert [metrics.backlog_at(_at(m)) for m in (0, 10, 15, 30, 44, 45, 100, 179)] == [0, 1, 1, 2, 3, 2, 1, 0]


def test_utilization_comes_from_reservation_intervals():
    agent = _small_metrics().utilization["support_agent"]
    # Held over [00:15, 02:15] in four released intervals, out of 180 minutes.
    assert (agent.capacity, agent.held_minutes, agent.window_minutes) == (1, 120.0, 180.0)
    assert (agent.intervals, agent.open_intervals) == (4, 0)
    assert agent.utilization == pytest.approx(2 / 3)
    manager = _small_metrics().utilization["escalation_manager"]
    assert (manager.held_minutes, manager.intervals, manager.utilization) == (0.0, 0, 0.0)


def test_an_interval_open_at_the_window_end_is_cut_there():
    _, job = _small(triggers=6)  # window [00:00, 01:30]; incident 3 holds the agent since 01:15
    metrics = job_support_metrics(job)
    agent = metrics.utilization["support_agent"]
    assert (agent.held_minutes, agent.window_minutes, agent.open_intervals, agent.intervals) == (75.0, 90.0, 1, 3)
    # Incident 4 is unassigned but its 45-minute deadline (01:20) has passed: breached.
    assert (metrics.sla_breach.numerator, metrics.sla_breach.denominator, metrics.sla_breach.pending) == (2, 4, 0)
    assert metrics.first_response.censored == 1 and metrics.resolution.censored == 2
    assert metrics.backlog_at(_at(90)) == 1


def test_unassigned_incidents_before_their_deadline_are_pending_not_breached():
    # Window [00:00, 00:45]: incidents 1 and 2 are assigned within 45 minutes (2 at the
    # window end); 3 and 4 are still waiting and their deadlines (01:10, 01:20) are ahead.
    metrics = job_support_metrics(_small(triggers=3)[1])
    assert (metrics.sla_breach.numerator, metrics.sla_breach.denominator, metrics.sla_breach.pending) == (0, 2, 2)


def test_a_run_without_incidents_has_empty_metrics():
    metrics = job_support_metrics(_small(triggers=0)[1])
    assert metrics.volume == 0 and metrics.window_end == metrics.window_start
    assert metrics.first_response.mean is None and metrics.first_response.maximum is None
    assert metrics.escalation.value is None and metrics.sla_breach.value is None
    assert metrics.backlog == ((T0, 0),) and metrics.backlog_at(T0) == 0
    assert metrics.utilization["support_agent"].utilization is None


def test_all_incidents_breach_a_tight_deadline():
    metrics = job_support_metrics(_small(sla_delay="PT1M")[1])
    assert (metrics.sla_breach.numerator, metrics.sla_breach.denominator, metrics.sla_breach.value) == (4, 4, 1.0)


def test_metrics_are_recomputed_identically_from_persisted_data_after_restarts():
    store, _ = _run(workload=WORKLOAD)
    restarted, _ = _run(workload=WORKLOAD, restart=True)
    # A fresh job object over each store reads only what is persisted.
    first, second = job_support_metrics(_job(store)), job_support_metrics(_job(restarted))
    assert first == second
    assert first.volume == 60 and first.escalation.numerator > 0 and first.reopen.numerator > 0
    assert first.utilization["escalation_manager"].held_minutes > 0
    releases = [e for e in store.events() if e.name == RESERVATION_RELEASED]
    assigns = [e for e in store.events() if e.payload.get("trigger") == "assign"]
    agent = [e for e in releases if e.payload["resource_name"] == "support_agent"]
    # Every closed incident released its agent once per round.
    assert len(agent) == len(assigns) and all(e.entity_type == RESERVATION_TYPE for e in releases)


def test_a_tick_retried_after_a_crash_records_each_release_once(monkeypatch):
    from sose.core.resources import DurableResourceManager

    store = MemoryPersistence()
    job = _job(store)
    job.initialize({**SMALL_CONFIG}, workload=SMALL)
    for index in range(2):
        job.run_trigger(trigger_id=f"t{index}")
    original, crashed = DurableResourceManager.withdraw, []

    def crash_once(self, backend, request_id):
        if not crashed and self.reservation_for(request_id) is not None:
            crashed.append(request_id)
            raise RuntimeError("crash between the release record and the release")
        return original(self, backend, request_id)

    monkeypatch.setattr(DurableResourceManager, "withdraw", crash_once)
    with pytest.raises(RuntimeError, match="crash between"):
        job.run_trigger(trigger_id="t2")  # incident 1's agent is released at 00:45
    monkeypatch.undo()
    for index in range(2, 12):
        job = _job(store)
        job.run_trigger(trigger_id=f"t{index}", recover=index == 2)
    assert crashed
    releases = [e for e in store.events() if e.name == RESERVATION_RELEASED]
    assert len(releases) == len({e.event_id for e in releases}) == 4
    assert job_support_metrics(job) == _small_metrics()


# -- mutants -------------------------------------------------------------------

def test_first_response_derived_from_triage_misses_the_hand_checked_values(monkeypatch):
    monkeypatch.setattr(metrics_module, "FIRST_RESPONSE_TRIGGER", "triage")
    mutant = job_support_metrics(_small()[1])
    assert mutant.first_response.values != FIRST_RESPONSE
    assert mutant.first_response.values == (10.0, 0.0, 5.0, 10.0)
    assert mutant.sla_breach.numerator != 2


# -- offered load --------------------------------------------------------------

POISSON = {"arrival": {"kind": "poisson", "rate": 8.0}, "horizon": {"until": "PT24H"},
           "attributes": {"handle_minutes": {"kind": "uniform", "low": 10, "high": 40}}}
POISSON_CONFIG = {"tick_step": "PT1H", "support_agent_capacity": 6}


def _offered(workload=POISSON, seed=0, triggers=24, config=POISSON_CONFIG):
    _, job = _run(workload=workload, config={**config, "random_seed": seed}, triggers=triggers)
    return next(r for r in assess_job(job) if r.claim.claim.claim_id == OFFERED)


def test_offered_load_holds_across_a_seed_sample():
    results = [_offered(seed=seed) for seed in range(6)]
    pooled = pool_results([[r] for r in results])[OFFERED]
    assert (pooled.passed, pooled.failed, pooled.ineligible) == (6, 0, 0)
    claim = results[0].claim.claim
    # lambda*T = 8/h * 24 h = 192 cases; E[S] = 25 min, E[S^2] = 700 min^2; T = 1440 min.
    assert claim.expected == pytest.approx(192 * 25 / 1440)
    assert claim.comparison_rule.tolerance == pytest.approx(4 * (192 * 700) ** 0.5 / 1440)
    assert results[0].claim.unit == "erlangs"


def test_mutated_handle_times_fail_the_offered_load_claim(monkeypatch):
    original = driver_module.draw_attributes

    def inflated(*args, **kwargs):
        values = original(*args, **kwargs)
        return {**values, "handle_minutes": values["handle_minutes"] * 1.5}

    monkeypatch.setattr(driver_module, "draw_attributes", inflated)
    assert _offered().passed is False


def test_deterministic_arrivals_with_a_constant_handle_time_give_the_exact_product():
    workload = {"arrival": {"kind": "deterministic", "interval": "PT30M"}, "horizon": {"max_cases": 20},
                "attributes": {"handle_minutes": {"kind": "constant", "value": 12.5}}}
    result = _offered(workload, triggers=12)  # 12 h window, 20 cases, 250 minutes of work
    assert result.claim.claim.expected == pytest.approx(20 * 12.5 / 720)
    assert result.claim.claim.comparison_rule.tolerance < 1e-6
    assert result.passed is True


def test_the_default_handle_time_is_the_service_model_without_the_attribute():
    workload = {"arrival": {"kind": "deterministic", "interval": "PT30M"}, "horizon": {"max_cases": 20}}
    result = _offered(workload, triggers=12)
    assert result.claim.claim.expected == pytest.approx(20 * 30 / 720) and result.passed is True


@pytest.mark.parametrize("workload, triggers, reason", [
    (WORKLOAD, 24, "max_cases 60 can bind"),
    ({**POISSON, "arrival": {"kind": "poisson", "rate": 0.2}}, 24, "below the minimum"),
    ({"arrival": {"kind": "deterministic", "interval": "PT1H"}, "horizon": {"max_cases": 5},
      "attributes": {"handle_minutes": {"kind": "uniform", "low": 10, "high": 40}}}, 6, "below the minimum"),
    (POISSON, 0, "window is empty"),
])
def test_offered_load_without_enough_evidence_is_ineligible(workload, triggers, reason):
    result = _offered(workload, triggers=triggers)
    assert result.eligible is False and result.passed is None and reason in result.detail
