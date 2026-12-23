"""Generated list of the machine-readable diagnostic issue codes (#972, 1.0 readiness §5).

Three reports carry an issue ``code``: runtime diagnostics
(``collect_runtime_diagnostics`` / ``Engine.diagnostics()``, ``DiagnosticIssue``),
the job doctor (``sose doctor``, ``JobDoctorIssue``, which also repeats every runtime
issue) and the storage plan (``sose storage``, ``StorageIssue``). Callers match on
these codes, so a renamed or removed code is a breaking change.

The list is derived from the source, never maintained by hand. Every string literal
shaped like ``family.name`` that ``EMITTERS`` passes as the code of an issue type
(its first positional argument or ``code=``), or as the ``code=`` of a helper that
builds one, is recorded with the report it belongs to.
``test_issue_types_are_only_built_by_the_scanned_emitters`` fails when another module
starts building an issue, so the scan cannot silently miss one.

``docs/architecture/diagnostic-issue-codes.v1.json`` is the committed result.
``tests/unit/sose/architecture/test_diagnostic_issue_codes.py`` fails when it differs
from a fresh scan, and when ``docs/architecture/troubleshooting.md`` has no entry for a
code. Regenerate it after a **reviewed** change with::

    python -c "from tests.support.diagnostic_issue_codes import write; write()"
"""

from __future__ import annotations

import ast
import difflib
import json
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src"
SNAPSHOT_JSON = ROOT / "docs/architecture/diagnostic-issue-codes.v1.json"
TROUBLESHOOTING_MD = ROOT / "docs/architecture/troubleshooting.md"
REGENERATE = 'python -c "from tests.support.diagnostic_issue_codes import write; write()"'
SCHEMA_VERSION = 1

ISSUE_TYPES = frozenset({"DiagnosticIssue", "JobDoctorIssue", "StorageIssue"})
EMITTERS = {
    "sose/core/diagnostics.py": "runtime_diagnostics",
    "sose/core/diagnostics_references.py": "runtime_diagnostics",
    "sose/jobs/doctor.py": "job_doctor",
    "sose/jobs/storage.py": "storage_plan",
}
CODE = re.compile(r"[a-z]+\.[a-z_]+")


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and CODE.fullmatch(node.value):
        return node.value
    return None


def _codes_in(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        candidate = next((kw.value for kw in node.keywords if kw.arg == "code"), None)
        if candidate is None and _callee(node) in ISSUE_TYPES and node.args:
            candidate = node.args[0]
        if (code := _literal(candidate)) is not None:
            yield code


def scan() -> dict:
    """A fresh snapshot: every issue code, the report that emits it, and where."""
    found: dict[str, dict[str, set[str]]] = {}
    for module, report in EMITTERS.items():
        tree = ast.parse((SOURCE / module).read_text(encoding="utf-8"), filename=module)
        for code in _codes_in(tree):
            entry = found.setdefault(code, {"reports": set(), "modules": set()})
            entry["reports"].add(report)
            entry["modules"].add(f"src/{module}")
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "tests/support/diagnostic_issue_codes.py",
        "codes": [
            {"code": code, "reports": sorted(entry["reports"]), "modules": sorted(entry["modules"])}
            for code, entry in sorted(found.items())
        ],
    }


def issue_type_builders() -> set[str]:
    """Every ``src`` module that calls one of ``ISSUE_TYPES``."""
    builders: set[str] = set()
    for path in sorted((SOURCE / "sose").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if not any(f"{name}(" in text for name in ISSUE_TYPES):
            continue
        tree = ast.parse(text, filename=str(path))
        if any(isinstance(node, ast.Call) and _callee(node) in ISSUE_TYPES for node in ast.walk(tree)):
            builders.add(path.relative_to(SOURCE).as_posix())
    return builders


def render(snapshot: dict) -> str:
    return json.dumps(snapshot, indent=2) + "\n"


def load() -> dict:
    return json.loads(SNAPSHOT_JSON.read_text(encoding="utf-8"))


def diff(committed: str, fresh: str) -> str:
    return "".join(difflib.unified_diff(
        committed.splitlines(keepends=True), fresh.splitlines(keepends=True),
        "committed", "fresh"))


def write() -> None:
    SNAPSHOT_JSON.write_text(render(scan()), encoding="utf-8")
