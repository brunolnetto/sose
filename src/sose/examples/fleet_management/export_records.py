"""What the Fleet export reads from a workload run (#777).

Two parts, both read-only:

- ``entity_builder``: a canonical ``DatasetBuilder`` for the Fleet records that the
  canonical selection leaves out because no ``entity.state_transition`` names them:
  tenants, fleets, drivers and maintenance associations (recorded by the job's seed or
  by reactions) and fuel and toll transactions (immutable, without a lifecycle). They
  are selected by the dataset's own tenants, whose identities recompute from
  ``fleet_dataset_id`` (``dataset.md``, section 4), so a record of another dataset in
  the same store is never exported.
- ``build_records``: the record tables. The run's telemetry (#774, generated with the
  job engine's own source, as ``workload_telemetry`` does), the corrupted variants of
  the reference set (#776) with their ledger, and the validation diagnostics (#775) of
  the reference data and of every variant. Each variant is validated with
  ``anomaly_validation``: its marks are provenance flags and its declared kinds are
  allowances, so an intentional anomaly is ``flagged``, never a violation.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sose.sinks.canonical_export import BuiltDataset, DatasetBuilder, ExportSource
from sose.sinks.canonical_export.entity_datasets import entity_dataset

from .anomalies import plan_from_config
from .anomaly_records import ReferenceSet, observation_record, rows_sha256, transaction_records
from .anomaly_validation import anomaly_allowances, validate_variant
from .anomaly_variants import AnomalyVariant, anomaly_manifest, config_variants
from .assignment import Interval
from .config import FleetDatasetConfig
from .diagnostics import VERDICTS
from .entities import ENTITY_TYPES
from .export_files import RecordTable
from .export_schemas import (
    COPY,
    DIAGNOSTIC_SCHEMA,
    LEDGER_SCHEMA,
    REFERENCE,
    TELEMETRY_SCHEMA,
    VARIANT_SCHEMAS,
    record_type,
)
from .maintenance import MAINTENANCE_TYPE
from .telemetry import TelemetryObservation, TelemetryPolicy, fingerprint
from .telemetry_generation import engine_telemetry
from .transactions import TRANSACTION_TYPES
from .validation import Snapshot, ValidationReport, validate_partition

# Fleet records with no lifecycle transition, exported by ``entity_builder``.
UNTRANSITIONED_TYPES = (*ENTITY_TYPES, MAINTENANCE_TYPE, *TRANSACTION_TYPES)


def entity_builder(tenants: Iterable[str]) -> DatasetBuilder:
    """Entity datasets of the dataset's records that no transition names."""
    owned = frozenset(tenants)

    def build(source: ExportSource) -> Iterator[BuiltDataset]:
        selected = source.records.entities
        for entity_type in UNTRANSITIONED_TYPES:
            if entity_type in selected:
                continue
            entities = sorted((entity for entity in source.persistence.entities()
                               if entity.entity_type == entity_type
                               and entity.attributes.get("tenant_id") in owned),
                              key=lambda entity: entity.id)
            if entities:
                yield entity_dataset(entity_type, entities, source)

    return build


@dataclass(frozen=True)
class RunData:
    """The reference data of one run: a snapshot of its store, tenants, telemetry, window."""

    store: Any
    config: FleetDatasetConfig
    tenants: tuple[str, ...]
    telemetry: Mapping[str, tuple[TelemetryObservation, ...]]
    window: Interval
    policy: TelemetryPolicy

    def reference(self) -> ReferenceSet:
        """Telemetry then transactions, tenant by tenant (``anomaly_records``)."""
        return ReferenceSet.of(record for tenant in self.tenants for record in (
            *(observation_record(item) for item in self.telemetry[tenant]),
            *transaction_records(self.store, tenant)))


def run_data(engine: Any, config: FleetDatasetConfig, tenants: Sequence[str],
             policy: TelemetryPolicy) -> RunData:
    """The telemetry of every tenant, drawn from the run engine's own source."""
    until = engine.context.clock.now
    telemetry = {tenant: tuple(engine_telemetry(engine, tenant, config, until=until,
                                                policy=policy))
                 for tenant in tenants}
    window = Interval(config.start_at, until)
    # One read of the store serves every validation (``validation.Snapshot``).
    return RunData(Snapshot(engine.persistence), config, tuple(tenants), telemetry, window,
                   policy)


