"""Workload-mode wiring of ``SimulationJob`` (ADR-0012, TRD-0007)."""

from __future__ import annotations

from sose.domain.config import DomainDefinition
from sose.forecast import register_forecast_types
from sose.jobs.model import SimulationJobState
from sose.workload.driver import register_workload_types, tick_case_ids, top_up
from sose.workload.forecast import issue_due
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadRun, require_workload_support

# ``initialize``/``apply_config`` without a workload argument do not check it.
UNSET = object()


class _WorkloadMixin:
    job_id: str
    definition: DomainDefinition
    domain_warehouse: object
    transition_authority: object
    organization_attestation: object
    _tick_workload: WorkloadSpec | None = None

    def _resolve_workload(self, workload, config) -> str | None:
        """Validate a workload for this job and return its canonical JSON (FR-5).

        Raises before anything is written when the domain does not support
        workload mode or the spec does not fit the domain.
        """
        if workload is None or workload is UNSET:
            return None
        spec = workload if isinstance(workload, WorkloadSpec) else WorkloadSpec.model_validate(workload)
        require_workload_support(self.definition, spec)
        if self.domain_warehouse is not None:
            raise ValueError("workload mode does not support a domain warehouse yet")
        if self.transition_authority is not None or self.organization_attestation is not None:
            raise ValueError("workload mode does not support attested jobs yet")
        return spec.with_seed(config.random_seed).canonical_json()

    def _require_same_workload(self, state: SimulationJobState, workload) -> None:
        """The workload is bootstrap-only (FR-6)."""
        if workload is UNSET:
            return
        stored = None if state.workload_json is None else WorkloadSpec.model_validate_json(
            state.workload_json,
        )
        given = None if workload is None else (
            workload if isinstance(workload, WorkloadSpec) else WorkloadSpec.model_validate(workload)
        )
        if stored is not None and given is not None and given.seed is None:
            stored = stored.model_copy(update={"seed": None})
        if stored != given:
            raise ValueError(
                f"job {self.job_id}: the workload is bootstrap-only and differs from "
                "the one it was initialized with"
            )

    def _seed_for(self, state: SimulationJobState):
        if state.workload_json is None:
            return self.definition.seed
        support = self.definition.workload
        if support is None:
            raise ValueError(f"domain {self.definition.name!r} no longer supports workload mode")
        return support.seed

    def _load_tick_workload(self, state: SimulationJobState) -> None:
        self._tick_workload = None if state.workload_json is None else (
            WorkloadSpec.model_validate_json(state.workload_json)
        )

    def _register_tick_workload(self, engine) -> None:
        if self._tick_workload is not None:
            register_workload_types(engine.registry, self.definition.workload)
            if self._tick_workload.forecast is not None:
                register_forecast_types(engine.registry)

    def _top_up_workload(self, engine, config) -> None:
        if self._tick_workload is None:
            return
        top_up(engine, spec=self._tick_workload, support=self.definition.workload,
               domain=self.definition.name, start_at=config.start_at)

    def _reconcile_workload(self, *, engine, backend, config) -> bool:
        """Run the workload reconciler instead of the canonical one; False if none."""
        if self._tick_workload is None:
            return False
        support = self.definition.workload
        case_ids = tick_case_ids(
            engine.persistence, owner_id=self.job_id, spec=self._tick_workload,
            support=support, domain=self.definition.name,
        )
        run = WorkloadRun(spec=self._tick_workload, domain=self.definition.name, support=support)
        support.reconcile_cases(self.domain_persistence, engine, backend, config, case_ids, run)
        # Opt-in (#755): forecasts whose cutoff is now, from buckets that already ended.
        issue_due(engine.persistence, engine, run=run, config=config)
        return True
