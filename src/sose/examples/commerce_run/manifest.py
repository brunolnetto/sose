"""Write the integrated export of a commerce run at its cutoff, with one manifest (#1029).

The export is the canonical export (ADR-0013) of each of the five jobs, all at
the same cut, next to their dataset bindings (#753) and ODCS contracts (#1031),
the seed manifest (#943) and the referential check report. The commerce
manifest, ``commerce-manifest.json``, is written last, as the commit marker: it
indexes the canonical manifests rather than restating them (ADR-0023), and
records the SOSE version and commit, the configuration, the root seed and the
SHA-256 of every other file. Layout under the output directory::

    sose_export/v1/run_id=<run_id>/next_tick=<n>/   one partition per job
    bindings/<job_id>.bindings.json
    contracts/<job_id>/<dataset>.odcs.yaml
    seed-manifest.json
    references.json
    commerce-run.json        the claim: this run's configuration hash
    commerce-manifest.json

The output directory must be absent, empty, or hold this same run left part way
(:func:`claim_output`); the manifest hashes only the files this run wrote.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import sose
from sose import __version__
from sose.core.seed_manifest import ParentSeedManifest
from sose.export import ExportContractError
from sose.export.contracts import contract_file
from sose.jobs.seed_manifest import job_seed_manifest, write_seed_manifest
from sose.sinks.canonical_export import export_job, write_bindings, write_contracts
from sose.sinks.canonical_export.run import require_committed_cut

from .config import CommerceRunConfig, load_config
from .references import DanglingReferenceError, LastTick, check_references, load_entities

__all__ = ["COMMERCE_MANIFEST", "MANIFEST_KIND", "MANIFEST_VERSION", "RUN_MARKER", "claim_output", "source_commit",
           "verify_commerce_export", "write_commerce_export"]

COMMERCE_MANIFEST = "commerce-manifest.json"
REFERENCES = "references.json"
RUN_MARKER = "commerce-run.json"
MANIFEST_KIND = "sose.commerce_export"
MANIFEST_VERSION = 1


def _git(package: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=package, capture_output=True, text=True, check=True,
                          timeout=30).stdout


def source_commit() -> str | None:
    """The Git commit of the SOSE checkout this code runs from, or ``None`` for an installed package.

    A checkout with uncommitted changes under ``src/sose`` is recorded as ``<commit>+dirty``:
    its code is not the commit's.
    """
    package = Path(sose.__file__).resolve().parent
    try:
        output = _git(package, "rev-parse", "--show-toplevel", "HEAD").split()
        if len(output) != 2 or Path(output[0]).resolve() / "src" / "sose" != package:
            return None
        dirty = _git(package, "status", "--porcelain", "--", ".").strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{output[1]}+dirty" if dirty else output[1]


def config_sha256(config: CommerceRunConfig) -> str:
    return hashlib.sha256(config.canonical_json().encode("utf-8")).hexdigest()


def claim_output(output: Path | str, config: CommerceRunConfig) -> Path:
    """Claim ``output`` for this run; return its marker, ``commerce-run.json``.

    The directory must be absent, empty, or hold this same run (same configuration,
    so same seeds and cutoff) left part way: another run's cut is refused, never
    mixed in.
    """
    output = Path(output)
    marker = output / RUN_MARKER
    document = {"kind": MANIFEST_KIND, "config_sha256": config_sha256(config)}
    if output.is_dir() and any(output.iterdir()):
        claimed = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
        if claimed != document:
            raise ExportContractError(f"{output} holds files of another run; use an empty directory")
        return marker
    _write_atomic(marker, _dump(document))
    return marker


def _dump(document: object) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _last_tick(config: CommerceRunConfig, logical_time: str) -> LastTick:
    cut = datetime.fromisoformat(logical_time)
    return LastTick(start=cut - config.tick_step, cut=cut)


def _common_cut(organization, config: CommerceRunConfig) -> tuple[int, str]:
    """Every job rests at the cutoff tick, at the same logical instant."""
    states = [require_committed_cut(job.state()) for job in organization.jobs]
    cuts = {(state.next_tick, state.logical_time) for state in states}
    if len(cuts) != 1 or next(iter(cuts))[0] != config.triggers:
        raise ExportContractError(f"the jobs are not all at the cutoff tick {config.triggers}: {sorted(cuts)}")
    next_tick, logical_time = cuts.pop()
    return next_tick, logical_time.isoformat()


def _export_component(job, output: Path, config: CommerceRunConfig) -> tuple[dict, list[Path]]:
    result = export_job(job, output)
    bindings = output / "bindings" / f"{job.job_id}.bindings.json"
    write_bindings(result.path, bindings, job.definition.export_attributes)
    contracts = output / "contracts" / job.job_id
    written = write_contracts(result.path, contracts, bindings)
    files = [result.path / "manifest.json", *(result.path / entry.path for entry in result.manifest.datasets),
             bindings, *(contracts / contract_file(name) for name in sorted(written))]
    component = {"component_id": job.job_id, "domain": job.definition.name, "seed": config.seed(job.job_id),
                 "run_id": result.manifest.run.run_id, "export_id": result.manifest.export_id,
                 "partition": result.path.relative_to(output).as_posix(),
                 "bindings": bindings.relative_to(output).as_posix(),
                 "contracts": contracts.relative_to(output).as_posix()}
    return component, files


def write_commerce_export(organization, config: CommerceRunConfig, output: Path | str, *,
                          commit: str | None) -> dict:
    """Export the five jobs of ``organization`` at the cutoff into ``output``; return the manifest.

    Raises :class:`~sose.examples.commerce_run.references.DanglingReferenceError`,
    after writing ``references.json`` and before the manifest, when a cross-domain
    reference does not resolve.
    """
    output = Path(output)
    next_tick, logical_time = _common_cut(organization, config)
    components, files = [], [claim_output(output, config)]
    for job in organization.jobs:
        component, written = _export_component(job, output, config)
        components.append(component)
        files.extend(written)
    seeds = ParentSeedManifest(config.organization_id,
                               tuple(job_seed_manifest(job, derived_seed=config.seed(job.job_id))
                                     for job in organization.jobs),
                               root_seed=config.root_seed, root_source="explicit")
    files.append(write_seed_manifest(seeds, output))
    report = check_references(load_entities(output / c["partition"] for c in components),
                              last_tick=_last_tick(config, logical_time), strict=False)
    _write_atomic(output / REFERENCES, _dump(report))
    files.append(output / REFERENCES)
    if report["dangling"]:
        raise DanglingReferenceError(f"{report['dangling']} cross-domain references do not resolve; "
                                     f"see {output / REFERENCES}")
    manifest = {
        "kind": MANIFEST_KIND, "manifest_version": MANIFEST_VERSION,
        "sose": {"version": __version__, "commit": commit},
        "organization_id": config.organization_id, "root_seed": config.root_seed,
        "config": json.loads(config.canonical_json()),
        "config_sha256": config_sha256(config),
        "cut": {"next_tick": next_tick, "logical_time": logical_time},
        "seed_manifest": {"path": "seed-manifest.json", "digest": seeds.digest()},
        "references": {"path": REFERENCES, "checked": report["checked"], "dangling": report["dangling"]},
        "components": components,
        "files": {path.relative_to(output).as_posix(): _sha256(path) for path in sorted(files)},
    }
    _write_atomic(output / COMMERCE_MANIFEST, _dump(manifest))
    return manifest


def verify_commerce_export(output: Path | str) -> dict:
    """Fail unless every file the commerce manifest lists has its hash and every reference resolves."""
    output = Path(output)
    manifest = json.loads((output / COMMERCE_MANIFEST).read_text(encoding="utf-8"))
    if manifest.get("kind") != MANIFEST_KIND:
        raise ExportContractError(f"{output / COMMERCE_MANIFEST} is not a commerce export manifest")
    for relative, digest in manifest["files"].items():
        path = output / relative
        if not path.is_file() or _sha256(path) != digest:
            raise ExportContractError(f"{path} does not match the commerce manifest")
    config = load_config(manifest["config"])
    check_references(load_entities(output / c["partition"] for c in manifest["components"]),
                     last_tick=_last_tick(config, manifest["cut"]["logical_time"]))
    return manifest
