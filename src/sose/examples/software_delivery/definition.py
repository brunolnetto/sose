"""The Software delivery ``DomainDefinition`` (#735).

It is admitted by ``sose.examples.catalog.metric_domain_catalog``, not by
``builtin_catalog``, whose domains the #702 canonical byte-identity baseline pins.
"""

from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import SoftwareDeliveryConfig
from .foundation import REGISTERED_ENTITY_TYPES, build_runtime
from .identity import CHANGE, DEPLOYMENT, DOMAIN, INCIDENT, PIPELINE_RUN, RELEASE
from .simulation import reconcile_reference, seed_reference
from .workload import CASE_TYPE, workload_support


def _build(persistence: Persistence, config: SoftwareDeliveryConfig, now: datetime, tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick, step=config.tick_step,
                         random_seed=config.random_seed)


def _seed(persistence: Persistence, config: SoftwareDeliveryConfig, owner_id: str):
    return seed_reference(persistence, config, owner_id=owner_id)


def _id(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="identifier", meaning=meaning)


def _category(entity_type: str, name: str, meaning: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, "string", value_kind="category", meaning=meaning)


_COLUMNS = (
    *case_export_columns(CASE_TYPE),
    _id(CHANGE, "flow_id", "Root change of the flow the change belongs to"),
    _category(CHANGE, "kind", "feature (planned change) or hotfix (written for an incident)"),
    _id(CHANGE, "incident_id", "Incident a hotfix change was written for; null for a feature"),
    _id(PIPELINE_RUN, "change_id", "Change whose build the CI run is"),
    _id(RELEASE, "change_id", "Merged change the release was built from"),
    _category(RELEASE, "kind", "feature or hotfix, the kind of its change"),
    _id(DEPLOYMENT, "release_id", "Release rolled out; null for a rollback deployment"),
    _category(DEPLOYMENT, "kind", "release (rolls a release out) or rollback (removes faulty releases)"),
    _id(DEPLOYMENT, "incident_id", "Incident the deployment remediates; null for a planned deployment"),
    _id(INCIDENT, "deployment_id", "Failed deployment that opened the incident"),
    _category(INCIDENT, "method", "Recovery method the responder chose: rollback or hotfix"),
)

definition = DomainDefinition(
    name=DOMAIN,
    description="Software delivery reference domain: change review, CI builds on shared "
                "runners, releases and production deployments under a deploy lock, failed "
                "deployments, incidents and their recovery by rollback or hotfix.",
    config_model=SoftwareDeliveryConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=reconcile_reference,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed", "auto_progress"}),
    workload=workload_support,
    export_attributes=_COLUMNS,
)
