"""Telemetry and validation of a Fleet workload run (#772, #774, #775).

A workload job draws every trip quantity from the ``CounterRandomSource`` of the
``Engine`` its definition builds (``definition.build_runtime``), seeded as TRD-0007
resolves it. ``job_telemetry`` rebuilds that engine on the job's store, at the job's
last completed tick, and generates the telemetry of its stored trips with the
engine's own source (``telemetry_generation.engine_telemetry``), so the telemetry's
speed is the speed that set each trip's duration. Building the engine writes nothing.

``validate_job`` validates every tenant partition of the run together with the
telemetry batch of its window ``[start_at, logical_time)`` (``validation``).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

from .assignment import Interval
from .diagnostics import Allowance, Provenance
from .domain_config import FleetDomainConfig
from .quantities import DEFAULT_MODEL, QuantityModel
from .telemetry import TelemetryObservation, TelemetryPolicy
from .telemetry_generation import DEFAULT_POLICY, engine_telemetry
from .validation import Snapshot, ValidationReport, partitions, validate_partition


def job_runtime(job: Any) -> tuple[Any, FleetDomainConfig]:
    """The engine of ``job`` at its last completed tick, and the job's configuration."""
    state = job.state()
    if state is None:
        raise ValueError(f"job {job.job_id} is not initialized")
    config = job.definition.config_model.model_validate_json(state.config_json)
    _, engine = job.definition.build_runtime(job.domain_persistence, config, state.logical_time,
                                             state.next_tick, owner_id=job.job_id)
    return engine, config


def job_telemetry(job: Any, tenant: str, *, policy: TelemetryPolicy = DEFAULT_POLICY,
                  model: QuantityModel = DEFAULT_MODEL) -> Iterator[TelemetryObservation]:
    """The telemetry of ``tenant``'s trips in a workload run, cut at its logical time."""
    engine, config = job_runtime(job)
    return engine_telemetry(engine, tenant, config.dataset(), until=engine.context.clock.now,
                            policy=policy, model=model)


def validate_job(job: Any, *, policy: TelemetryPolicy = DEFAULT_POLICY,
                 allowances: Iterable[Allowance] = (), provenance: Provenance | None = None
                 ) -> tuple[ValidationReport, ...]:
    """One report per tenant of a workload run, with that tenant's telemetry batch."""
    engine, config = job_runtime(job)
    window = Interval(config.start_at, engine.context.clock.now)
    allowances, store = tuple(allowances), Snapshot(job.domain_persistence)
    return tuple(
        validate_partition(store, tenant, telemetry=job_telemetry(job, tenant, policy=policy),
                           window=window, allowances=allowances, provenance=provenance)
        for tenant in partitions(store))
