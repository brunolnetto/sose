"""The archived GitHub Actions artifacts stay byte-identical to what GitHub published.

``docs/organizational/evidence/archive/expiring-actions-artifacts-20261206`` keeps
the original artifact zips of runs whose artifacts expire on 2027-01-04/05 and
whose contents are not otherwise in the repository. Each zip's SHA-256 is the
digest GitHub reported for the artifact; where main already cites that digest,
the archive must reproduce it exactly.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
ARCHIVE = ROOT / "docs/organizational/evidence/archive/expiring-actions-artifacts-20261206"
MANIFEST = json.loads((ARCHIVE / "manifest.json").read_text(encoding="utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("entry", MANIFEST["entries"], ids=lambda e: e["file"])
def test_archived_zip_matches_the_github_digest_and_member_hashes(entry: dict) -> None:
    raw = (ARCHIVE / entry["file"]).read_bytes()
    assert _sha256(raw) == entry["zip_sha256"]
    assert entry["github_artifact_digest"] == "sha256:" + entry["zip_sha256"]
    with zipfile.ZipFile(ARCHIVE / entry["file"]) as archive:
        members = [
            {"name": name, "size": len(data), "sha256": _sha256(data)}
            for name in sorted(archive.namelist())
            for data in [archive.read(name)]
        ]
    assert members == entry["members"]


def test_every_archived_file_is_declared_and_never_validates() -> None:
    declared = {entry["file"] for entry in MANIFEST["entries"]} | {"manifest.json"}
    assert {path.name for path in ARCHIVE.iterdir()} == declared
    assert MANIFEST["validation_allowed"] is False


def test_the_defective_stage1_bootstrap_matches_the_digest_main_already_cites() -> None:
    cited = json.loads(
        (ROOT / "docs/organizational/pr-review-v2-stage1-corrected-evidence-manifest.json")
        .read_text(encoding="utf-8")
    )["defective_bootstrap"]
    entry = next(e for e in MANIFEST["entries"] if e["artifact_id"] == cited["artifact_id"])
    assert entry["github_artifact_digest"] == cited["artifact_digest"]


def test_the_stage2_bootstrap_state_is_the_predecessor_of_checkpoint_003() -> None:
    entry = next(e for e in MANIFEST["entries"] if e["artifact_id"] == 11479109321)
    with zipfile.ZipFile(ARCHIVE / entry["file"]) as archive:
        state_hash = json.loads(archive.read("stage2-checkpoint.json"))["state_hash"]
    checkpoint_003 = json.loads(
        (ROOT / "docs/organizational/evidence/pr-review-v2-stage2/checkpoint-003/stage2-checkpoint.json")
        .read_text(encoding="utf-8")
    )
    assert checkpoint_003["previous_state_hash"] == state_hash
