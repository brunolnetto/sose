"""Execute the README quickstart so its commands cannot drift (#974, readiness §7)."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from sose.cli import run_cli

README = Path(__file__).resolve().parents[4] / "README.md"


def _quickstart_commands() -> list[list[str]]:
    text = README.read_text(encoding="utf-8")
    quickstart = text[text.index("## Quickstart") :]
    block = re.search(
        r"Create, apply and advance a durable job:\s*```bash\n(.*?)```",
        quickstart,
        flags=re.DOTALL,
    )
    assert block is not None, "README quickstart command block not found"
    commands = []
    for line in block.group(1).splitlines():
        argv = shlex.split(line, comments=True)
        if argv:
            assert argv[0] == "sose", line
            commands.append(argv[1:])
    return commands


def test_readme_quickstart_creates_applies_runs_and_inspects(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    commands = _quickstart_commands()
    assert [argv[0] for argv in commands] == ["init", "validate", "apply", "run", "inspect"]

    for argv in commands:
        assert run_cli(argv) == 0, argv
        output = capsys.readouterr().out

    inspected = json.loads(output)
    assert inspected["position"]["logical_tick"] == 1
    assert inspected["job"]["last_completed_trigger_id"] == "run-001"
