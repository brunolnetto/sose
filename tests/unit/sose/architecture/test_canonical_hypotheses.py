"""#1092: the committed classification of the matrix's canonical hypotheses is the code's.

``tests/support/canonical_hypotheses.py`` reads each domain's resources, stores and their
use, and classifies every ``canonical_pattern_hypotheses`` entry of the matrix as
``verified``, ``undetectable`` or ``refuted``. These tests check that the committed JSON
equals a fresh classification byte for byte, that its Markdown is its rendering, that
the rules recognise each canonical's own mechanism, and that every hypothesis is covered.
Regenerate both with::

    python -c "from tests.support.canonical_hypotheses import write; write()"
"""

from __future__ import annotations

import ast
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


def test_each_canonical_verifies_its_own_mechanism(generated):
    assert generated["calibration"] == [
        {"canonical": canonical, "own_mechanism": "verified"} for canonical in hypotheses.CANONICALS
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
        == counts["verified"] + counts["undetectable"] + counts["refuted"]
        == len(rows)
    )


def test_unhypothesised_mechanisms_are_verified_and_absent_from_the_matrix(generated):
    for domain in generated["domains"]:
        listed = {h["canonical"] for h in domain["hypotheses"]}
        assert all(
            u["status"] == "verified" and u["canonical"] not in listed
            for u in domain["unhypothesised"]
        )


def _facts(source: str) -> hypotheses.Facts:
    module = types.ModuleType("probe")
    facts = hypotheses.Facts()
    tree = ast.parse(source)
    hypotheses._Module(module, "probe.py", facts, hypotheses._wrappers([(module, tree)])).visit(
        tree
    )
    return facts


def test_the_rules_refute_a_domain_without_primitives():
    results = hypotheses.classify(
        _facts("def reconcile(case):\n    case.attributes['queue'] = []\n")
    )
    assert {name: row["status"] for name, row in results.items()} == dict.fromkeys(
        hypotheses.CANONICALS, "refuted"
    )


def test_a_request_wrapper_and_a_literal_loop_resolve_their_resources():
    facts = _facts(
        "for name in ('crew', 'equipment'):\n"
        "    ResourceDefinition(name, capacity=1)\n"
        "def acquire(resource, backend):\n"
        "    resources.ensure_requested(backend, resource_name=resource, request_id='x')\n"
        "def start(backend):\n"
        "    acquire('crew', backend)\n"
        "    acquire('equipment', backend)\n"
    )
    assert sorted(r["name"] for r in facts.resources) == ["crew", "equipment"]
    assert sorted(r["resource"] for r in facts.requests) == ["crew", "equipment"]
    assert hypotheses.dining_philosophers(facts)["status"] == "verified"


def test_an_unbounded_store_is_only_undetectable_for_producer_consumer():
    facts = _facts(
        "StoreDefinition('lots')\n"
        "def move(backend):\n"
        "    stores.put(backend, store_name='lots', item_id='a')\n"
        "    stores.get(backend, store_name='lots', request_id='b')\n"
    )
    assert hypotheses.producer_consumer(facts)["status"] == "undetectable"
