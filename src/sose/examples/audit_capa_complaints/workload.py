"""Workload mode of the Audit, CAPA and complaints domain (#738, ADR-0012).

Opt-in: a job without ``[domain.workload]`` runs the canonical reference
unchanged. A workload case is one customer complaint (``workload_chart``) whose
arrival is its receipt; the CAPAs upheld complaints open are canonical
``acc_capa`` records. The workload seed defines the engineer pool, as the
canonical seed does, but records no audit: the audit metric has no population in
workload mode. Every complaint:

- is screened ``delays.screen`` after its arrival (workload screening finds no
  duplicate) and waits for a quality engineer from the finite pool;
- ``delays.investigate`` after its assignment takes the ``verdict`` decision and,
  when upheld, the ``action`` decision; a ``raise_capa`` action opens a CAPA;
- takes the ``effectiveness`` decision at each effectiveness check of its CAPA.

Steps are taken at planning boundaries, so workload times are quantized by
``tick_step`` (TRD-0007 §3.4). Each decision is keyed by the case's version when it
is taken and recorded by the transition it dispatches, and is taken only while its
outcome is not yet recorded, so a retried or restarted tick never takes it twice.
"""

from __future__ import annotations

from typing import Any

from sose.api import Entity, EntityType
from sose.core.entity_reads import entity_reads_of
from sose.workload.decisions import DecisionPoint, decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadRun, WorkloadSupport

from . import identity
from . import vocabulary as v
from .capa import advance_capas
from .complaints import advance_complaints
from .config import AuditCapaComplaintsConfig
from .flow import Flow
from .reconcile import define_engineers
from .workload_chart import (
    ACTION,
    CASE_TYPE,
    DECISION_POINTS,
    EFFECTIVENESS,
    VERDICT,
    WorkloadComplaintChart,
)

# Values a complaint takes when the workload spec does not draw the attribute.
DEFAULTS: dict[str, object] = {"product": "unspecified", "channel": "email"}
_LABEL = frozenset({"categorical", "constant"})
ATTRIBUTES = {"product": _LABEL, "channel": _LABEL}
SETTLED = frozenset({"merged", "closed"})


def complaint_attributes(attributes: dict[str, object]) -> dict[str, object]:
    """The drawn attributes, completed with ``DEFAULTS`` and checked, plus the progress record."""
    values = {**DEFAULTS, **attributes}
    for name in DEFAULTS:
        if not isinstance(values[name], str) or not values[name]:
            raise ValueError(f"workload attribute {name!r} is a label, not {values[name]!r}")
    return {**{name: values[name] for name in DEFAULTS}, "checks": 0}


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    # ``key`` is the driver's case key ("sose.workload.case", owner_id, ...): the case
    # records the job that owns it, as every canonical record does.
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes={**complaint_attributes(attributes),
                                               "owner_id": key[1]})


def seed(persistence, config: AuditCapaComplaintsConfig, *, owner_id: str) -> None:
    """Define the engineer pool; workload mode records no audit."""
    with persistence.transaction() as uow:
        define_engineers(uow, config)


class ComplaintRun:
    """The ``Responder`` of workload mode: each open choice is a sampled decision."""

    def __init__(self, engine: Any, run: WorkloadRun) -> None:
        self.engine, self.run = engine, run
        self.store = engine.persistence

    def decide(self, case: Entity, point: DecisionPoint, **kwargs: object) -> str:
        """Take one sampled decision at the case's version; its command is consumed once."""
        visit = case.version
        chosen = decide(self.engine, case, point=point, spec=self.run.spec,
                        domain=self.run.domain, visit=visit, event_kwargs=kwargs)
        command = self.engine.context.commands.create(
            chosen.event, target=case, correlation_id=case.id, payload=kwargs,
            key=("sose.workload.decision", case.id, point.name, visit))
        self.engine.dispatch(command, once=True)
        return chosen.event

    def _recorded(self, case: Entity, point: DecisionPoint, name: str) -> object:
        if name not in case.attributes:
            self.decide(case, point)
            case = self.store.entity(CASE_TYPE, case.id)
        return case.attributes[name]

    def duplicate_of(self, complaint: Entity) -> str | None:
        return None

    def verdict(self, complaint: Entity) -> tuple[str, str]:
        if self._recorded(complaint, VERDICT, "verdict") == "uphold":
            return "uphold", ""
        return "reject", "no_defect_found"

    def action(self, complaint: Entity) -> str:
        return str(self._recorded(complaint, ACTION, "action"))

    def effective(self, capa: Entity) -> bool:
        case = self.store.entity(CASE_TYPE, capa.attributes["source_id"])
        if case.attributes["checks"] <= capa.attributes["rounds"]:
            self.decide(case, EFFECTIVENESS)
            case = self.store.entity(CASE_TYPE, case.id)
        return case.attributes["last_effectiveness"] == "effective"


def arrived_cases(persistence: Any, engine: Any, run: WorkloadRun) -> list[Entity]:
    """Every created complaint, in arrival order.

    The driver schedules each arrival within the tick that creates the case, so a
    case has arrived by the time the tick reconciles.
    """
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    return [persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                           run.support, index))
            for index in range(created)]


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open CAPA, then every open complaint."""
    persistence = entity_reads_of(persistence)
    flow = Flow(engine, backend, config, ComplaintRun(engine, run))
    cases = [case for case in arrived_cases(persistence, engine, run) if case.state not in SETTLED]
    advance_capas(flow, (persistence.entity(v.CAPA, identity.capa_id(case.id)) for case in cases))
    advance_complaints(flow, [flow.reread(case) for case in cases])


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, WorkloadComplaintChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes=ATTRIBUTES,
    seed=seed,
    decision_points=DECISION_POINTS,
)
