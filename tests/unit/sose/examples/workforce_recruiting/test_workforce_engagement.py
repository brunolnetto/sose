"""#748: synthetic employee engagement from workforce experience (#745 contract)."""

from __future__ import annotations

import json
from datetime import timedelta
from functools import lru_cache
from importlib.resources import files

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting import engagement as eng
from sose.examples.workforce_recruiting.engagement import (
    SIGNAL_EVENTS,
    SIGNALS,
    EmployeeTimeline,
    Experience,
    classify,
    engagement,
    engagement_metrics,
    job_engagement_metrics,
    load_model,
    missing_signals,
    signals_for,
)
from sose.examples.workforce_recruiting.foundation import ORIGIN
from sose.examples.workforce_recruiting.observability import EXPERIENCE_EVENTS, ExperienceEvent
from sose.jobs.runner import SimulationJob
from sose.organizational.domain_reference_ground_truth import GroundTruthKind
from sose.persistence.memory import MemoryPersistence
from sose.survey import (
    InstrumentKind,
    RespondentRole,
    SurveyContractError,
    check_claim_kind,
    draw_key,
    parse_model,
)

DAY = timedelta(days=1)
DEFINITION = metric_domain_catalog().get("workforce_recruiting")
# Canonical timeline (default config): hire day 9, onboarded day 14, sick days 17-19,
# role change day 24, resignation day 34, exit day 41; the job ends on day 45.
HIRE, ONBOARDED, SICK, BACK = (ORIGIN + n * DAY for n in (9, 14, 17, 19))
RESIGN, EXIT, END = (ORIGIN + n * DAY for n in (34, 41, 45))


def _job(config=None, triggers=45, job_id="workforce-engagement"):
    store = MemoryPersistence()
    job = SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config or {})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


@lru_cache(maxsize=1)
def _canonical():
    return _job()


def _metrics(job, *, start=ORIGIN, end=END, seed=734, model=None):
    return engagement_metrics(job.domain_persistence, start=start, end=end, root_seed=seed,
                              model=model, owner_id=job.job_id)


def _timeline(employee="e", *, onboarding=5.0, sick=(), vacation=(), roles=0, exit_at=None,
              notice=None):
    """A timeline shaped like ``employee_experience`` (events in time order)."""
    events = [ExperienceEvent(ORIGIN, "hire", "analyst"),
              ExperienceEvent(ORIGIN + onboarding * DAY, "complete_onboarding")]
    for kind, spells in (("sickness", sick), ("vacation", vacation)):
        for begin, end in spells:
            events.append(ExperienceEvent(ORIGIN + begin * DAY, "start_absence", kind))
            if end is not None:
                events.append(ExperienceEvent(ORIGIN + end * DAY, "end_absence"))
    events += [ExperienceEvent(ORIGIN + (20 + n) * DAY, "change_role", "x") for n in range(roles)]
    if notice is not None:
        events.append(ExperienceEvent(ORIGIN + notice * DAY, "resign", "voluntary"))
    if exit_at is not None:
        events.append(ExperienceEvent(ORIGIN + exit_at * DAY, "separate"))
    return EmployeeTimeline(employee, tuple(sorted(events, key=lambda e: e.occurred_at)))


def _record(response):
    return response.model_dump(mode="json")


# --- model and contract binding ----------------------------------------------------------


def test_the_packaged_model_surveys_employees_with_assumed_parameters():
    model = load_model()
    instrument = model.instrument
    assert instrument.kind is InstrumentKind.ENGAGEMENT
    assert instrument.respondent_role is RespondentRole.EMPLOYEE
    assert (instrument.population.domain, instrument.population.entity_type) == (
        "workforce_recruiting", "workforce_employee")
    assert (instrument.scale.low, instrument.scale.high) == (1, 5)
    assert model.parameter_status == "assumed" and "ASSUMED" in model.rationale
    assert (model.model_id, model.model_version) == ("workforce-employee-engagement", "1.0")
    assert missing_signals(model) == ()
    with pytest.raises(SurveyContractError):
        check_claim_kind(GroundTruthKind.EMPIRICAL)


