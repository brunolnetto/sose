"""#709: customer contacts of ITSM workload incidents and exact first-contact resolution."""
from __future__ import annotations

import dataclasses
from collections import Counter
from datetime import timedelta
from functools import lru_cache

import pytest

import sose.examples.itsm.contact_metrics as contact_metrics_module
import sose.examples.itsm.workload as workload_module
from sose.examples.itsm.contact_metrics import (
    DEFAULT_FCR_WINDOW,
    contact_metrics,
    job_contact_metrics,
)
from sose.examples.itsm.contacts import (
    CONTACT_RECEIVED,
    CONTACT_RESPONDED,
    CONTACT_TYPE,
    contact_id,
)
from sose.examples.itsm.workload_metrics import job_support_metrics
from sose.persistence.memory import MemoryPersistence
from sose.workload.decisions import decision_command_id
from sose.workload.ground_truth import assess_job
from sose.workload.observation import observe_job
from sose.workload.support import WorkloadRun
from tests.integration.sose.workload.test_itsm_support_metrics import SMALL, SMALL_CONFIG, T0, _at
from tests.integration.sose.workload.test_itsm_workload import (
    WORKLOAD,
    _data,
    _job,
    _run,
    _transitions,
)

CUSTOMER = {"customer": {"kind": "constant", "value": "acme"}}
# The SMALL run of the support metrics, with a customer identity, and a customer who
# always contacts again when still unanswered one tick boundary after being queued:
#   incident  contact 1 (initial)    contact 2 (follow_up)   assign  closed
#   1         00:05                  -                       00:15   00:45
#   2         00:15                  00:30                   00:45   01:15
#   3         00:25                  00:45                   01:15   01:45
#   4         00:35                  01:00                   01:45   02:15
CHASING = {**SMALL, "attributes": {**SMALL["attributes"], **CUSTOMER},
           "decisions": {**SMALL["decisions"], "follow_up": {"wait": 0.0}}}
PATIENT = {**CHASING, "decisions": {**SMALL["decisions"], "follow_up": {"follow_up": 0.0}}}


def _small(workload=CHASING, triggers=12, restart=False):
    return _run(workload=workload, config=SMALL_CONFIG, triggers=triggers, restart=restart)


@lru_cache(maxsize=1)
def _chasing():
    return _small()


def _contacts(store, name=CONTACT_RECEIVED):
    return sorted((e for e in store.events() if e.name == name), key=lambda e: e.event_id)


def _single(workload, triggers):
    one = {**PATIENT, "horizon": {"max_cases": 1}, "decisions": {**PATIENT["decisions"], **workload}}
    return _small(one, triggers=triggers)


def test_contacts_have_their_own_identity_and_link_to_incident_and_customer():
    store, _ = _chasing()
    received = _contacts(store)
    cases = {e.id: e for e in store.entities() if e.entity_type == workload_module.CASE_TYPE}
    assert len(received) == 7 and len(cases) == 4  # a follow-up is a contact, never a new incident
    for event in received:
        payload = event.payload
        assert event.entity_type == CONTACT_TYPE and event.entity_id == payload["contact_id"]
        assert payload["contact_id"] == contact_id(payload["incident_id"], payload["sequence"])
        assert payload["incident_id"] in cases and payload["customer_id"] == "acme"
        assert event.correlation_id == payload["incident_id"]
    assert len({e.entity_id for e in received}) == 7
    assert Counter(e.payload["reason"] for e in received) == {"initial": 4, "follow_up": 3}


def test_hand_checked_contact_timestamps_and_counts():
    metrics = job_contact_metrics(_chasing()[1])
    assert (metrics.window_start, metrics.window_end) == (T0, _at(180))
    assert (metrics.incidents, metrics.unlinked, metrics.per_incident) == (4, 0, (1, 2, 2, 2))
    assert metrics.contacts_per_incident == 1.75
    assert metrics.reasons == {"follow_up": 3, "initial": 4}
    # Every contact is answered at the incident's next assignment (not at triage).
    assert metrics.response.values == (10.0, 30.0, 15.0, 50.0, 30.0, 70.0, 45.0)
    assert metrics.response.censored == 0


def test_first_response_from_contacts_equals_the_incident_first_response():
    _, job = _chasing()
    contacts, support = job_contact_metrics(job), job_support_metrics(job)
    assert contacts.first_response.values == support.first_response.values == (10.0, 30.0, 50.0, 70.0)
    # Follow-ups wait in the queue like any other unassigned incident: the backlog is unchanged.
    assert support.backlog == job_support_metrics(_small(PATIENT)[1]).backlog


