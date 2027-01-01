"""#1092: the committed classification of the matrix's canonical hypotheses is the code's.

``tests/support/canonical_hypotheses.py`` reads each domain's resources, stores and their
use, and classifies every ``canonical_pattern_hypotheses`` entry of the matrix as
``verified``, ``plausible``, ``undetectable`` or ``no_primitive``. These tests check that the committed JSON
equals a fresh classification byte for byte, that its Markdown is its rendering, that
the rules recognise each canonical's own mechanism and no other, and that every hypothesis is covered.
Regenerate both with::

    python -c "from tests.support.canonical_hypotheses import write; write()"
"""

from __future__ import annotations

import json
import types

import pytest

from tests.support import canonical_hypotheses as hypotheses


@pytest.fixture(scope="module")
def generated() -> dict:
    return hypotheses.collect()


def test_committed_classification_is_regenerated_byte_for_byte(generated):
    committed = hypotheses.HYPOTHESES_JSON.read_text(encoding="utf-8")
    assert committed == hypotheses.dumps(generated), hypotheses.stale_message(
        hypotheses.load(), generated
    )


def test_markdown_block_is_the_rendering_of_the_json():
    markdown = hypotheses.HYPOTHESES_MD.read_text(encoding="utf-8")
    assert hypotheses.generated_block(markdown) == hypotheses.render(hypotheses.load())


def test_each_canonical_verifies_its_own_mechanism_and_no_other(generated):
    assert generated["calibration"] == [
        {
            "canonical": canonical,
            "own_mechanism": "verified",
            "also_verified": [],
            "also_plausible": [],
        }
        for canonical in hypotheses.CANONICALS
    ]


def test_every_matrix_hypothesis_is_classified_once(generated):
    matrix = json.loads(hypotheses.MATRIX_JSON.read_text(encoding="utf-8"))
    entries = matrix["domains"] + matrix["workload_domains"]
    expected = {(e["id"], c) for e in entries for c in e["canonical_pattern_hypotheses"]}
    rows = [(d["id"], h["canonical"]) for d in generated["domains"] for h in d["hypotheses"]]
    assert sorted(rows) == sorted(expected)
    assert all(
        h["status"] in hypotheses.STATUSES and h["evidence"]
        for d in generated["domains"]
        for h in d["hypotheses"]
    )
    counts = generated["counts"]
    assert (
        counts["hypotheses"]
        == counts["verified"]
        + counts["plausible"]
        + counts["undetectable"]
        + counts["no_primitive"]
        == len(rows)
    )


def test_unhypothesised_mechanisms_are_verified_or_plausible_and_absent_from_the_matrix(generated):
    for domain in generated["domains"]:
        listed = {h["canonical"] for h in domain["hypotheses"]}
        assert all(
            u["status"] in ("verified", "plausible") and u["canonical"] not in listed
            for u in domain["unhypothesised"]
        )


def _facts(source: str) -> hypotheses.Facts:
    return hypotheses._scan_source(types.ModuleType("probe"), source)


def test_a_domain_without_primitives_is_no_primitive_not_refuted():
    results = hypotheses.classify(
        _facts("def reconcile(case):\n    case.attributes['queue'] = []\n")
    )
    assert {name: row["status"] for name, row in results.items()} == dict.fromkeys(
        hypotheses.CANONICALS, "no_primitive"
    )


def test_a_request_wrapper_resolves_by_position_and_keyword_and_a_literal_loop_expands():
    facts = _facts(
        "for name in ('crew', 'equipment'):\n"
        "    ResourceDefinition(name, capacity=1)\n"
        "def acquire(resource, backend):\n"
        "    resources.ensure_requested(backend, resource_name=resource, request_id='x')\n"
        "def stage(backend, *, resource_name):\n"
        "    record(resource_name)\n"
        "def start(backend):\n"
        "    acquire('crew', backend)\n"
        "    acquire(resource='equipment', backend=backend)\n"
        "    stage(backend, resource_name='inspector')\n"
    )
    assert sorted(r["name"] for r in facts.resources) == ["crew", "equipment"]
    assert sorted(r["resource"] for r in facts.requests) == ["crew", "equipment", "inspector"]
    assert hypotheses.dining_philosophers(facts)["status"] == "verified"


def test_a_scheduler_cancel_pending_is_not_abandonment():
    source = (
        "ResourceDefinition('agent', capacity=1)\n"
        "def serve(engine, backend):\n"
        "    engine.resources.ensure_requested(backend, resource_name='agent', request_id='a')\n"
        "    engine.scheduler.cancel_pending(entity_id='a', name='expire')\n"
    )
    assert hypotheses.sleeping_barber(_facts(source))["status"] == "undetectable"
    abandoning = source.replace(
        "engine.scheduler.cancel_pending(entity_id='a', name='expire')",
        "engine.resources.cancel_pending(backend, 'a')",
    )
    assert hypotheses.sleeping_barber(_facts(abandoning))["status"] == "verified"


def test_job_shop_serial_stages_are_plausible_and_routed_operations_verified():
    serial = (
        "def flow(engine, backend):\n"
        "    engine.resources.ensure_requested(backend, resource_name='picker', request_id='a')\n"
        "    engine.resources.ensure_requested(backend, resource_name='packer', request_id='a')\n"
    )
    assert hypotheses.job_shop(_facts(serial))["status"] == "undetectable"
    ordered = serial.replace(
        "    engine.resources.ensure_requested(backend, resource_name='packer'",
        "    engine.resources.withdraw(backend, 'a')\n"
        "    engine.resources.ensure_requested(backend, resource_name='packer'",
    )
    assert hypotheses.job_shop(_facts(ordered))["status"] == "plausible"
    routed = ordered + (
        "def admit(engine, backend, jobs, done):\n"
        "    for job in jobs:\n"
        "        if f'{job}-op-0' not in done:\n"
        "            continue\n"
        "        engine.resources.ensure_requested(\n"
        "            backend, resource_name=f'machine-{job.route[1]}', request_id=f'{job}-op-1')\n"
    )
    assert hypotheses.job_shop(_facts(routed))["status"] == "verified"
    driver = ordered.replace("def flow(", "def run_happy_path(")
    assert hypotheses.job_shop(_facts(driver))["status"] == "plausible"


def test_plausible_is_never_an_adoption_candidate(generated):
    for canonical, ids in generated["adoption_candidates"].items():
        for domain in (d for d in generated["domains"] if d["id"] in ids):
            rows = [
                r
                for r in domain["hypotheses"] + domain["unhypothesised"]
                if r["canonical"] == canonical
            ]
            assert [r["status"] for r in rows] == ["verified"]


def test_an_unbounded_store_is_only_undetectable_for_producer_consumer():
    facts = _facts(
        "StoreDefinition('lots')\n"
        "def move(backend):\n"
        "    stores.put(backend, store_name='lots', item_id='a')\n"
        "    stores.get(backend, store_name='lots', request_id='b')\n"
    )
    assert hypotheses.producer_consumer(facts)["status"] == "undetectable"
