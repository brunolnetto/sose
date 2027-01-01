"""Write the integrated export of a commerce run at its cutoff, with one manifest (#1029).

The export of the declared ``commerce`` organization
(:mod:`sose.examples.organization_run.manifest`, #1078), under the file names
#1029 gave it: the canonical export (ADR-0013) of each of the five jobs, all at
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

import subprocess  # noqa: F401  (source_commit runs git through it; tests replace subprocess.run)
from pathlib import Path

from ..organization_run import manifest as _generic
from ..organization_run.manifest import MANIFEST_VERSION, REFERENCES, config_sha256, source_commit
from .config import ORGANIZATION, CommerceRunConfig, load_config
from .references import check_references

__all__ = ["COMMERCE_MANIFEST", "MANIFEST_KIND", "MANIFEST_VERSION", "REFERENCES", "RUN_MARKER", "claim_output",
           "config_sha256", "source_commit", "verify_commerce_export", "write_commerce_export"]

EXPORT = ORGANIZATION.export
COMMERCE_MANIFEST = EXPORT.manifest
RUN_MARKER = EXPORT.run_marker
MANIFEST_KIND = EXPORT.kind


def _check(rows, **kwargs) -> dict:
    return check_references(rows, **kwargs)  # looked up at each call: a test may replace it


def claim_output(output: Path | str, config: CommerceRunConfig) -> Path:
    """Claim ``output`` for this run; return its marker, ``commerce-run.json``.

    The directory must be absent, empty, or hold this same run (same configuration,
    so same seeds and cutoff) left part way: another run's cut is refused, never
    mixed in.
    """
    return _generic.claim_output(output, config, EXPORT)


def write_commerce_export(organization, config: CommerceRunConfig, output: Path | str, *,
                          commit: str | None) -> dict:
    """Export the five jobs of ``organization`` at the cutoff into ``output``; return the manifest.

    Raises :class:`~sose.examples.commerce_run.references.DanglingReferenceError`,
    after writing ``references.json`` and before the manifest, when a cross-domain
    reference does not resolve.
    """
    return _generic.write_organization_export(organization.jobs, load_config(config), output, commit=commit,
                                              export=EXPORT, check=_check)


def verify_commerce_export(output: Path | str) -> dict:
    """Fail unless every file the commerce manifest lists has its hash and every reference resolves."""
    return _generic.verify_organization_export(output, export=EXPORT, load=load_config, check=_check)