def test_signals_read_only_modelled_experience_events_and_never_exit_or_notice():
    model = load_model()
    assert set(SIGNALS) == set(SIGNAL_EVENTS) == {s.name for s in model.signals}
    read = {event for events in SIGNAL_EVENTS.values() for event in events}
    assert read <= set(EXPERIENCE_EVENTS)
    assert read.isdisjoint({"resign", "dismiss", "separate"})
    # The lifecycle state (on_leave aside, which only drives non-response) is no score term.
    assert "on_leave" not in model.score.terms and set(model.response.terms) == {"on_leave"}


# --- canonical job: hand-checked experience --------------------------------------------------


def test_a_canonical_leaver_is_surveyed_at_exit_with_hand_checked_signals():
    result = job_engagement_metrics(_canonical())
    (response,) = result.responses
    assert response.signals == {"onboarding_days": 5.0, "unplanned_absence_days": 2.0,
                                "role_changes": 1.0, "on_leave": 0.0}
    assert response.observed_at_us == int(EXIT.timestamp() * 1_000_000)
    assert response.subject.respondent_id == response.subject.case_id
    assert response.provenance.root_seed == 734 and response.provenance.synthetic
    coverage = result.coverage
    assert (coverage.units, coverage.eligible, coverage.leavers, coverage.unavailable) == (
        1, 1, 1, 0)
    assert coverage.responded + coverage.non_response == coverage.eligible
    assert result.evidence == "synthetic" and result.parameter_status == "assumed"
    assert result.derivable and result.window_end == END
    assert result.metric == (response.score if response.score is not None else None)


@pytest.mark.parametrize("end, reason", [(HIRE - DAY, None), (ONBOARDED - DAY, "onboarding")])
def test_employees_not_hired_or_still_onboarding_are_outside_the_population(end, reason):
    result = _metrics(_canonical(), end=end)
    assert result.responses == () and result.metric is None and result.summary is None
    assert result.coverage.units == (0 if reason is None else 1)
    assert result.coverage.excluded == {"onboarding": int(reason == "onboarding"),
                                        "exited_before_window": 0}


def test_an_employee_who_exited_before_the_window_is_counted_not_surveyed():
    result = _metrics(_canonical(), start=EXIT, end=END)
    assert result.coverage.excluded["exited_before_window"] == 1
    assert result.coverage.eligible == 0 and result.responses == ()


def test_an_employee_on_sick_leave_at_the_window_end_counts_the_time_so_far():
    (response,) = _metrics(_canonical(), end=SICK + DAY).responses
    assert response.signals["on_leave"] == 1.0
    assert response.signals["unplanned_absence_days"] == 1.0
    assert response.signals["role_changes"] == 0.0
    (back,) = _metrics(_canonical(), end=BACK + DAY).responses
    assert (back.signals["on_leave"], back.signals["unplanned_absence_days"]) == (0.0, 2.0)


def test_planned_absence_is_not_unplanned_time():
    job = _job({"absence_kind": "vacation"}, triggers=20)
    (response,) = _metrics(job, end=SICK + DAY).responses
    assert (response.signals["on_leave"], response.signals["unplanned_absence_days"]) == (1.0, 0.0)


def test_engagement_is_not_a_copy_of_employment_state():
    """Mutant guard: notice given (``serving_notice``) versus none (``active``) with the same
    experience gives the same record; resignation and exit are not signals."""
    window_end = RESIGN + 2 * DAY
    staying = _metrics(_job({"separation": "none"}, triggers=37), end=window_end)
    leaving = _metrics(_job({"separation": "resignation"}, triggers=37), end=window_end)
    assert [_record(r) for r in staying.responses] == [_record(r) for r in leaving.responses]
    timeline = _timeline(sick=[(8, 10)], roles=1)
    with_exit = _timeline(sick=[(8, 10)], roles=1, notice=30, exit_at=40)
    a = engagement(load_model(), [timeline], start=ORIGIN, end=ORIGIN + 35 * DAY, root_seed=1)
    b = engagement(load_model(), [with_exit], start=ORIGIN, end=ORIGIN + 35 * DAY, root_seed=1)
    assert [_record(r) for r in a.responses] == [_record(r) for r in b.responses]


