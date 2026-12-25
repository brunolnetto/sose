"""#943 part 1: the committed seed map is the map execution produces today.

``tests/support/seed_map.py`` runs every catalog domain's reference runs under a
recording wrapper of the random source. These tests check that the recording
changes no byte, that the committed JSON equals a fresh map, and that the
Markdown is its rendering. Regenerate both with::

    python -c "from tests.support.seed_map import write; write()"
"""

from __future__ import annotations

import copy
import importlib
import json
import sys
from pathlib import Path

import pytest

import sose.probability.runtime as transition_runtime
from sose.core import randomness
from sose.core.randomness import CounterRandomSource, RandomSource
from tests.support import seed_map

BASELINE = (Path(__file__).parents[3] / "fixtures" / "canonical_byte_identity"
            / "baseline.json")


@pytest.fixture(scope="module")
def generated() -> tuple[dict, dict]:
    """One fresh map, plus each run's recorded digest and whether its twin matched.

    Runs pinned by the #702 baseline have no unrecorded twin (``None``); they are
    compared with the baseline digest instead.
    """
    proofs: dict[str, tuple[str, bool | None]] = {}

    def observe(run_id, recorded_digest, recorded, unrecorded):
        proofs[run_id] = (recorded_digest, None if unrecorded is None else recorded == unrecorded)

    return seed_map.collect(prove=True, observer=observe), proofs


def _baseline_digests() -> dict[str, str]:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert baseline["triggers"] == seed_map.TRIGGERS
    assert baseline["job_id"] == seed_map.JOB_ID
    return {f"{name}/canonical": record["digest"] for name, record in baseline["domains"].items()
            if record["status"] == "eligible"}


def test_recording_changes_no_persisted_byte(generated):
    _, proofs = generated
    changed = sorted(run_id for run_id, (_, identical) in proofs.items() if identical is False)
    assert not changed, f"recorded runs differ from unrecorded runs: {changed}"


def test_every_run_is_proven_by_a_twin_or_the_702_baseline(generated):
    _, proofs = generated
    pinned = _baseline_digests()
    unproven = sorted(run_id for run_id, (_, identical) in proofs.items()
                      if identical is None and run_id not in pinned)
    assert not unproven, f"recorded runs with neither an unrecorded twin nor a baseline: {unproven}"


def test_recorded_canonical_runs_match_the_702_baseline(generated):
    _, proofs = generated
    pinned = _baseline_digests()
    assert pinned, "the #702 baseline has no eligible domain"
    mismatched = sorted(run_id for run_id, expected in pinned.items() if proofs[run_id][0] != expected)
    assert not mismatched, f"recorded canonical runs differ from the #702 baseline: {mismatched}"


def test_the_committed_map_is_current(generated):
    document, _ = generated
    committed = seed_map.load()
    assert committed == document, seed_map.stale_message(committed, document)


def test_the_markdown_is_the_rendering_of_the_json():
    markdown = seed_map.MAP_MD.read_text(encoding="utf-8")
    assert seed_map.generated_block(markdown) == seed_map.render(seed_map.load()), (
        f"seed-map.md is stale; regenerate it with: {seed_map.REGENERATE}")


def _reversed_keys(value):
    if isinstance(value, dict):
        return {key: _reversed_keys(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [_reversed_keys(item) for item in value]
    return value


def test_write_renders_the_markdown_as_committed_whatever_the_key_order():
    # #1046: collect() returns keys in run order; write() must render the sorted
    # JSON round-trip, as the Markdown test does, or a fresh regeneration fails it.
    document = seed_map.load()
    assert seed_map.rendered(_reversed_keys(document)) == seed_map.render(document)


def test_the_map_is_sorted_and_deterministic():
    text = seed_map.MAP_JSON.read_text(encoding="utf-8")
    assert text == seed_map.dumps(json.loads(text))
    for domain in seed_map.load()["domains"].values():
        for summary in domain["runs"].values():
            for key in ("streams", "mechanisms", "draws", "rng_models"):
                assert summary[key] == sorted(summary[key])


def test_every_catalog_domain_is_mapped():
    from sose.examples.catalog import builtin_catalog, metric_domain_catalog

    names = set(builtin_catalog().names()) | set(metric_domain_catalog().names())
    document = seed_map.load()
    assert set(document["domains"]) == names
    for name, domain in document["domains"].items():
        assert "canonical" in domain["runs"], name


def test_drift_names_the_stream_mechanism_and_entity_type_that_changed():
    committed = seed_map.load()
    changed = copy.deepcopy(committed)
    runs = changed["domains"]["itsm"]["runs"]["workload"]
    runs["streams"].append("transition")
    runs["mechanisms"].append("statechart-transition")
    runs["draws"].append(["transition", "statechart-transition", "incident"])
    del changed["domains"]["mro"]["runs"]["workload"]["mechanisms"][0]
    message = seed_map.stale_message(committed, changed)
    assert "itsm/workload: started consuming stream \"transition\"" in message
    assert 'itsm/workload: started consuming draw ["transition", "statechart-transition", "incident"]' in message
    assert "mro/workload: stopped consuming mechanism" in message
    assert seed_map.REGENERATE in message


def test_the_recorder_passes_values_through_and_restores_the_source():
    counter, legacy = CounterRandomSource(7), RandomSource(7)
    key = {"stream": "transition", "entity_id": ("incident", "i-1", ("open",), ()),
           "mechanism": "statechart-transition", "draw_index": 3}
    legacy_scope = ("transition", 3, "incident", "i-1", "open")
    expected = (counter.uniform(**key),
                randomness.draw_uniform(legacy, **key, legacy_scope=legacy_scope))
    original_counter, original_draw = CounterRandomSource._counter, randomness.draw_uniform

    recorder = seed_map.DrawRecorder()
    with recorder.installed():
        observed = (counter.uniform(**key),
                    transition_runtime.draw_uniform(legacy, **key, legacy_scope=legacy_scope))
        assert transition_runtime.draw_uniform is not original_draw

    assert observed == expected
    assert CounterRandomSource._counter is original_counter
    assert transition_runtime.draw_uniform is randomness.draw_uniform is original_draw
    assert recorder.draws == {
        seed_map.Draw(7, "counter", "transition", "statechart-transition", "incident"),
        seed_map.Draw(7, "legacy", "transition", "statechart-transition", "incident"),
    }


def test_a_module_imported_inside_the_block_is_restored(tmp_path, monkeypatch):
    (tmp_path / "sose_seed_map_late_probe.py").write_text(
        "from sose.core.randomness import draw_uniform\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "sose_seed_map_late_probe", raising=False)
    original = randomness.draw_uniform

    with seed_map.DrawRecorder().installed():
        late = importlib.import_module("sose_seed_map_late_probe")
        assert late.draw_uniform is not original

    assert late.draw_uniform is original
    assert randomness.draw_uniform is original


@pytest.mark.parametrize("stream, entity_id, expected", [
    ("transition", ("incident", "i-1", ("open",), ()), "incident"),
    ("scenario-activation", ("tick", 4), "trigger:tick"),
    ("workload/arrivals", ("itsm", 3), "workload-case"),
    ("fleet", "vehicle-7", "str"),
])
def test_entity_type_never_keeps_the_id(stream, entity_id, expected):
    assert seed_map.entity_type(stream, entity_id) == expected


def test_numeric_mechanism_segments_are_folded():
    assert seed_map.mechanism_family("decision:browse:3") == "decision:browse:<n>"
    assert seed_map.mechanism_family("sku:12") == "sku:<n>"
    assert seed_map.mechanism_family("interarrival") == "interarrival"