def with_copies(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Variant rows with ``copy``: how many earlier rows share the row's natural key."""
    seen: Counter[tuple[Any, ...]] = Counter()
    out = []
    for row in rows:
        kind = record_type(row)
        key = (kind, *(row[name] for name in VARIANT_SCHEMAS[kind].row_key if name != COPY))
        out.append({**row, COPY: seen[key]})
        seen[key] += 1
    return out


def diagnostic_rows(reports: Sequence[ValidationReport]) -> list[dict[str, Any]]:
    return [{**item.as_row(), "tenant_id": report.tenant, "position": position}
            for report in reports for position, item in enumerate(report.diagnostics)]


def summarize(reports: Sequence[ValidationReport]) -> dict[str, object]:
    """The validation record of the manifest: verdict and rule counts and a digest."""
    rules: dict[str, Counter[str]] = {}
    for report in reports:
        for item in report.diagnostics:
            rules.setdefault(item.rule, Counter())[item.verdict] += 1
    verdicts = Counter(item.verdict for report in reports for item in report.diagnostics)
    return {"ok": all(report.ok for report in reports),
            "complete": all(report.complete for report in reports),
            "partitions": len(reports),
            "verdicts": {verdict: verdicts[verdict] for verdict in VERDICTS},
            "rules": {rule: dict(sorted(counts.items())) for rule, counts in sorted(rules.items())},
            "diagnostics_sha256": rows_sha256(diagnostic_rows(reports))}


def _variant_tables(name: str, variant: AnomalyVariant, data: RunData
                    ) -> tuple[list[RecordTable], dict[str, object]]:
    rows = with_copies(variant.rows)
    tables = [RecordTable(schema, name, tuple(row for row in rows if record_type(row) == kind))
              for kind, schema in VARIANT_SCHEMAS.items()]
    reports = validate_variant(data.store, variant.rows, window=data.window)
    tables.append(RecordTable(LEDGER_SCHEMA, name,
                              tuple(entry.as_row() for entry in variant.ledger)))
    tables.append(RecordTable(DIAGNOSTIC_SCHEMA, name, tuple(diagnostic_rows(reports))))
    return tables, summarize(reports)


@dataclass(frozen=True)
class Records:
    """The record tables and what the manifest records about them."""

    tables: tuple[RecordTable, ...]
    reference_validation: Mapping[str, object]
    provenance: Mapping[str, object]


def build_records(data: RunData) -> Records:
    """Every record table of the run, and the telemetry, anomaly and validation records."""
    reports = tuple(validate_partition(data.store, tenant, telemetry=data.telemetry[tenant],
                                       window=data.window) for tenant in data.tenants)
    telemetry_rows = tuple(item.as_row() for tenant in data.tenants
                           for item in data.telemetry[tenant])
    tables = [RecordTable(TELEMETRY_SCHEMA, REFERENCE, telemetry_rows),
              RecordTable(DIAGNOSTIC_SCHEMA, REFERENCE, tuple(diagnostic_rows(reports)))]
    validation: dict[str, object] = {"reference": summarize(reports), "variants": {}}
    anomalies: dict[str, object] | None = None
    if data.config.anomalies:
        reference = data.reference()
        variants = config_variants(data.config, reference)
        for name in sorted(variants):
            variant_tables, summary = _variant_tables(name, variants[name], data)
            tables.extend(variant_tables)
            validation["variants"][name] = summary  # type: ignore[index]
        anomalies = anomaly_manifest(reference, plan_from_config(data.config), data.config.seed,
                                     variants)
    validation["allowances"] = [{"flag": item.flag, "rules": sorted(item.rules)}
                                for item in anomaly_allowances()]
    provenance = {
        "telemetry": {"policy": data.policy.describe(), "fingerprint": fingerprint(data.policy),
                      "window": {"start": data.window.start.isoformat(),
                                 "end": data.window.end.isoformat()}},
        "anomaly_manifest": anomalies, "validation": validation,
    }
    return Records(tuple(tables), validation["reference"], provenance)  # type: ignore[arg-type]

