"""Keep the #907 persistence capability matrix complete, honest and in sync.

``docs/architecture/persistence-capability-matrix.v1.json`` is the machine-readable
matrix; the generated part of ``persistence-capability-matrix.md`` must equal its
rendering. These tests also hold the matrix to the adapter registry and to the tests
it cites:

- every registered adapter has a column and every guarantee a cell per adapter;
- a capability the registry declares is never "not provided", and a guaranteed cell
  never contradicts a flag the registry sets to False;
- every "tested" cell cites existing tests, parametrized for that adapter, and
  mutation ids that the recorded audit lists as killed for that guarantee.

The mutation table is a recorded audit, run by hand on the date and commit the
matrix states (or, for a later mutation, the date and commit its row records). CI does not re-run it: these tests check the record's consistency
(ids, guarantees, results), not that a mutation really makes its cited test fail.
"""
from __future__ import annotations

import importlib
import re

import pytest

from sose.persistence.registry import builtin_persistence_registry
from tests.support import persistence_capability_matrix as matrix_doc

STATUSES = {"tested", "untested", "not_provided", "not_applicable"}
GUARANTEED = {"tested", "untested"}


@pytest.fixture(scope="module")
def matrix() -> dict:
    return matrix_doc.load()


def _cells(matrix):
    for guarantee in matrix["guarantees"]:
        for adapter in matrix["adapters"]:
            yield guarantee, adapter, matrix["cells"][guarantee["id"]][adapter]


def test_the_markdown_is_the_rendering_of_the_json(matrix):
    markdown = matrix_doc.MATRIX_MD.read_text(encoding="utf-8")
    assert matrix_doc.generated_block(markdown) == matrix_doc.render(matrix), (
        "persistence-capability-matrix.md is stale; regenerate it (see "
        "tests/support/persistence_capability_matrix.py)")


def test_every_adapter_and_guarantee_has_exactly_one_cell(matrix):
    assert matrix["schema_version"] == 1
    assert matrix["mutation_audit"]["rerun_in_ci"] is False
    assert set(matrix["adapters"]) == set(builtin_persistence_registry().names())
    ids = [guarantee["id"] for guarantee in matrix["guarantees"]]
    assert ids == list(matrix["cells"]) and len(set(ids)) == len(ids) == 8
    for guarantee_id, row in matrix["cells"].items():
        assert set(row) == set(matrix["adapters"]), guarantee_id
    for guarantee, adapter, cell in _cells(matrix):
        where = f"{guarantee['id']}/{adapter}"
        assert cell["status"] in STATUSES, where
        if cell["status"] == "tested":
            assert cell["tests"] and cell["mutations"], where
        else:
            assert cell["reason"].strip(), where


def test_cells_agree_with_the_declared_registry_capabilities(matrix):
    registry = builtin_persistence_registry()
    for guarantee, adapter, cell in _cells(matrix):
        capabilities = registry.capabilities(adapter)
        for flag in guarantee["registry_flags"]:
            declared = getattr(capabilities, flag)
            where = f"{guarantee['id']}/{adapter} ({flag}={declared})"
            assert (cell["status"] in GUARANTEED) == declared, where


def _param_ids(obj) -> set[str]:
    ids: set[str] = set()
    marks = getattr(obj, "pytestmark", ())
    for mark in marks if isinstance(marks, (list, tuple)) else (marks,):
        if mark.name == "parametrize":
            ids |= {value.id for value in mark.args[1] if getattr(value, "id", None)}
    return ids


def _resolve(node_id: str):
    path, *names = node_id.split("::")
    leaf, _, param = names[-1].partition("[")
    module = importlib.import_module(path.removesuffix(".py").replace("/", "."))
    owner = module
    for name in names[:-1]:
        owner = getattr(owner, name)
    return owner, getattr(owner, leaf), param.removesuffix("]") or None


def test_every_tested_cell_cites_existing_tests_for_its_adapter(matrix):
    for guarantee, adapter, cell in _cells(matrix):
        for node_id in cell.get("tests", ()):
            owner, test, param = _resolve(node_id)
            assert callable(test) and test.__name__.startswith("test_"), node_id
            if param is None:
                assert not _param_ids(test) and not _param_ids(owner), node_id
                continue
            assert param == adapter, node_id
            assert param in _param_ids(test) | _param_ids(owner), node_id


def test_every_cited_mutation_is_recorded_as_killed_for_its_guarantee(matrix):
    """Consistency of the recorded audit only; the mutations are not re-run here."""
    mutations = {mutation["id"]: mutation for mutation in matrix["mutations"]}
    assert len(mutations) == len(matrix["mutations"])
    assert {mutation["result"] for mutation in mutations.values()} == {"killed"}
    cited = set()
    for guarantee, adapter, cell in _cells(matrix):
        for mutation_id in cell.get("mutations", ()):
            assert mutations[mutation_id]["guarantee"] == guarantee["id"], mutation_id
            cited.add(mutation_id)
    assert cited == set(mutations)


def test_every_mutation_names_the_run_that_killed_it(matrix):
    """A mutation run after the main audit records its own date and full commit."""
    for mutation in [matrix["mutation_audit"], *matrix["mutations"]]:
        if "run_on" in mutation or "commit" in mutation:
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", mutation["run_on"]), mutation
            assert re.fullmatch(r"[0-9a-f]{40}", mutation["commit"]), mutation


def test_known_limitations_render_each_item_or_none_recorded(matrix):
    def limitations_section(items):
        rendered = matrix_doc.render({**matrix, "limitations": items})
        section = rendered.split("## Known limitations\n", 1)[1]
        return section.removesuffix(matrix_doc.END).strip()

    assert limitations_section([]) == "None recorded."
    assert limitations_section(["first", "second"]) == "- first\n- second"


def test_every_adapter_has_a_support_tier_and_supported_ones_are_tested(matrix):
    """#996: a supported adapter has no guaranteed-but-untested cell and tests migration."""
    tiers = matrix["support_tiers"]
    assert set(tiers["adapters"]) == set(matrix["adapters"])
    assert set(tiers["adapters"].values()) <= set(tiers["tiers"])
    supported = [name for name, tier in tiers["adapters"].items() if tier == "supported"]
    assert supported
    for guarantee, adapter, cell in _cells(matrix):
        if adapter in supported:
            assert cell["status"] != "untested", f"{guarantee['id']}/{adapter}"
    for adapter in supported:
        assert matrix["cells"]["migration"][adapter]["status"] == "tested", adapter
