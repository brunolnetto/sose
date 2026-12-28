"""Run one commerce organization to its cutoff and write its integrated export (#1029).

:func:`generate_commerce_export` initializes the five jobs of
:class:`~sose.examples.commerce_organization.CommerceOrganization` from one
configuration (:mod:`.config`), runs one trigger per tick up to the cutoff and
writes the export (:mod:`.manifest`).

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
from pathlib import Path
from typing import Any

from sose.persistence.memory import MemoryPersistence

from ..commerce_organization import CommerceOrganization
from .config import CommerceRunConfig, load_config
from .manifest import claim_output, source_commit, write_commerce_export

__all__ = ["CommerceExport", "generate_commerce_export"]

_AUTO = "auto"


@dataclass(frozen=True, slots=True)
class CommerceExport:
    """The outcome of one call: the export's manifest once the cutoff is reached."""

    output: Path
    # Triggers run by this call, and the next tick every job will run.
    triggers_run: int
    next_tick: int
    # None until the cutoff is reached and the export is written.
    manifest: dict[str, Any] | None

    @property
    def complete(self) -> bool:
        return self.manifest is not None


def _check_store(organization: CommerceOrganization, config: CommerceRunConfig) -> None:
    """A store already holding jobs must hold this run's: same seeds, not past the cutoff."""
    for job in organization.jobs:
        state = job.state()
        if state is None:
            continue
        seed = job.definition.config_model.model_validate_json(state.config_json).random_seed
        if seed != config.seed(job.job_id):
            raise ValueError(f"the store holds job {job.job_id} with another seed: it belongs to another run")
        if state.next_tick > config.triggers:
            raise ValueError(f"job {job.job_id} is past the cutoff tick {config.triggers}")


def generate_commerce_export(
    config: CommerceRunConfig | Mapping[str, Any] | Path | str, output: Path | str, *,
    persistence=None, max_triggers: int | None = None, commit: str | None = _AUTO,
) -> CommerceExport:
    """Run the organization of ``config`` to its cutoff and write the export into ``output``.

    ``config`` is a :class:`~.config.CommerceRunConfig`, a mapping or a ``.toml``
    or ``.json`` file. ``max_triggers`` bounds the triggers this call runs; the
    export is written only once every job reached the cutoff. ``commit`` is the
    SOSE commit the manifest records, detected from the checkout by default.
    """
    config, output = load_config(config), Path(output)
    if max_triggers is not None and max_triggers < 0:
        raise ValueError("max_triggers must not be negative")
    persistence = MemoryPersistence() if persistence is None else persistence
    organization = CommerceOrganization(persistence)
    _check_store(organization, config)
    claim_output(output, config)
    organization.initialize(**config.initialize_kwargs())
    start = min(job.state().next_tick for job in organization.jobs)
    stop = config.triggers if max_triggers is None else min(config.triggers, start + max_triggers)
    for index in range(start, stop):
        organization.run_trigger(f"t{index}")
    if stop < config.triggers:
        return CommerceExport(output=output, triggers_run=stop - start, next_tick=stop, manifest=None)
    manifest = write_commerce_export(organization, config, output,
                                     commit=source_commit() if commit == _AUTO else commit)
    return CommerceExport(output=output, triggers_run=stop - start, next_tick=stop, manifest=manifest)
