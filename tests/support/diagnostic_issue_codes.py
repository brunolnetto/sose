"""Generated list of the machine-readable diagnostic issue codes (#972, 1.0 readiness §5).

Three reports carry an issue ``code``: runtime diagnostics
(``collect_runtime_diagnostics`` / ``Engine.diagnostics()``, ``DiagnosticIssue``),
the job doctor (``sose doctor``, ``JobDoctorIssue``, which also repeats every runtime
issue) and the storage plan (``sose storage``, ``StorageIssue``). Callers match on
these codes, so a renamed or removed code is a breaking change.

The list is derived from the source, never maintained by hand. Every string literal
that ``EMITTERS`` passes as the code of an issue type (its first positional argument
or ``code=``), or as the ``code=`` of a helper that builds one, is recorded with the
report it belongs to. A code that is not a literal ``family.name`` string, or a
``_wrap`` of tuples from a source outside ``EMITTERS``, fails the scan loudly
(``IssueCodeScanError``) instead of being skipped; ``PASS_THROUGH`` names the only
functions that re-wrap an already scanned issue.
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
CODE = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
# Functions that re-wrap an issue whose code was already scanned where it was built:
# ``_wrap`` turns the ``(code, message)`` tuples of a TUPLE_SOURCES function into
# DiagnosticIssue, and the doctor copies every runtime issue into a JobDoctorIssue.
PASS_THROUGH = frozenset({
    ("sose/core/diagnostics.py", "_wrap"),
    ("sose/jobs/doctor.py", "inspect_open_job_health"),
})
# Functions whose ``(code, message)`` tuples ``_wrap`` may receive; their module
# must be an emitter, so the codes they build are scanned.
TUPLE_SOURCES = {"reference_issues": "sose/core/diagnostics_references.py"}


class IssueCodeScanError(AssertionError):
    """An emitter builds an issue whose code the scan cannot read."""


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


class _Scanner(ast.NodeVisitor):
    """Collect the codes of one emitter module; fail on any code it cannot read."""

    def __init__(self, module: str) -> None:
        self.module = module
        self.function: str | None = None
        self.codes: list[str] = []

    def _fail(self, node: ast.AST, problem: str) -> None:
        raise IssueCodeScanError(f"src/{self.module}:{node.lineno}: {problem}")

    def _literal(self, expr: ast.expr, call: ast.Call) -> None:
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str) and CODE.fullmatch(expr.value):
            self.codes.append(expr.value)
        else:
            self._fail(call, "an issue code must be a literal 'family.name' string "
                             f"(lowercase, digits, underscores), got {ast.unparse(expr)}")

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer, self.function = self.function, node.name
        self.generic_visit(node)
        self.function = outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        callee = _callee(node)
        keyword = next((kw.value for kw in node.keywords if kw.arg == "code"), None)
        if keyword is not None:
            self._literal(keyword, node)
        elif callee in ISSUE_TYPES and (self.module, self.function) not in PASS_THROUGH:
            if not node.args:
                self._fail(node, f"{callee}(...) has no code argument")
            self._literal(node.args[0], node)
        if callee == "_wrap":
            source = node.args[0] if node.args else None
            name = _callee(source) if isinstance(source, ast.Call) else None
            if TUPLE_SOURCES.get(name) not in EMITTERS:
                self._fail(node, "_wrap() takes (code, message) tuples only from a "
                                 f"TUPLE_SOURCES function in EMITTERS, got {ast.unparse(source) if source else 'nothing'}")
        self.generic_visit(node)


def scan_source(text: str, module: str) -> list[str]:
    """The issue codes one emitter module builds; IssueCodeScanError if one is unreadable."""
    scanner = _Scanner(module)
    scanner.visit(ast.parse(text, filename=module))
    return scanner.codes


def scan() -> dict:
    """A fresh snapshot: every issue code, the report that emits it, and where."""
    found: dict[str, dict[str, set[str]]] = {}
    for module, report in EMITTERS.items():
        for code in scan_source((SOURCE / module).read_text(encoding="utf-8"), module):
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
