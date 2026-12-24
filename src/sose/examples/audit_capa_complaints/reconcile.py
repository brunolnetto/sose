"""Seed and reconcile the canonical Audit, CAPA and complaints reference run (#738).

``seed`` records the configured audits (``planned`` until their scheduled start)
and defines the durable quality-engineer pool. ``reconcile`` runs once per job
tick and takes every step due at the engine's logical ``now``: CAPAs first (so a
CAPA closed this tick closes its finding or complaint in the same tick), then
audits and their findings (``audits.py``), then complaints (``complaints.py``),
each received at its configured time.

All progress is read back from the store, so a restarted job resumes where the
previous one stopped, and a replayed tick changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.core.runtime import ResourceDefinition
from sose.domain.entity import Entity

from . import identity, lifecycle
from . import vocabulary as v
from .audits import advance_audit
from .capa import advance_capas
from .complaints import advance_complaints
from .config import AuditCapaComplaintsConfig
from .entities import new_entity
from .flow import Flow


@dataclass(frozen=True, slots=True)
class AuditCapaComplaintsSeed:
    """The bootstrap state of a canonical run: the job that owns its records."""

    owner_id: str


def define_engineers(uow: Any, config: AuditCapaComplaintsConfig) -> None:
    uow.save_resource_definition(ResourceDefinition(v.ENGINEER_RESOURCE, capacity=config.engineers))


def seed(persistence: Any, config: AuditCapaComplaintsConfig, owner_id: str) -> AuditCapaComplaintsSeed:
    """Record the audit programme and define the engineer pool."""
    at = config.start_at
    audits = [new_entity(v.AUDIT, identity.audit_id(owner_id, ordinal), {
        "owner_id": owner_id, "ordinal": ordinal, "area": case.area,
        "scheduled_at": (at + case.start_after).isoformat(), "requirements": case.requirements,
    }, at) for ordinal, case in enumerate(config.audits)]
    with persistence.transaction() as uow:
        for audit in audits:
            if uow.get_entity(v.AUDIT, audit.id) is None:
                uow.save_entity(audit)
        define_engineers(uow, config)
    return AuditCapaComplaintsSeed(owner_id=owner_id)


class ScriptedResponder:
    """Screening, verdicts, actions and effectiveness read from the configuration."""

    def __init__(self, store: Any, config: AuditCapaComplaintsConfig, owner: str) -> None:
        self.store, self.config, self.owner = store, config, owner

    def _complaint(self, complaint: Entity):
        return self.config.complaints[complaint.attributes["ordinal"]]

    def duplicate_of(self, complaint: Entity) -> str | None:
        target = self._complaint(complaint).duplicate_of
        return None if target is None else identity.complaint_id(self.owner, target)

    def verdict(self, complaint: Entity) -> tuple[str, str]:
        case = self._complaint(complaint)
        return case.verdict, case.reason

    def action(self, complaint: Entity) -> str:
        return self._complaint(complaint).action

    def effective(self, capa: Entity) -> bool:
        source = self.store.entity(capa.attributes["source_entity_type"], capa.attributes["source_id"])
        if source.entity_type == v.COMPLAINT:
            failures = self._complaint(source).ineffective_rounds
        else:
            audit = self.store.entity(v.AUDIT, source.attributes["audit_id"])
            case = self.config.audits[audit.attributes["ordinal"]]
            failures = case.findings[source.attributes["ordinal"]].ineffective_rounds
        return capa.attributes["rounds"] >= failures


def _complaints(engine: Any, config: AuditCapaComplaintsConfig, owner: str) -> list[Entity]:
    """Every complaint received by ``now``, recorded at its configured time."""
    found = []
    for ordinal, case in enumerate(config.complaints):
        complaint_id = identity.complaint_id(owner, ordinal)
        complaint = engine.persistence.entity(v.COMPLAINT, complaint_id)
        if complaint is None and config.start_at + case.received_after <= lifecycle.now(engine):
            complaint = lifecycle.record_complaint(engine, complaint_id, ordinal=ordinal,
                                                   product=case.product, channel=case.channel)
        if complaint is not None:
            found.append(complaint)
    return found


def _capa_sources(config: AuditCapaComplaintsConfig, owner: str) -> list[str]:
    sources = [identity.finding_id(identity.audit_id(owner, n), m)
               for n, audit in enumerate(config.audits) for m in range(len(audit.findings))]
    return sources + [identity.complaint_id(owner, n) for n in range(len(config.complaints))]


def reconcile(persistence: Any, engine: Any, backend: Any, config: AuditCapaComplaintsConfig,
              bootstrap: AuditCapaComplaintsSeed) -> None:
    """Take every step of the configured run that is due at the engine's ``now``."""
    persistence = entity_reads_of(persistence)
    owner = bootstrap.owner_id
    flow = Flow(engine, backend, config, ScriptedResponder(persistence, config, owner))
    advance_capas(flow, (persistence.entity(v.CAPA, identity.capa_id(source))
                         for source in _capa_sources(config, owner)))
    for ordinal, case in enumerate(config.audits):
        advance_audit(flow, case, persistence.entity(v.AUDIT, identity.audit_id(owner, ordinal)))
    advance_complaints(flow, _complaints(engine, config, owner))
