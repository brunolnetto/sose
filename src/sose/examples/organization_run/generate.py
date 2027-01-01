"""Run a declared organization to its cutoff and write its export (#1029, #1078).

:func:`generate_organization_export` admits the organization
(:func:`~.admission.admit`), initializes its jobs from one run configuration
(:mod:`.config`), runs one trigger per tick up to the cutoff
(:class:`~.runtime.OrganizationRuntime`) and writes the export (:mod:`.manifest`).

The run continues where the durable state stands. Every job's tick is
idempotent, and the run resumes at the first trigger some job has not
committed, so a run stopped part way (``max_triggers``, a crash) and started
again on the same persistence writes the bytes of a run that never stopped.
Without ``persistence`` the run is held in memory and cannot resume; give a
durable store (SQLite) to resume one. A store holds one run: a store whose jobs
carry other seeds is refused.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from sose.persistence.memory import MemoryPersistence

from .admission import AdmittedOrganization, admit
from .config import OrganizationRunConfig, load_run_config
from .declaration import OrganizationDeclaration
from .manifest import (
    Checker,
    claim_output,
    source_commit,
    verify_organization_export,
    write_organization_export,
)
from .references import check_references

__all__ = ["OrganizationExport", "generate_organization_export", "verify_export"]

_AUTO = "auto"


@dataclass(frozen=True, slots=True)
class OrganizationExport:
    """The outcome of one call: the export's manifest once the cutoff is reached."""

    output: Path
    # Triggers run by this call, and the next tick every job will run.
    triggers_run: int
    next_tick: int
    # None until the cutoff is reached and the export is written.
    manifest: dict[str, Any] | None
    # The statically admitted organization definition's fingerprint.
    static_fingerprint: str | None = None

    @property
    def complete(self) -> bool:
        return self.manifest is not None


def _check_store(jobs, config: OrganizationRunConfig) -> None:
    """A store already holding jobs must hold this run's: same seeds, not past the cutoff."""
    for job in jobs:
        state = job.state()
        if state is None:
            continue
        seed = job.definition.config_model.model_validate_json(state.config_json).random_seed
        if seed != config.seed(job.job_id):
            raise ValueError(f"the store holds job {job.job_id} with another seed: it belongs to another run")
        if state.next_tick > config.triggers:
            raise ValueError(f"job {job.job_id} is past the cutoff tick {config.triggers}")


def _admitted(organization: AdmittedOrganization | OrganizationDeclaration | str) -> AdmittedOrganization:
    return organization if isinstance(organization, AdmittedOrganization) else admit(organization)


def _checker(organization: AdmittedOrganization) -> Checker:
    return partial(check_references, references=organization.references, rules=organization.rules)


def generate_organization_export(
    organization: AdmittedOrganization | OrganizationDeclaration | str,
    config: OrganizationRunConfig | Mapping[str, Any] | Path | str, output: Path | str, *,
    persistence=None, max_triggers: int | None = None, commit: str | None = _AUTO,
    check: Checker | None = None,
) -> OrganizationExport:
    """Run ``organization`` with ``config`` to its cutoff and write the export into ``output``.

    ``organization`` is admitted, a declaration, a bundled id or a declaration file.
    ``config`` is a configuration model, a mapping or a ``.toml`` or ``.json`` file.
    ``max_triggers`` bounds the triggers this call runs; the export is written only
    once every job reached the cutoff. ``commit`` is the SOSE commit the manifest
    records, detected from the checkout by default. ``check`` replaces the
    organization's referential check.
    """
    from .runtime import OrganizationRuntime  # the domains need the optional simpy

    organization = _admitted(organization)
    config, output = load_run_config(organization.config_model, config), Path(output)
    if max_triggers is not None and max_triggers < 0:
        raise ValueError("max_triggers must not be negative")
    persistence = MemoryPersistence() if persistence is None else persistence
    runtime = OrganizationRuntime(organization, persistence)
    _check_store(runtime.jobs, config)
    export = organization.declaration.export
    claim_output(output, config, export)
    runtime.initialize(config)
    start = min(job.state().next_tick for job in runtime.jobs)
    stop = config.triggers if max_triggers is None else min(config.triggers, start + max_triggers)
    for index in range(start, stop):
        runtime.run_trigger(f"t{index}")
    outcome = partial(OrganizationExport, output=output, triggers_run=stop - start, next_tick=stop,
                      static_fingerprint=organization.static_fingerprint)
    if stop < config.triggers:
        return outcome(manifest=None)
    manifest = write_organization_export(runtime.jobs, config, output, export=export,
                                         commit=source_commit() if commit == _AUTO else commit,
                                         check=check or _checker(organization))
    return outcome(manifest=manifest)


def verify_export(organization: AdmittedOrganization | OrganizationDeclaration | str, output: Path | str) -> dict:
    """Fail unless every file the manifest lists has its hash and every reference resolves."""
    organization = _admitted(organization)
    return verify_organization_export(output, export=organization.declaration.export,
                                      load=partial(load_run_config, organization.config_model),
                                      check=_checker(organization))
