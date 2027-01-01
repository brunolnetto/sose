"""The CLI of a plain ``pip install sose`` has no optional dependency (#1029)."""

import subprocess
import sys

import pytest

# ``None`` in ``sys.modules`` makes ``import simpy`` fail, as when it is not installed.
WITHOUT_SIMPY = """
import sys
sys.modules["simpy"] = None
from sose.cli import run_cli
sys.exit(run_cli(sys.argv[1:]))
"""


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", WITHOUT_SIMPY, *args],
                          capture_output=True, text=True, timeout=60, check=False)


def test_the_cli_starts_without_simpy():
    done = _run("--help")
    assert done.returncode == 0, done.stderr
    assert "commerce-export" in done.stdout and "organization-export" in done.stdout


@pytest.mark.parametrize("command", [("commerce-export",), ("organization-export", "--organization", "commerce")])
def test_only_the_command_that_needs_simpy_asks_for_it(tmp_path, command):
    output = tmp_path / "export"
    done = _run(*command, "--profile", "small", "--output", str(output))
    assert done.returncode != 0
    assert "pip install 'sose[simpy]'" in done.stderr
    assert not output.exists()
