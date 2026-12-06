"""Persistent entities of the Software delivery domain (#735)."""

from __future__ import annotations

from dataclasses import dataclass

from sose.domain.entity import Entity


@dataclass(slots=True)
class DeliveryChange(Entity):
    entity_type: str = "delivery_change"


@dataclass(slots=True)
class DeliveryPipelineRun(Entity):
    entity_type: str = "delivery_pipeline_run"


@dataclass(slots=True)
class DeliveryRelease(Entity):
    entity_type: str = "delivery_release"


@dataclass(slots=True)
class DeliveryDeployment(Entity):
    entity_type: str = "delivery_deployment"


@dataclass(slots=True)
class DeliveryIncident(Entity):
    entity_type: str = "delivery_incident"
