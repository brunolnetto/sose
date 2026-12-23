"""#970: classes moved between modules keep the codec class path stored records name.

The durable codec names a dataclass or enum by ``module:qualname`` (``codec._class_path``)
and restores it by importing that path (``codec._resolve``). A class that moved out of a
module keeps its old path in one of two ways: a ``for _moved in (...): _moved.__module__
= "<old>"`` loop after the split, or the ``@persisted_module("<old>")`` decorator
(ADR-0011 point 5). This test finds every such pin in ``src/sose`` and checks that the
class still encodes under the old path and that the old path still resolves to it, so
records written before the move keep decoding. ``KNOWN_PINS`` holds the pins recorded
when this test was written; a dropped pin fails the test.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from sose.persistence.codec import _class_path, _resolve

SRC = Path(__file__).parents[4] / "src"


def _module_name(path: Path) -> str:
    return ".".join(path.relative_to(SRC).with_suffix("").parts)


def _moved_loop_pins(module: str, node: ast.For) -> list[tuple[str, str, str]]:
    if not (isinstance(node.target, ast.Name) and isinstance(node.iter, ast.Tuple)):
        return []
    pins = []
    for statement in node.body:
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(target := statement.targets[0], ast.Attribute)
            and target.attr == "__module__"
            and isinstance(target.value, ast.Name)
            and target.value.id == node.target.id
            and isinstance(statement.value, ast.Constant)
        ):
            pins += [(module, item.id, statement.value.value)
                     for item in node.iter.elts if isinstance(item, ast.Name)]
    return pins


def _decorator_pins(module: str, node: ast.ClassDef) -> list[tuple[str, str, str]]:
    return [
        (module, node.name, decorator.args[0].value)
        for decorator in node.decorator_list
        if isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Name)
        and decorator.func.id == "persisted_module"
        and decorator.args
        and isinstance(decorator.args[0], ast.Constant)
    ]


def _pins() -> list[tuple[str, str, str]]:
    pins = []
    for path in sorted((SRC / "sose").rglob("*.py")):
        module = _module_name(path)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.For):
                pins += _moved_loop_pins(module, node)
            elif isinstance(node, ast.ClassDef):
                pins += _decorator_pins(module, node)
    return pins


PINS = _pins()


# Every pin present when this test was written. A pin may be added, never dropped:
# dropping one changes the class path that stored records name.
KNOWN_PINS = frozenset({
    "sose.core.runtime:ContainerDefinition",
    "sose.core.runtime:ContainerOperationIntent",
    "sose.core.runtime:ContainerOperationResult",
    "sose.core.runtime:ContainerState",
    "sose.core.runtime:DurableStoreItem",
    "sose.core.runtime:PreemptiveOccupancy",
    "sose.core.runtime:PreemptiveResourceDefinition",
    "sose.core.runtime:PreemptiveResourceDemand",
    "sose.core.runtime:PreemptiveResourceReleaseIntent",
    "sose.core.runtime:PreemptiveResourceReservation",
    "sose.core.runtime:ResourcePreemptionResult",
    "sose.core.runtime:StoreDefinition",
    "sose.core.runtime:StoreGetRequest",
    "sose.core.runtime:StoreGetResult",
    "sose.core.runtime:StorePutIntent",
    "sose.organizational.domain_experiment_analysis:ComparisonEligibility",
    "sose.organizational.domain_experiment_analysis:ComparisonKind",
    "sose.organizational.domain_reference:GroundTruthComparisonKind",
    "sose.organizational.domain_reference:GroundTruthKind",
    "sose.organizational.domain_reference:GroundTruthTargetKind",
    "sose.organizational.ledger:ActorCategory",
    "sose.organizational.ledger:ItemCategory",
    "sose.organizational.od2_actor:OrganizationalActor",
    "sose.organizational.od4_intake:ManagementWork",
    "sose.persistence.postgres:ScopedWriterLease",
    "sose.persistence.postgres:StaleWriterError",
    "sose.persistence.postgres:WriterLease",
})


def test_no_known_pin_is_dropped():
    found = {f"{pinned}:{name}" for _, name, pinned in PINS}
    assert sorted(KNOWN_PINS - found) == []


@pytest.mark.parametrize(("module", "name", "pinned"), PINS,
                         ids=[f"{pinned}:{name}" for _, name, pinned in PINS])
def test_a_moved_class_keeps_its_codec_class_path(module, name, pinned):
    try:
        cls = getattr(importlib.import_module(module), name)
    except ModuleNotFoundError as exc:          # an optional backend that is not installed
        pytest.skip(f"{module} needs {exc.name}")
    path = _class_path(cls)
    assert path == f"{pinned}:{cls.__qualname__}"
    assert _resolve(path) is cls