# --- population rules on domain-shaped timelines ---------------------------------------------


def test_classify_applies_the_declared_survey_instant():
    start, end = ORIGIN + 2 * DAY, ORIGIN + 30 * DAY
    assert classify(_timeline(exit_at=2), start=start, end=end) == "exited_before_window"
    assert classify(_timeline(onboarding=31), start=start, end=end) == "onboarding"
    assert classify(_timeline(onboarding=8, exit_at=7), start=start, end=end) == "onboarding"
    leaver = classify(_timeline(exit_at=12), start=start, end=end)
    assert isinstance(leaver, Experience) and leaver.left
    assert leaver.surveyed_at == ORIGIN + 12 * DAY
    stayer = classify(_timeline(exit_at=31), start=start, end=end)
    assert isinstance(stayer, Experience) and not stayer.left and stayer.surveyed_at == end


def test_leavers_stay_in_the_denominator():
    """Mutant guard against survivorship: leavers are eligible and get a record."""
    timelines = [_timeline(f"e{n}", exit_at=10 + n if n % 2 else None) for n in range(40)]
    result = engagement(load_model(), timelines, start=ORIGIN, end=ORIGIN + 60 * DAY,
                        root_seed=3)
    assert result.coverage.eligible == 40 and result.coverage.leavers == 20
    assert len(result.responses) == 40
    assert sum(r.score is None for r in result.responses) == result.coverage.non_response


def test_non_response_is_explicit_and_never_imputed():
    timelines = [_timeline(f"e{n}", sick=[(6, None)] if n % 2 else ()) for n in range(200)]
    result = engagement(load_model(), timelines, start=ORIGIN, end=ORIGIN + 30 * DAY,
                        root_seed=11)
    scores = [r.score for r in result.responses if r.score is not None]
    non = [r for r in result.responses if r.status == "non_response"]
    assert non and all(r.score is None for r in non)
    assert result.coverage.responded == len(scores)
    assert result.coverage.responded + result.coverage.non_response == 200
    assert result.metric == pytest.approx(sum(scores) / len(scores))
    assert result.summary.non_response_imputed is False
    assert result.coverage.response_rate == pytest.approx(len(scores) / 200)


def test_an_unknown_absence_kind_makes_the_metric_unavailable():
    bad = EmployeeTimeline("e", (ExperienceEvent(ORIGIN, "hire", "a"),
                                 ExperienceEvent(ORIGIN + DAY, "complete_onboarding"),
                                 ExperienceEvent(ORIGIN + 2 * DAY, "start_absence", None)))
    result = engagement(load_model(), [bad, _timeline("f")], start=ORIGIN,
                        end=ORIGIN + 9 * DAY, root_seed=1)
    assert result.coverage.unavailable == 1 and not result.coverage.exact
    assert len(result.responses) == 1 and result.metric is None


def test_a_model_needing_unmodelled_experience_is_not_derivable():
    document = json.loads(files("sose.examples.workforce_recruiting").joinpath(
        "engagement_models", eng.ENGAGEMENT_MODEL).read_text(encoding="utf-8"))
    document["signals"].append({"name": "training_hours", "source": "training records",
                                "kind": "duration", "unit": "hour"})
    document["score"]["terms"]["training_hours"] = {"coefficient": 0.2, "effect": "positive"}
    model = parse_model(document)
    assert missing_signals(model) == ("training_hours",)
    result = job_engagement_metrics(_canonical(), model=model)
    assert not result.derivable and result.missing_signals == ("training_hours",)
    assert result.responses == () and result.metric is None
    assert result.coverage.unavailable == result.coverage.eligible == 1
    experience = classify(_timeline(), start=ORIGIN, end=ORIGIN + 9 * DAY)
    with pytest.raises(SurveyContractError, match="does not model signals"):
        signals_for(model, experience)


