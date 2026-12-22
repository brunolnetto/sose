"""The read-only model of a conforming profile file (#922).

Every value here is what the file *says*. ``ComponentRef.owner_id``, ``domain`` and
``process_version`` are claims that #923 compares with the SOSE ``ProcessComponent``;
nothing in this model is a source of ownership, admission or maturity.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Profile:
    extension_version: str
    organization_id: str
    model_version: int


@dataclass(frozen=True, slots=True)
class ComponentRef:
    component_id: str
    domain: str | None
    owner_id: str | None
    process_version: int | None
    statechart_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Participant:
    element_id: str
    name: str | None
    process_ref: str | None
    component: ComponentRef | None
    external: bool


@dataclass(frozen=True, slots=True)
class Process:
    element_id: str
    name: str | None


@dataclass(frozen=True, slots=True)
class Binding:
    contract_name: str
    contract_version: int
    evidence: str


@dataclass(frozen=True, slots=True)
class MessageFlow:
    element_id: str
    name: str | None
    source_ref: str
    target_ref: str
    binding: Binding | None


@dataclass(frozen=True, slots=True)
class ContractRef:
    contract_name: str
    contract_version: int


@dataclass(frozen=True, slots=True)
class MessageEvent:
    element_id: str
    event_type: str
    process_ref: str
    contract: ContractRef | None


@dataclass(frozen=True, slots=True)
class Timer:
    element_id: str
    event_id: str
    process_ref: str
    clock: str
    job_id: str | None


@dataclass(frozen=True, slots=True)
class EntityRef:
    element_id: str
    process_ref: str
    entity_type: str


@dataclass(frozen=True, slots=True)
class Collaboration:
    """One organization's collaboration; every tuple is ordered by element id."""

    definitions_id: str
    target_namespace: str
    collaboration_id: str
    profile: Profile
    participants: tuple[Participant, ...]
    processes: tuple[Process, ...]
    message_flows: tuple[MessageFlow, ...]
    message_events: tuple[MessageEvent, ...]
    timers: tuple[Timer, ...]
    entities: tuple[EntityRef, ...]
