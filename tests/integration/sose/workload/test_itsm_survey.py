"""#746: synthetic CSAT and CES derived from persisted ITSM workload experience."""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import pytest

from sose.examples.itsm.contact_metrics import job_contact_metrics
from sose.examples.itsm.experience import incident_experiences
from sose.examples.itsm.survey import job_survey_metrics, survey_metrics
from sose.survey import SurveyContractError
from sose.workload.observation import observe_job
from tests.integration.sose.workload.test_itsm_contacts import CHASING, CUSTOMER, _small
from tests.integration.sose.workload.test_itsm_support_metrics import SMALL, SMALL_CONFIG, _at
from tests.integration.sose.workload.test_itsm_workload import WORKLOAD, _data, _run, _transitions

# SMALL with a customer who always follows up (see test_itsm_contacts):
#   incident  arrive  assign  resolved  closed  contacts
#   1         00:05   00:15   00:45     00:45   1
#   2         00:15   00:45   01:15     01:15   2
#   3         00:25   01:15   01:45     01:45   2
#   4         00:35   01:45   02:15     02:15   2
# SLA 45 minutes: incidents 3 and 4 breach it.
RESOLUTION_HOURS = (40 / 60, 1.0, 80 / 60, 100 / 60)
CLOSED = (45, 75, 105, 135)
# Every incident escalates once; reopens are sampled.
ROUGH = {**WORKLOAD, "attributes": {**WORKLOAD["attributes"], **CUSTOMER},
         "decisions": {"outcome": {"resolve": 0.0}, "closure": {"reopen": 0.4}}}


@lru_cache(maxsize=1)
def _chasing():
    store, job = _small(CHASING)
    return store, job, job_survey_metrics(job)


@lru_cache(maxsize=1)
def _rough():
    store, job = _run(workload=ROUGH, triggers=160)
    return store, job, job_survey_metrics(job)


def _by_incident(result):
    return {r.subject.case_id: r for r in result.responses}


def test_hand_checked_signals_population_and_logical_time():
    _, job, metrics = _chasing()
    order = [case.case_id for case in observe_job(job).cases]
    csat, ces = _by_incident(metrics.csat), _by_incident(metrics.ces)
    assert list(csat) == list(ces) == order
    assert [csat[c].signals for c in order] == [
        {"escalated": 0.0, "reopened": 0.0, "resolution_hours": hours, "sla_breached": breached}
        for hours, breached in zip(RESOLUTION_HOURS, (0.0, 0.0, 1.0, 1.0), strict=True)
    ]
    assert [ces[c].signals for c in order] == [
        {"escalated": 0.0, "reopened": 0.0, "repeat_contacts": repeat} for repeat in (0.0, 1.0, 1.0, 1.0)
    ]
    # observed_at_us is the logical closure instant, never a wall clock.
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    assert [csat[c].observed_at_us for c in order] == [
        (_at(m) - epoch) // timedelta(microseconds=1) for m in CLOSED
    ]
    assert {r.subject.respondent_id for r in metrics.csat.responses} == {"acme"}
    assert (metrics.window_start, metrics.window_end) == (_at(0), _at(180))
    for result in (metrics.csat, metrics.ces):
        coverage = result.coverage
        assert (coverage.incidents, coverage.eligible, coverage.open, coverage.without_customer) == (4, 4, 0, 0)
        assert coverage.responded + coverage.non_response == 4 and coverage.exact
        assert result.root_seed == 210  # the workload seed resolved from the job's random_seed
        assert {r.provenance.root_seed for r in result.responses} == {210}


def test_the_sla_signal_uses_the_job_deadline():
    _, job = _run(workload=CHASING, config={**SMALL_CONFIG, "sla_delay": "PT30M"}, triggers=12)
    flags = [r.signals["sla_breached"] for r in job_survey_metrics(job).csat.responses]
    # A first response exactly at the deadline (incident 2, 30 minutes) meets it.
    assert flags == [0.0, 0.0, 1.0, 1.0]
    _, job = _run(workload=CHASING, config={**SMALL_CONFIG, "sla_delay": "PT75M"}, triggers=12)
    assert [r.signals["sla_breached"] for r in job_survey_metrics(job).csat.responses] == [0.0] * 4