def test_fcr_counts_only_incidents_closed_with_their_single_contact():
    fcr = job_contact_metrics(_chasing()[1]).first_contact_resolution
    # Only incident 1 closed with one contact; no incident escalated or reopened, so the
    # proxy "no escalation and no reopen" would report 4 of 4.
    assert (fcr.numerator, fcr.denominator, fcr.pending, fcr.value, fcr.exact) == (1, 4, 0, 0.25, True)
    assert fcr.window == DEFAULT_FCR_WINDOW
    patient = job_contact_metrics(_small(PATIENT)[1])
    assert patient.per_incident == (1, 1, 1, 1)
    assert patient.first_contact_resolution.value == 1.0


def test_the_fcr_window_bounds_the_terminal_outcome():
    _, job = _small(PATIENT)
    # Incident 1 closes 40 minutes after its first contact, incident 4 after 100.
    assert job_contact_metrics(job, fcr_window=timedelta(minutes=40)).first_contact_resolution.numerator == 1
    tight = job_contact_metrics(job, fcr_window=timedelta(minutes=39)).first_contact_resolution
    assert (tight.numerator, tight.denominator) == (0, 4)
    assert job_contact_metrics(job, fcr_window=timedelta(minutes=100)).first_contact_resolution.value == 1.0
    with pytest.raises(ValueError, match="positive"):
        job_contact_metrics(job, fcr_window=timedelta(0))


def test_outcomes_not_known_by_the_window_end_are_pending():
    # Window [00:00, 00:30]: nothing has closed; incident 2's follow-up at 00:30 is known.
    fcr = job_contact_metrics(_small(triggers=2)[1]).first_contact_resolution
    assert (fcr.numerator, fcr.denominator, fcr.pending) == (0, 1, 2)
    patient = job_contact_metrics(_small(PATIENT, triggers=2)[1])
    assert patient.first_contact_resolution.denominator == 0 and patient.first_contact_resolution.value is None
    # Unanswered contacts are censored, not zero: incident 3 is still waiting at 00:30.
    assert (patient.response.values, patient.response.censored) == ((10.0,), 2)
    # A deadline passed without a closure is known: incident 1's (00:25) is, 2's and 3's are ahead.
    short = job_contact_metrics(_small(PATIENT, triggers=2)[1], fcr_window=timedelta(minutes=20))
    fcr = short.first_contact_resolution
    assert (fcr.numerator, fcr.denominator, fcr.pending, fcr.value) == (0, 1, 2, 0.0)


def test_records_after_the_observed_end_are_not_read():
    store, job = _chasing()
    observation = observe_job(job)
    early = contact_metrics(dataclasses.replace(observation, observed_until=_at(10)), store)
    # At 00:10 only incident 1 has arrived and been answered; incident 2 arrives at 00:15.
    assert (early.incidents, early.per_incident, early.response.values) == (1, (1,), ())
    assert early.response.censored == 1 and early.first_contact_resolution.pending == 1


def test_a_reopen_is_a_new_contact_and_history_is_kept():
    # One incident, reopened at every closure decision: resolved at 00:45 and 01:15.
    store, job = _single({"closure": {"close": 0.0}}, triggers=6)
    metrics = job_contact_metrics(job)
    received = sorted(_contacts(store), key=lambda e: e.payload["sequence"])
    assert [(e.payload["reason"], e.occurred_at) for e in received] == [
        ("initial", _at(5)), ("reopen", _at(45)), ("reopen", _at(75))]
    assert metrics.per_incident == (3,) and metrics.response.values == (10.0, 0.0, 0.0)
    fcr = metrics.first_contact_resolution
    assert (fcr.numerator, fcr.denominator) == (0, 1)
    # Reopen contacts are caused by the closure decision that reopened the incident.
    reopens = [e for e in _transitions(store) if e.payload["trigger"] == "reopen"]
    assert [e.causation_id for e in reopens] == [e.causation_id for e in received[1:]]
    # A longer run only appends: the earlier contact records are unchanged.
    longer, _ = _single({"closure": {"close": 0.0}}, triggers=8)
    assert set(map(repr, _contacts(store))) <= set(map(repr, _contacts(longer)))


def test_an_escalated_incident_closed_with_one_contact_is_resolved_on_first_contact():
    store, job = _single({"outcome": {"resolve": 0.0}}, triggers=8)
    assert Counter(e.payload["trigger"] for e in _transitions(store))["escalate"] == 1
    fcr = job_contact_metrics(job).first_contact_resolution
    assert (fcr.numerator, fcr.denominator, fcr.value) == (1, 1, 1.0)
    assert job_support_metrics(job).escalation.value == 1.0


def test_without_a_customer_identity_no_contact_is_modelled_and_fcr_is_not_exact():
    store, job = _run(workload=SMALL, config=SMALL_CONFIG, triggers=12)
    assert not [e for e in store.events() if e.entity_type == CONTACT_TYPE]
    triggers = Counter(e.payload["trigger"] for e in _transitions(store))
    assert triggers["follow_up"] == triggers["wait"] == 0
    metrics = job_contact_metrics(job)
    fcr = metrics.first_contact_resolution
    assert (metrics.unlinked, fcr.unlinked, fcr.exact, fcr.value) == (4, 4, False, None)
    assert metrics.contacts_per_incident is None and metrics.per_incident == ()


