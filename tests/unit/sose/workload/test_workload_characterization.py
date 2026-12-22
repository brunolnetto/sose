"""#906: multi-seed statistical characterization of workload configurations.

The default suite runs the fixed ``CI_SEEDS`` of ITSM and Fleet once, a planted
bias for the power check, and a two-seed rerun for byte identity. The
``SCALE_SEEDS`` run is marked ``slow``.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from functools import cache, lru_cache

import pytest

from sose.examples import workload_characterization as profiles
from sose.examples.workload_characterization import CI_SEEDS, FLEET, ITSM, SCALE_SEEDS
from sose.examples.workload_characterization_runner import characterize, observe_seed
from sose.workload import characterization as harness
from sose.workload import characterization_samples as samples
from sose.workload.characterization import Characterization, render_json, render_markdown
from sose.workload.decisions import DecisionPoint
from sose.workload.spec import WorkloadSpec

ITSM_TESTED = {"arrivals.total", "arrivals.dispersion", "decision.closure.shares",
               "decision.follow_up.shares", "decision.outcome.shares", "service.values",
               "service.durations"}
BIAS = {"decisions": {"outcome": {"resolve": 0.6, "escalate": 0.4}}}


@cache
def _ci(profile_name):
    return characterize({"itsm": ITSM, "fleet": FLEET}[profile_name], CI_SEEDS)


@lru_cache(maxsize=1)
def _observation():
    return observe_seed(ITSM, 1)


def _by_name(data):
    return {q["name"]: q for q in data["quantities"]}


def _report(observations, profile=ITSM):
    return _by_name(harness.report(profile, observations))


# -- the CI characterization -----------------------------------------------------

def test_itsm_passes_every_test_and_names_source_and_test():
    data = _ci("itsm")
    quantities = _by_name(data)
    assert data["verdict"] == "pass" and data["seeds"] == list(CI_SEEDS)
    tested = {name for name, q in quantities.items() if q["statistical"]}
    assert tested == ITSM_TESTED and data["statistical_tests"] == 7
    assert data["alpha_per_test"] == pytest.approx(0.01 / 7)
    for q in quantities.values():
        if q["verdict"] != "not_derivable":
            assert q["sources"] and all(s.startswith("workload.mechanistic.") for s in q["sources"])
            assert q["test"] != "none" and q["verdict"] == "pass" and q["p_value"] is not None
            assert q["p_value"] > data["alpha_per_test"] and q["power"]["power"] == 0.9
    assert quantities["decision.outcome.shares"]["sources"] == [
        "workload.mechanistic.decision.outcome.escalate", "workload.mechanistic.decision.outcome.resolve"]
    assert quantities["decision.outcome.shares"]["expected"] == {"escalate": 0.2, "resolve": 0.8}
    durations = quantities["service.durations"]
    assert durations["observed"]["unfinished"] == 0 and durations["observed"]["n"] >= 100
    assert durations["observed"]["min"] >= 10 and durations["observed"]["max"] <= 40
    assert quantities["duration.escalation"]["verdict"] == "not_derivable"


def test_fleet_contributes_arrivals_only_and_says_so():
    data = _ci("fleet")
    quantities = _by_name(data)
    assert data["verdict"] == "pass" and data["statistical_tests"] == 2
    assert {n for n, q in quantities.items() if q["statistical"]} == {"arrivals.total", "arrivals.dispersion"}
    assert not any(name.startswith("decision.") for name in quantities)
    assert quantities["service.durations"]["reason"] == "the domain declares no service model"
    assert "Fleet contributes arrivals only" in data["notes"][0]
    assert "Fleet contributes arrivals only" in render_markdown(data)


def test_a_planted_share_bias_is_detected_at_the_ci_scale():
    data = characterize(ITSM, CI_SEEDS, generated={**ITSM.workload, **BIAS})
    quantities = _by_name(data)
    outcome = quantities["decision.outcome.shares"]
    assert data["verdict"] == "reject" and outcome["verdict"] == "reject"
    assert outcome["expected"] == {"escalate": 0.2, "resolve": 0.8}  # expectations from the reference
    assert outcome["observed"]["shares"]["escalate"] > 0.3
    # The shift (0.2) is above the minimum detectable shift at 0.9 power stated in the report.
    assert outcome["power"]["share_shift"] < 0.2
    assert data["generated_workload"]["decisions"] == BIAS["decisions"]
    rejected = {n for n, q in quantities.items() if q["verdict"] == "reject"}
    assert rejected == {"decision.outcome.shares"}


def test_a_fixed_seed_list_gives_byte_identical_reports():
    first, second = characterize(ITSM, (3, 4)), characterize(ITSM, (3, 4))
    assert render_json(first) == render_json(second)
    assert render_markdown(first) == render_markdown(second)
    assert json.loads(render_json(first)) == first
    assert render_markdown(first).startswith("# Workload characterization: itsm (itsm)")


# -- one quantity at a time, on one stored run ------------------------------------

def _spec(**update):
    return WorkloadSpec.model_validate({**_observation().spec.model_dump(mode="json"), **update})


def test_fixed_arrivals_are_an_exact_count_and_a_cap_is_not_derivable():
    observation = _observation()
    fixed = replace(observation, spec=_spec(arrival={"kind": "deterministic", "interval": "PT1H"}))
    quantities = _report([fixed])
    assert quantities["arrivals.total"]["test"] == "exact count"
    assert quantities["arrivals.total"]["verdict"] == "reject"  # 8 configured, the run stored more
    assert quantities["arrivals.dispersion"]["reason"] == "arrivals are not a Poisson process"
    capped = replace(observation, spec=_spec(horizon={"until": "PT8H", "max_cases": 500}))
    assert _report([capped])["arrivals.total"]["reason"] == "horizon.max_cases can truncate the Poisson count"
    schedule = [f"PT{minute}M" for minute in range(1, observation.created + 1)]
    exact = replace(observation, spec=_spec(arrival={"kind": "schedule", "at": schedule}))
    assert _report([exact])["arrivals.total"]["verdict"] == "pass"


def test_too_little_evidence_is_insufficient_not_a_pass():
    observation = _observation()
    quantities = _report([observation])
    assert quantities["decision.outcome.shares"]["verdict"] == "insufficient"  # one seed: E[escalate] < 5
    few = replace(observation, cases=observation.cases[:5])
    assert _report([few])["service.values"]["verdict"] == "insufficient"
    later = replace(observation, observed_until=observation.observed_until - timedelta(hours=5))
    assert _report([observation, later])["arrivals.dispersion"]["verdict"] == "insufficient"
    aggregate = harness.report(ITSM, [observation])
    assert aggregate["verdict"] == "insufficient"  # nothing rejects, but evidence is missing
    assert "not_derivable" in {q["verdict"] for q in aggregate["quantities"]}
    sparse = _report([observation, replace(observation, spec=observation.spec)], replace(ITSM, arrival_bins=8))
    assert "per interval 3 is below 5" in sparse["arrivals.dispersion"]["reason"]
    empty = _report([replace(observation, cases=())])
    assert empty["arrivals.dispersion"]["reason"] == "no arrival observed"
    assert empty["arrivals.total"]["verdict"] == "reject" and empty["service.values"]["observed"] == {"n": 0}


def test_shares_without_a_mechanistic_expectation_are_not_derivable():
    observation = _observation()
    point = observation.support.decision_points["outcome"]
    support = replace(observation.support, decision_points={
        **observation.support.decision_points, "outcome": replace(point, always_enabled=False)})
    assert "may be disabled" in _report([replace(observation, support=support)])[
        "decision.outcome.shares"]["reason"]
    zero = replace(observation, spec=_spec(decisions={"outcome": {"resolve": 0.0, "escalate": 0.0}}))
    assert _report([zero])["decision.outcome.shares"]["reason"] == "the decision weights are dynamic or all zero"


def test_a_zero_weight_is_an_exact_check_and_the_live_events_are_still_tested():
    observation = _observation()
    forced = replace(observation, spec=_spec(decisions={"outcome": {"escalate": 0.0}}))
    assert _report([forced])["decision.outcome.shares"]["verdict"] == "reject"  # escalations happened
    counts = observation.decisions["outcome"]
    never = replace(forced, decisions={**observation.decisions,
                                       "outcome": {"resolve": sum(counts.values()), "escalate": 0}})
    quantity = _report([never])["decision.outcome.shares"]
    assert (quantity["verdict"], quantity["statistical"]) == ("pass", False)
    # Three candidates, one disabled: the other two are tested against their renormalized weights.
    point = DecisionPoint("outcome", frozenset({"resolve", "escalate", "close"}), always_enabled=True)
    support = replace(observation.support, decision_points={"outcome": point})
    three = replace(never, support=support, spec=_spec(decisions={"outcome": {"close": 0.0}}),
                    decisions={"outcome": {"resolve": 400, "escalate": 100, "close": 0}})
    quantity = _report([three])["decision.outcome.shares"]
    chosen = replace(three, decisions={"outcome": {"resolve": 400, "escalate": 100, "close": 3}})
    assert _report([chosen])["decision.outcome.shares"]["verdict"] == "reject"
    assert (harness.report(ITSM, [chosen])["statistical_tests"]
            == harness.report(ITSM, [three])["statistical_tests"])  # m does not see the counts
    assert quantity["test"].startswith("chi-square") and quantity["verdict"] == "pass"
    assert quantity["statistic"] == pytest.approx(0.0) and quantity["power"] is None


def test_constant_or_undeclared_service_is_an_exact_check():
    observation = _observation()
    constant = replace(observation, spec=_spec(attributes={
        "handle_minutes": {"kind": "constant", "value": 30}}))
    quantities = _report([constant])
    assert quantities["service.values"]["verdict"] == "reject"  # the run drew uniform values
    assert quantities["service.durations"]["test"] == "exact: every value equals the constant"
    cases = tuple(replace(c, entity=replace(c.entity, attributes={
        k: v for k, v in c.entity.attributes.items() if k != "handle_minutes"})) for c in observation.cases)
    default = replace(observation, cases=cases, spec=_spec(attributes={}))
    assert _report([default])["service.values"]["verdict"] == "pass"  # the domain default, 30 minutes


def test_service_without_a_model_a_distribution_or_a_probe():
    observation = _observation()
    categorical = replace(observation, spec=_spec(attributes={
        "handle_minutes": {"kind": "categorical", "weights": {"10": 1.0}}}))
    assert _report([categorical])["service.values"]["reason"] == (
        "the service attribute has no derivable distribution")
    unprobed = replace(ITSM, service_probe=None)
    assert _report([observation], unprobed)["service.durations"]["reason"] == (
        "no transition is declared to last exactly the service")


def test_a_service_round_that_never_ends_is_rejected():
    observation = _observation()
    cases = tuple(replace(c, transitions=tuple(e for e in c.transitions if e.payload.get("trigger") != "work"))
                  for c in observation.cases)
    quantity = _report([replace(observation, cases=cases)])["service.durations"]
    assert (harness.report(ITSM, [replace(observation, cases=cases)])["statistical_tests"]
            == harness.report(ITSM, [observation])["statistical_tests"])
    assert quantity["verdict"] == "reject" and quantity["statistical"] is True
    assert "did not end" in quantity["reason"]


# -- declarations and rendering ----------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"alpha": 0.0}, "alpha"), ({"triggers": 0}, "triggers"),
    ({"workload": {**ITSM.workload, "seed": 3}}, "seed"),
])
def test_a_characterization_is_validated_when_declared(change, message):
    with pytest.raises(ValueError, match=message):
        replace(ITSM, **change)


def test_seed_lists_and_reports_are_refused_when_empty_or_repeated():
    for seeds in ((), (1, 1)):
        with pytest.raises(ValueError, match="distinct"):
            characterize(ITSM, seeds)
    with pytest.raises(ValueError, match="at least one"):
        harness.report(ITSM, [])


def test_reports_hold_plain_data_at_a_fixed_precision():
    assert harness._clean({"a": (1 / 3, float("inf")), 2: None}) == {"a": [0.333333333333, "inf"], "2": None}
    bare = Characterization(name="bare", definition=None, config={}, workload={}, triggers=1)
    assert bare.alpha == 0.01 and bare.not_derivable == ()


def test_the_command_writes_json_and_markdown_per_characterization(tmp_path, monkeypatch, capsys):
    data = harness.report(ITSM, [_observation()])
    seen = []
    monkeypatch.setattr(profiles, "characterize", lambda profile, seeds: seen.append(len(seeds)) or data)
    assert profiles.main([str(tmp_path)]) == 0
    assert profiles.main([str(tmp_path / "scale"), "--scale"]) == 0
    assert seen == [len(CI_SEEDS)] * 2 + [len(SCALE_SEEDS)] * 2
    assert (tmp_path / "itsm.json").read_text("utf-8") == render_json(data)
    assert (tmp_path / "fleet_management.md").read_text("utf-8") == render_markdown(data)
    assert "itsm.json" in capsys.readouterr().out


# -- scale --------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("profile", [ITSM, FLEET], ids=["itsm", "fleet"])
def test_the_scale_seed_list_passes(profile):
    data = characterize(profile, SCALE_SEEDS)
    assert data["verdict"] == "pass", render_markdown(data)
    assert all(q["verdict"] in {"pass", "not_derivable"} for q in data["quantities"])


@pytest.mark.slow
def test_a_small_share_bias_is_detected_at_scale():
    bias = {"decisions": {"outcome": {"resolve": 0.75, "escalate": 0.25}}}
    data = characterize(ITSM, SCALE_SEEDS, generated={**ITSM.workload, **bias})
    assert _by_name(data)["decision.outcome.shares"]["verdict"] == "reject"


def test_samples_skip_missing_cases_and_use_the_window_without_an_until():
    observation = _observation()
    cases = (replace(observation.cases[0], entity=None), *observation.cases[1:])
    untimed = replace(observation, cases=cases, spec=_spec(horizon={"max_cases": 500}))
    assert samples.arrival_span(untimed) == observation.window
    assert len(samples.arrival_offsets(untimed)) == observation.created - 1
    model = observation.support.service_model(observation.spec)
    assert len(samples.service_values(untimed, model)) == observation.created - 1
    uniform = samples.ServiceDistribution("uniform", 10.0, 40.0)
    assert (uniform.cdf(5.0), uniform.cdf(25.0), uniform.cdf(45.0)) == (0.0, 0.5, 1.0)


def test_module_entry_point_runs_the_command(monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.setattr(sys, "argv", ["workload_characterization", "--help"])
    monkeypatch.delitem(sys.modules, "sose.examples.workload_characterization", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("sose.examples.workload_characterization", run_name="__main__")
    assert exit_info.value.code == 0
    assert "out_dir" in capsys.readouterr().out


def test_service_distribution_is_not_derivable_for_a_categorical_attribute():
    from types import SimpleNamespace

    from sose.workload.service import ServiceModel
    from sose.workload.spec import CategoricalAttribute

    spec = SimpleNamespace(
        attributes={"tier": CategoricalAttribute(kind="categorical", weights={"a": 1.0})}
    )
    model = ServiceModel(attribute="tier", unit=timedelta(minutes=1), mean=1.0, second_moment=1.0)
    assert samples.service_distribution(spec, model) is None
