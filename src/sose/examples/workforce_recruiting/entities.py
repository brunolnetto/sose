"""Typed entities of the workforce and recruiting domain (#734).

A hire is not an entity: it is the ``accept`` transition of an offer, the ``hire``
transition of the application, the ``fill`` transition of the requisition and the
creation of the employee, all in one reconciliation step.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.domain.entity import Entity

REQUISITION = "workforce_job_requisition"
APPLICATION = "workforce_application"
OFFER = "workforce_offer"
EMPLOYEE = "workforce_employee"
ABSENCE = "workforce_absence"
SEPARATION = "workforce_separation"


@dataclass(slots=True)
class JobRequisition(Entity):
    entity_type: str = REQUISITION


@dataclass(slots=True)
class Application(Entity):
    entity_type: str = APPLICATION


@dataclass(slots=True)
class Offer(Entity):
    entity_type: str = OFFER


@dataclass(slots=True)
class Employee(Entity):
    entity_type: str = EMPLOYEE


@dataclass(slots=True)
class Absence(Entity):
    entity_type: str = ABSENCE


@dataclass(slots=True)
class Separation(Entity):
    entity_type: str = SEPARATION
