"""Build and publish a run's canonical export at its current cut (#751, #752; TRD-0008 §3.2).

Export is on demand (decision 4): it reads the job's committed state, never runs
a tick, and never writes to operational persistence.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from sose import __version__
from sose.export import (
    AttributeColumn,
    Cut,
    DatasetEntry,
    ExportContractError,
    Manifest,
    Run,
    encode_rows,
    store_namespace,
    validate_dataset_file,
)
from sose.export import identity as ids
from sose.export.manifest import contract_version_of
from sose.export.schema import major
from sose.jobs.model import SimulationJobState

from .entity_datasets import entity_and_state_entry_datasets
from .job_datasets import job_trigger_datasets
from .occupancy_datasets import resource_occupancy_datasets
from .posting_datasets import posting_entry_datasets
from .preemption_datasets import resource_preemption_datasets
from .resource_datasets import resource_interval_datasets
from .run import EntityReader, require_committed_cut, select_run, sha256_text
from .source import BuiltDataset, DatasetBuilder, ExportSource
from .writer import PublishResult, publish

PRODUCER = {"name": "sose", "version": __version__}

# Dataset kinds this release produces: entities and state entries (#751), resource
# intervals and job triggers (#752), resource occupancies (#838), preemptive grants (#909),
# posting lines (#1033).
DATASET_BUILDERS: tuple[DatasetBuilder, ...] = (
    entity_and_state_entry_datasets, resource_interval_datasets, resource_occupancy_datasets,
    resource_preemption_datasets, job_trigger_datasets, posting_entry_datasets,
)


def run_namespace(persistence: object, namespace: str | None = None) -> str:
    """The store namespace of the run; a caller may name one only for stores without one."""
    own = store_namespace(persistence)
    if namespace is None or namespace == own:
        return own
    if hasattr(persistence, "namespace"):
        raise ExportContractError(
            f"the store's namespace is {own!r}; it cannot be exported as {namespace!r}"
        )
    if not isinstance(namespace, str) or not namespace:
        raise ExportContractError("store namespace must be a non-empty string")
    return namespace


def _run(state: SimulationJobState, namespace: str) -> Run:
    attestation = state.organization_attestation
    organization = None if attestation is None else {
        "organization_id": attestation.organization_id,
        "component_id": attestation.component_id,
        "definition_fingerprint": attestation.definition_fingerprint,
        "config_epoch": attestation.config_epoch,
    }
    return Run(
        run_id=ids.run_id(namespace, state.job_id, state.domain_name),
        store_namespace=namespace, job_id=state.job_id, owner_id=state.job_id,
        domain_name=state.domain_name, config_revision=state.config_revision,
        config_sha256=sha256_text(state.config_json),
        workload_sha256=None if state.workload_json is None else sha256_text(state.workload_json),
        organization=organization,
    )


def _entry(run: Run, next_tick: int, built: BuiltDataset) -> tuple[DatasetEntry, bytes]:
    schema = built.schema
    dataset = ids.dataset_id(run.run_id, schema.name, schema.major)
    batch = ids.batch_id(dataset, next_tick)
    rows = [{**row, "run_id": run.run_id, "batch_id": batch} for row in built.rows]
    rows.sort(key=lambda row: tuple(row[key] for key in schema.row_key))
    raw = encode_rows(rows)
    entry = DatasetEntry(schema=schema, dataset_id=dataset, batch_id=batch, row_count=len(rows),
                         content_sha256=hashlib.sha256(raw).hexdigest(), path=f"{schema.name}.jsonl")
    validate_dataset_file(entry, raw, run=run.run_id)
    return entry, raw


def build_export(
    source: ExportSource, *, namespace: str,
    builders: Sequence[DatasetBuilder] = DATASET_BUILDERS,
) -> tuple[Manifest, dict[str, bytes]]:
    """The validated manifest and the bytes of each dataset file, by manifest path."""
    state = source.state
    run = _run(state, namespace)
    built = sorted((item for builder in builders for item in builder(source)),
                   key=lambda item: item.schema.name)
    entries = [_entry(run, state.next_tick, item) for item in built]
    cut = Cut(next_tick=state.next_tick, logical_time=state.logical_time.isoformat(),
              source_event_offsets=source.records.source_event_offsets)
    version = contract_version_of(item.schema.kind for item in built)
    manifest = Manifest(
        contract_version=version,
        export_id=ids.export_id(run.run_id, major(version), state.next_tick),
        run=run, cut=cut, producer=dict(PRODUCER),
        datasets=tuple(entry for entry, _ in entries),
    )
    return manifest, {entry.path: raw for entry, raw in entries}


def export_run(
    persistence, entities: EntityReader, *, job_id: str, root: Path | str,
    attribute_columns: tuple[AttributeColumn, ...] = (), namespace: str | None = None,
    builders: Sequence[DatasetBuilder] = DATASET_BUILDERS, charts: tuple = (),
) -> PublishResult:
    """Export job ``job_id`` of ``persistence`` at its current committed cut.

    ``charts`` are the charts of accounts of the run's posting entries; a run with
    entries of a chart not given is refused (#1033).
    """
    state = require_committed_cut(persistence.job_state(job_id))
    records = select_run(persistence.events(), entities, owner_id=state.job_id)
    source = ExportSource(persistence=persistence, state=state, records=records,
                          attribute_columns=attribute_columns, charts=tuple(charts))
    manifest, files = build_export(source, namespace=run_namespace(persistence, namespace),
                                   builders=builders)
    return publish(Path(root), manifest, files)


def export_job(job, root: Path | str, *, namespace: str | None = None,
               charts: tuple = ()) -> PublishResult:
    """Export a ``SimulationJob`` at its current cut, with its domain's attribute types.

    The columns are those of the job's configuration (``export_attributes_for``,
    #1067): an opt-in feature's columns are emitted at every cut of a run that
    configures it.
    """
    definition = job.definition
    state = require_committed_cut(job.persistence.job_state(job.job_id))
    columns = definition.export_attributes_for(definition.config_model.model_validate_json(state.config_json),
                                               workload=state.workload_json is not None)
    return export_run(job.persistence, job.domain_persistence, job_id=job.job_id, root=root,
                      attribute_columns=columns, namespace=namespace, charts=charts)