def test_a_missing_contact_record_makes_the_metrics_non_exact(monkeypatch):
    original = workload_module.record_contact

    def drop_first_incident(engine, case, **kwargs):
        if case.attributes["workload_index"] != 0:
            original(engine, case, **kwargs)

    monkeypatch.setattr(workload_module, "record_contact", drop_first_incident)
    metrics = job_contact_metrics(_small()[1])
    assert metrics.unlinked == 1 and metrics.incidents == 4
    assert metrics.first_contact_resolution.value is None and metrics.contacts_per_incident is None


def test_a_follow_up_contact_is_caused_by_its_decision():
    store, job = _run(workload={**WORKLOAD, "attributes": {**WORKLOAD["attributes"], **CUSTOMER}})
    follow_ups = [e for e in _contacts(store) if e.payload["reason"] == "follow_up"]
    decided = [e for e in _transitions(store) if e.payload["trigger"] == "follow_up"]
    assert follow_ups and len(follow_ups) == len(decided)
    assert {e.causation_id for e in follow_ups} == {e.causation_id for e in decided}
    for contact in follow_ups:
        point, visit = contact.payload["cause"].split(":")
        expected = decision_command_id(job.job_id, contact.payload["incident_id"], point, int(visit))
        assert point == "follow_up" and contact.causation_id == expected
    # Every contact of a closed incident was answered.
    assert len(_contacts(store, CONTACT_RESPONDED)) == len(_contacts(store))


def test_contacts_replay_identically_across_restarts():
    workload = {**WORKLOAD, "attributes": {**WORKLOAD["attributes"], **CUSTOMER}}
    store, _ = _run(workload=workload)
    restarted, restarted_job = _run(workload=workload, restart=True)
    assert _data(store) == _data(restarted)
    first = job_contact_metrics(_job(store))
    assert first == job_contact_metrics(_job(restarted)) == job_contact_metrics(restarted_job)
    assert first.reasons["follow_up"] > 0 and first.reasons["reopen"] > 0
    assert 0 < first.first_contact_resolution.value < 1 and first.unlinked == 0


def test_a_tick_retried_after_a_crash_records_each_contact_once(monkeypatch):
    store = MemoryPersistence()
    job = _job(store)
    job.initialize({**SMALL_CONFIG}, workload=CHASING)
    job.run_trigger(trigger_id="t0")
    job.run_trigger(trigger_id="t1")
    original, crashed = WorkloadRun.decide, []

    def crash_once(self, engine, case, point, **kwargs):
        if point == "follow_up" and not crashed:
            crashed.append(case.id)
            raise RuntimeError("crash between the contact record and the decision")
        return original(self, engine, case, point, **kwargs)

    monkeypatch.setattr(WorkloadRun, "decide", crash_once)
    with pytest.raises(RuntimeError, match="crash between"):
        job.run_trigger(trigger_id="t2")  # incident 2 follows up at 00:30
    monkeypatch.undo()
    for index in range(2, 12):
        job = _job(store)
        job.run_trigger(trigger_id=f"t{index}", recover=index == 2)
    assert crashed
    assert _contacts(store) == _contacts(_chasing()[0])
    assert job_contact_metrics(job) == job_contact_metrics(_chasing()[1])


def test_the_follow_up_decision_frequency_claim_holds():
    workload = {"arrival": {"kind": "poisson", "rate": 8.0}, "horizon": {"until": "PT24H"},
                "attributes": {"handle_minutes": {"kind": "uniform", "low": 10, "high": 40}, **CUSTOMER}}
    _, job = _run(workload=workload, config={"tick_step": "PT1H", "support_agent_capacity": 3}, triggers=24)
    results = {r.claim.claim.claim_id: r for r in assess_job(job)}
    claim = results["workload.mechanistic.decision.follow_up.follow_up"]
    assert claim.eligible and claim.passed is True
    assert all(r.passed is not False for r in results.values())


# -- mutants -------------------------------------------------------------------

def test_fcr_ignoring_repeat_contacts_misses_the_hand_checked_value(monkeypatch):
    monkeypatch.setattr(contact_metrics_module, "_fcr_outcome",
                        lambda contacts, closed_at, deadline, end: closed_at is not None)
    assert job_contact_metrics(_chasing()[1]).first_contact_resolution.value != 0.25


def test_responses_recorded_at_triage_miss_the_hand_checked_values(monkeypatch):
    original = workload_module._dispatch

    def respond_at_triage(engine, case, event):
        if event == "triage":
            workload_module.record_responses(engine, case, at=engine.context.clock.now)
        original(engine, case, event)

    monkeypatch.setattr(workload_module, "_dispatch", respond_at_triage)
    assert job_contact_metrics(_small()[1]).first_response.values != (10.0, 30.0, 50.0, 70.0)
