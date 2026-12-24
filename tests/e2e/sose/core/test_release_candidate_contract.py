import re
import tomllib
from pathlib import Path

import pytest
import yaml

from scripts.check_release_candidate import project_version, validate
from tests.support.paths import repo_root_from


def _fixture(tmp_path: Path, *, version: str = "1.2.3") -> Path:
    (tmp_path / "src" / "sose").mkdir(parents=True)
    (tmp_path / "docs" / "releases").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "sose"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "sose" / "__init__.py").write_text(
        f'__version__ = "{version}"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_project_version_reads_package_metadata(tmp_path):
    root = _fixture(tmp_path)
    assert project_version(root) == "1.2.3"


def test_manual_candidate_validation_does_not_require_completed_release_note(tmp_path):
    root = _fixture(tmp_path)
    validate(root, tag=None)


def _completed_release(root: Path, *, changelog: str = "## 1.2.3 — 2026-01-01\n") -> None:
    (root / "docs" / "releases" / "v1.2.3.md").write_text("# release\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text(f"# Changelog\n\n## Unreleased\n\n{changelog}", encoding="utf-8")


def test_tagged_candidate_requires_matching_version_and_completed_note(tmp_path):
    root = _fixture(tmp_path)
    _completed_release(root)
    validate(root, tag="v1.2.3")


def test_tagged_candidate_rejects_version_mismatch(tmp_path):
    root = _fixture(tmp_path)
    with pytest.raises(SystemExit, match="release tag mismatch"):
        validate(root, tag="v9.9.9")


def test_tagged_candidate_rejects_missing_completed_release_note(tmp_path):
    root = _fixture(tmp_path)
    with pytest.raises(SystemExit, match="missing completed release note"):
        validate(root, tag="v1.2.3")


@pytest.mark.parametrize("changelog", ["", "## 1.2.30 — 2026-01-01\n", "### 1.2.3\n"])
def test_tagged_candidate_rejects_missing_changelog_section(tmp_path, changelog):
    root = _fixture(tmp_path)
    _completed_release(root, changelog=changelog)
    with pytest.raises(SystemExit, match="missing CHANGELOG.md section: ## 1.2.3"):
        validate(root, tag="v1.2.3")


def test_release_workflow_upgrade_gate_targets_the_previous_minor():
    """The upgrade gate's ref is bumped with the version, or it tests a stale upgrade path."""
    root = repo_root_from(__file__)
    major, minor, _ = (int(part) for part in project_version(root).split("."))
    workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    match = re.search(r"PREVIOUS_MINOR_REF: (v\d+\.\d+\.\d+)", workflow)
    assert match, "release.yml no longer pins PREVIOUS_MINOR_REF"
    ref_major, ref_minor, _ = (int(part) for part in match.group(1)[1:].split("."))
    if minor:
        assert (ref_major, ref_minor) == (major, minor - 1), (
            f"release.yml upgrade gate starts from {match.group(1)}; "
            f"sose {major}.{minor} must upgrade from v{major}.{minor - 1}.0"
        )
    else:
        assert ref_major == major - 1, f"{major}.0 must upgrade from the last {major - 1}.x minor"


def _release_workflow() -> dict:
    root = repo_root_from(__file__)
    return yaml.safe_load(
        (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    )


def test_release_workflow_publishes_a_github_release_only_after_validation_on_a_tag():
    """#984: a v* tag publishes a GitHub Release; branch proofs and failed gates do not."""
    workflow = _release_workflow()
    assert workflow["permissions"] == {"contents": "read"}, (
        "workflow-level token must stay read-only"
    )
    jobs = workflow["jobs"]
    assert "publish" in jobs, "release.yml has no publish job"
    publish = jobs["publish"]
    needs = publish["needs"]
    assert "validate" in ([needs] if isinstance(needs, str) else needs)
    assert publish["if"] == "startsWith(github.ref, 'refs/tags/v')", (
        "publish must be gated on a v* tag ref, so a workflow_dispatch branch proof never publishes"
    )
    assert publish["permissions"] == {"contents": "write"}
    for name, job in jobs.items():
        if name != "publish":
            assert "permissions" not in job, f"job {name} must not widen the read-only token"


def test_release_workflow_attaches_both_artifacts_and_takes_notes_from_docs_releases():
    workflow = _release_workflow()
    validate_steps = workflow["jobs"]["validate"]["steps"]
    upload = next(
        step
        for step in validate_steps
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )
    publish_steps = workflow["jobs"]["publish"]["steps"]
    download = next(
        step
        for step in publish_steps
        if step.get("uses", "").startswith("actions/download-artifact@")
    )
    assert download["with"]["name"] == upload["with"]["name"]
    script = next(
        step["run"] for step in publish_steps if "gh release create" in step.get("run", "")
    )
    assert "dist/*.whl" in script and "dist/*.tar.gz" in script, (
        "wheel and sdist must both be attached"
    )
    assert 'notes="docs/releases/${RELEASE_TAG}.md"' in script and '--notes-file "$notes"' in script
    assert "--clobber" not in script, "a release asset must never be overwritten"


def test_release_workflow_attaches_assets_only_to_a_draft_then_publishes():
    """Immutable releases: assets go onto a draft; a published release is never changed."""
    publish_steps = _release_workflow()["jobs"]["publish"]["steps"]
    script = next(
        step["run"] for step in publish_steps if "gh release create" in step.get("run", "")
    )
    lines = [line.strip() for line in script.splitlines()]
    create = next(i for i, line in enumerate(lines) if line.startswith("gh release create"))
    upload = next(i for i, line in enumerate(lines) if line.startswith("gh release upload"))
    publish = next(i for i, line in enumerate(lines) if line.startswith("gh release edit"))
    assert "--draft" in lines[create], "the release must be created as a draft"
    assert lines[publish].endswith("--draft=false")
    assert create < upload < publish, "upload the assets to the draft, then publish it"
    assert sum(line.startswith("gh release upload") for line in lines) == 1
    assert sum(line.startswith("gh release edit") for line in lines) == 1
    # An existing release reaches the upload only while it is still a draft.
    refusal = lines.index('if [ "$(head -n1 <<<"$view")" != "true" ]; then')
    assert lines[refusal + 1].startswith('echo "::error::') and lines[refusal + 2] == "exit 1"
    assert refusal < upload


def test_release_workflow_resumes_a_draft_and_fails_on_lookup_errors():
    """A leftover draft gains only missing assets; same name and size is skipped, else fail."""
    publish_steps = _release_workflow()["jobs"]["publish"]["steps"]
    script = next(
        step["run"] for step in publish_steps if "gh release create" in step.get("run", "")
    )
    lines = [line.strip() for line in script.splitlines()]
    assert 'gh release upload "$RELEASE_TAG" "${pending[@]}"' in lines, "upload only pending assets"
    assert 'elif [ "$attached" = "$size" ]; then' in lines, "a same-size asset is skipped"
    mismatch = lines.index('elif [ "$attached" = "$size" ]; then') + 3
    assert lines[mismatch - 1] == "else" and "refusing to overwrite" in lines[mismatch]
    assert lines[mismatch + 1] == "exit 1"
    # Only "release not found" creates a release; any other lookup error fails.
    not_found = lines.index('elif grep -q "release not found" view.err; then')
    assert lines[not_found + 1].startswith("gh release create")
    other = lines.index("else", not_found)
    assert "could not look up release" in lines[other + 1] and lines[other + 2] == "exit 1"
    assert "2>/dev/null" not in script, "lookup errors must not be swallowed"


def test_supported_python_versions_are_explicit_and_tested():
    """Every classifier version runs in the CI pytest matrix, starting at requires-python."""
    root = repo_root_from(__file__)
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    supported = [
        c.rsplit(" :: ", 1)[1]
        for c in project["classifiers"]
        if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", c)
    ]
    assert supported, "pyproject.toml lists no supported Python version classifiers"
    assert project["requires-python"] == f">={supported[0]}"
    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matrix = ci.split("python-version:\n", 1)[1].split("steps:", 1)[0]
    tested = re.findall(r'^\s+- "(3\.\d+)"', matrix, re.MULTILINE)
    assert set(supported) <= set(tested), f"supported {supported} but CI tests {tested}"


def test_repository_is_self_consistent_release_candidate():
    root = repo_root_from(__file__)
    version = project_version(root)
    validate(root, tag=f"v{version}")