# --- mechanism, determinism and errors -------------------------------------------------------


def _population(size=3000):
    return [_timeline(f"e{n}", onboarding=2 + n % 9, sick=[(12, 12 + n % 7)] if n % 3 else (),
                      roles=n % 2) for n in range(size)]


def test_experience_moves_the_distribution():
    """Mutant guard: a score drawn without reading experience would not differ here."""
    model = load_model()
    good = model.category_probabilities({"onboarding_days": 2, "unplanned_absence_days": 0,
                                         "role_changes": 1, "on_leave": 0})
    bad = model.category_probabilities({"onboarding_days": 20, "unplanned_absence_days": 15,
                                        "role_changes": 0, "on_leave": 0})
    mean = [sum((k + 1) * p for k, p in enumerate(probs)) for probs in (good, bad)]
    assert mean[0] > mean[1] + 1.0


def test_observed_scores_follow_the_closed_form_model():
    """MECHANISTIC: score frequencies and MAR response rates agree with the model."""
    model = load_model()
    end = ORIGIN + 40 * DAY
    result = engagement(model, _population(), start=ORIGIN, end=end, root_seed=20261206)
    responded = [r for r in result.responses if r.score is not None]
    for category in range(5):
        observed = sum(r.score == category + 1 for r in responded) / len(responded)
        expected = sum(model.category_probabilities(r.signals)[category]
                       for r in responded) / len(responded)
        assert observed == pytest.approx(expected, abs=0.03)
    expected_rate = sum(model.response_probability(r.signals) for r in result.responses)
    assert result.coverage.responded == pytest.approx(expected_rate, rel=0.05)


def test_same_seed_and_config_reproduce_records_in_any_order():
    population = _population(300)
    end = ORIGIN + 40 * DAY
    first = engagement(load_model(), population, start=ORIGIN, end=end, root_seed=5)
    again = engagement(load_model(), reversed(population), start=ORIGIN, end=end, root_seed=5)
    other = engagement(load_model(), population, start=ORIGIN, end=end, root_seed=6)
    assert sorted(map(str, map(_record, first.responses))) == sorted(
        map(str, map(_record, again.responses)))
    assert first.summary == again.summary
    assert [r.score for r in first.responses] != [r.score for r in other.responses]
    assert job_engagement_metrics(_canonical()).responses == job_engagement_metrics(
        _canonical()).responses


def test_a_new_parameter_version_shares_draws_but_not_identity():
    document = json.loads(load_model().canonical_json())
    document["model_version"] = "1.1"
    revised = parse_model(document)
    timeline = [_timeline()]
    end = ORIGIN + 9 * DAY
    (old,) = engagement(load_model(), timeline, start=ORIGIN, end=end, root_seed=1).responses
    (new,) = engagement(revised, timeline, start=ORIGIN, end=end, root_seed=1).responses
    assert old.provenance.draw_key == new.provenance.draw_key
    assert old.response_id != new.response_id
    assert old.provenance.parameters_hash != new.provenance.parameters_hash
    assert draw_key(revised, new.subject) == new.provenance.draw_key


def test_computing_engagement_writes_nothing():
    job = _canonical()
    store = job.domain_persistence
    before = (len(store.events()), sorted((e.id, e.version) for e in store.entities()))
    job_engagement_metrics(job)
    assert (len(store.events()), sorted((e.id, e.version) for e in store.entities())) == before


def test_invalid_windows_seeds_and_jobs_are_refused():
    with pytest.raises(SurveyContractError, match="precedes"):
        engagement(load_model(), [], start=END, end=ORIGIN, root_seed=1)
    with pytest.raises(SurveyContractError, match="non-negative"):
        engagement(load_model(), [], start=ORIGIN, end=END, root_seed=-1)
    job = SimulationJob(job_id="never", definition=DEFINITION, persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    with pytest.raises(SurveyContractError, match="not initialized"):
        job_engagement_metrics(job)
