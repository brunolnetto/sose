"""Execute the getting-started guide so it cannot drift from the public API (#974).

`docs/getting-started/first-domain.md` is the adoption path of 1.0 readiness §7:
a new user builds a restart-safe domain from public APIs alone. These tests run
its Python blocks section by section.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[5] / "docs" / "getting-started" / "first-domain.md"

# The guide imports only the facade, plus the optional backend it names as an
# explicit execution choice (docs/architecture/public-api.md "Optional backends").
ALLOWED_SOSE_MODULES = {"sose.api", "sose.backends.simpy"}

# Names the prose leaves to the reader: the logical origin, the completion time
# and the in-memory persistence that step 9 later swaps for SQLite.
PRELUDE = """
from datetime import UTC, datetime, timedelta
from sose.api import MemoryPersistence
ORIGIN = datetime(2027, 4, 1, 9, tzinfo=UTC)
complete_at = ORIGIN + timedelta(hours=2)
persistence = MemoryPersistence()
"""


def _sections() -> dict[int, list[str]]:
    text = GUIDE.read_text(encoding="utf-8")
    sections: dict[int, list[str]] = {}
    for chunk in re.split(r"^## ", text, flags=re.MULTILINE):
        heading = re.match(r"(\d+)\.", chunk)
        if heading:
            sections[int(heading.group(1))] = re.findall(
                r"```python\n(.*?)```", chunk, flags=re.DOTALL
            )
    return sections


def _run(section_numbers: list[int]) -> dict:
    sections = _sections()
    namespace: dict = {}
    exec(PRELUDE, namespace)  # noqa: S102 - executes the repository's own guide
    for number in section_numbers:
        for block in sections[number]:
            exec(block, namespace)  # noqa: S102
    return namespace


def _state(namespace: dict) -> str:
    job = namespace["persistence"].entity("tutorial_job", namespace["job"].id)
    assert job is not None
    return job.state


def test_guide_has_the_numbered_steps_this_test_executes():
    sections = _sections()
    assert sorted(sections) == list(range(1, 10))
    assert all(sections[number] for number in sections), "every step shows code"


def test_guide_imports_only_the_public_facade_and_the_named_backend():
    imported = set()
    for blocks in _sections().values():
        for block in blocks:
            for node in ast.walk(ast.parse(block)):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
                elif isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
    sose_modules = {name for name in imported if name.split(".")[0] == "sose"}
    assert sose_modules <= ALLOWED_SOSE_MODULES, sose_modules - ALLOWED_SOSE_MODULES


def test_guide_happy_path_completes_from_the_durable_schedule():
    namespace = _run([1, 2, 3, 4, 5, 6, 7])

    assert _state(namespace) == "completed"
    assert namespace["persistence"].scheduled_work() == ()


def test_guide_restart_rebuilds_the_pending_completion_from_persistence():
    namespace = _run([1, 2, 3, 4, 5, 6])
    assert _state(namespace) == "running"
    assert len(namespace["persistence"].scheduled_work()) == 1

    for block in _sections()[8]:
        exec(block, namespace)  # noqa: S102

    assert _state(namespace) == "completed"
    assert namespace["persistence"].scheduled_work() == ()


def test_guide_sqlite_step_opens_a_file_backed_persistence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    namespace = _run([9])

    persistence = namespace["persistence"]
    with persistence.transaction():
        pass
    close = getattr(persistence, "close", None)
    if close is not None:
        close()
    assert (tmp_path / "simulation.sqlite3").exists()

