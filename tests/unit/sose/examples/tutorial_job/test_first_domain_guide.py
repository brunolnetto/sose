"""Execute the getting-started guide so it cannot drift from the public API (#974).

`docs/getting-started/first-domain.md` is the adoption path of 1.0 readiness §7:
a new user builds a restart-safe domain from public APIs alone. These tests run
its Python blocks as written, with nothing defined for them in advance.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

GUIDE = Path(__file__).resolve().parents[5] / "docs" / "getting-started" / "first-domain.md"

# The guide imports only the facade, plus the optional backend it names as an
# explicit execution choice (docs/architecture/public-api.md "Optional backends").
ALLOWED_SOSE_MODULES = {"sose.api", "sose.backends.simpy"}

PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", flags=re.DOTALL)


def _text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _sections() -> dict[int, list[str]]:
    sections: dict[int, list[str]] = {}
    for chunk in re.split(r"^## ", _text(), flags=re.MULTILINE):
        heading = re.match(r"(\d+)\.", chunk)
        if heading:
            sections[int(heading.group(1))] = PYTHON_BLOCK.findall(chunk)
    return sections


def _run(blocks: list[str], namespace: dict | None = None) -> dict:
    namespace = {} if namespace is None else namespace
    for block in blocks:
        exec(block, namespace)
    return namespace


def _steps(*numbers: int) -> list[str]:
    sections = _sections()
    return [block for number in numbers for block in sections[number]]


def _state(namespace: dict) -> str:
    job = namespace["persistence"].entity("tutorial_job", namespace["job"].id)
    assert job is not None
    return job.state


def test_guide_has_the_numbered_steps_this_test_executes():
    sections = _sections()
    assert sorted(sections) == list(range(1, 10))
    assert all(sections[number] for number in sections), "every step shows code"


def _sose_imports(source: str) -> set[str]:
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    return {name for name in imported if name.split(".")[0] == "sose"}


def test_every_python_block_imports_only_the_public_facade_and_the_named_backend():
    # Every block in the file, numbered step or not.
    blocks = PYTHON_BLOCK.findall(_text())
    assert len(blocks) >= sum(len(step) for step in _sections().values())
    sose_modules = set().union(*(_sose_imports(block) for block in blocks))
    assert sose_modules <= ALLOWED_SOSE_MODULES, sose_modules - ALLOWED_SOSE_MODULES


def test_import_check_sees_blocks_outside_the_numbered_steps():
    assert _sose_imports("from sose.core.engine import Engine") == {"sose.core.engine"}


def test_whole_guide_runs_top_to_bottom_as_one_script(tmp_path, monkeypatch):
    # How a reader runs it: every python block, in document order, as one script.
    monkeypatch.chdir(tmp_path)
    script = "\n".join(PYTHON_BLOCK.findall(_text()))
    namespace: dict = {}
    exec(compile(script, str(GUIDE), "exec"), namespace)

    memory = namespace["restarted_engine"].persistence
    job = memory.entity("tutorial_job", namespace["job"].id)
    assert job is not None and job.state == "completed"
    assert memory.scheduled_work() == ()
    assert type(namespace["persistence"]).__name__ == "SQLitePersistence"


def test_step_7_advances_without_completing():
    namespace = _run(_steps(1, 2, 3, 4, 5, 6, 7))

    assert _state(namespace) == "running"
    assert len(namespace["persistence"].scheduled_work()) == 1
    assert namespace["backend"].now < namespace["complete_at"]


def test_step_8_restart_rebuilds_the_pending_completion_from_persistence():
    namespace = _run(_steps(1, 2, 3, 4, 5, 6, 7))
    assert namespace["persistence"].simulation_position(owner_id="tutorial") is None

    _run(_steps(8), namespace)

    assert namespace["restart_at"] == namespace["ORIGIN"]
    assert _state(namespace) == "completed"
    assert namespace["persistence"].scheduled_work() == ()


def test_step_8_restarts_at_the_committed_position_after_durable_progress():
    namespace = _run(_steps(1, 2, 3, 4, 5, 6, 7))
    namespace["backend"].run_until(namespace["complete_at"])
    position = namespace["persistence"].simulation_position(owner_id="tutorial")
    assert position is not None and position.logical_time == namespace["complete_at"]

    _run(_steps(8), namespace)

    assert namespace["restart_at"] == position.logical_time
    assert namespace["restarted_backend"].now == position.logical_time
    assert _state(namespace) == "completed"


def test_guide_sqlite_step_runs_the_same_domain_and_engine_code(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    namespace = _run(_steps(1, 2, 3, 4, 5, 6, 7, 8))
    memory = namespace["persistence"]
    assert _state(namespace) == "completed"

    _run(_steps(9), namespace)
    persistence = namespace["persistence"]
    assert persistence is not memory
    assert type(persistence).__name__ == "SQLitePersistence"
    assert persistence.entities() == ()

    # Step 9's prose: rerun the runtime block of step 3 and steps 4 to 8 unchanged.
    _run(_steps(3)[1:] + _steps(4, 5, 6, 7, 8), namespace)

    assert _state(namespace) == "completed"
    assert persistence.scheduled_work() == ()
    assert (tmp_path / "simulation.sqlite3").exists()