def test_signals_match_the_persisted_escalations_and_reopens():
    store, _, metrics = _rough()
    transitions = _transitions(store)
    reopened = {e.entity_id for e in transitions if e.payload["trigger"] == "reopen"}
    escalated = {e.entity_id for e in transitions if e.payload["trigger"] == "escalate"}
    assert reopened and len(metrics.csat.responses) == metrics.csat.coverage.eligible > 30
    for response in metrics.csat.responses:
        case = response.subject.case_id
        assert response.signals["escalated"] == 1.0 == float(case in escalated)
        assert response.signals["reopened"] == float(case in reopened)
    repeat = {r.subject.case_id: r.signals["repeat_contacts"] for r in metrics.ces.responses}
    # A reopen is a new contact (#709); the CES signal counts it.
    assert all(repeat[case] >= 1 for case in reopened if case in repeat)
    assert metrics.csat.metric is not None and metrics.ces.metric is not None


def test_runs_without_customer_identity_have_no_survey_population():
    _, job = _run(workload=SMALL, config=SMALL_CONFIG, triggers=12)
    metrics = job_survey_metrics(job)
    for result in (metrics.csat, metrics.ces):
        assert result.responses == () and result.metric is None and result.summary is None
        assert (result.coverage.without_customer, result.coverage.eligible) == (4, 0)
    assert metrics.csat_top_two_box is None and metrics.ces_mean is None


def test_open_incidents_are_not_yet_eligible():
    # Window [00:00, 00:30]: nothing is closed.
    metrics = job_survey_metrics(_small(CHASING, triggers=2)[1])
    assert (metrics.csat.coverage.incidents, metrics.csat.coverage.open, metrics.csat.coverage.eligible) == (3, 3, 0)


def test_same_seed_same_responses_after_restart_and_another_seed_differs():
    _, _, metrics = _chasing()
    _, restarted = _small(CHASING, restart=True)
    again = job_survey_metrics(restarted)
    for first, second in ((metrics.csat, again.csat), (metrics.ces, again.ces)):
        assert [r.model_dump_json() for r in first.responses] == [r.model_dump_json() for r in second.responses]
    # SMALL's paths are forced, so another seed keeps the experience and changes only the draws.
    _, other = _run(workload=CHASING, config={**SMALL_CONFIG, "random_seed": 211}, triggers=12)
    reseeded = job_survey_metrics(other)
    assert [r.signals for r in reseeded.csat.responses] == [r.signals for r in metrics.csat.responses]
    assert {r.provenance.root_seed for r in reseeded.csat.responses} == {211}
    # Same draw keys (logical identity), other uniforms: other answers.
    assert [r.provenance.draw_key for r in reseeded.csat.responses] == [
        r.provenance.draw_key for r in metrics.csat.responses]
    assert [(r.status, r.score) for r in reseeded.csat.responses] != [
        (r.status, r.score) for r in metrics.csat.responses]


def test_responses_are_a_projection_and_leave_the_store_and_fcr_unchanged():
    store, job = _small(CHASING)
    before, fcr = _data(store), job_contact_metrics(job)
    metrics = job_survey_metrics(job)
    assert _data(store) == before
    assert job_contact_metrics(job) == fcr
    assert not [e for e in store.events() if e.name.startswith("survey")]
    assert (metrics.csat.evidence, metrics.csat.parameter_status) == ("synthetic", "assumed")
    assert metrics.csat_top_two_box == metrics.csat.metric and metrics.ces_mean == metrics.ces.metric


def test_an_unresolved_workload_seed_is_refused():
    _, job = _small(CHASING)
    observation = observe_job(job)
    unseeded = dataclasses.replace(observation, spec=observation.spec.model_copy(update={"seed": None}))
    with pytest.raises(SurveyContractError, match="seed"):
        survey_metrics(unseeded, job.domain_persistence, sla_delay=timedelta(minutes=45))


def test_experiences_ignore_records_after_the_window_end():
    store, job = _small(CHASING)
    observation = observe_job(job)
    early = dataclasses.replace(observation, observed_until=_at(50))
    experiences = incident_experiences(early, store, sla_delay=timedelta(minutes=45))
    assert [e.closed for e in experiences] == [True, False, False, False]
    assert [e.contacts for e in experiences] == [1, 2, 2, 1]
    # Incidents arriving after the window end are outside the population.
    before = dataclasses.replace(observation, observed_until=_at(10))
    assert len(incident_experiences(before, store, sla_delay=timedelta(minutes=45))) == 1
