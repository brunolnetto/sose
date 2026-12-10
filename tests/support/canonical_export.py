"""Hand-built stores for the canonical export producer tests (#751, #752)."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.jobs.model import SimulationJobState

T0 = datetime(2026, 1, 5, tzinfo=UTC)
OWNER = "job-a"


def state(job_id: str = OWNER, **changes) -> SimulationJobState:
    base = SimulationJobState(
        job_id=job_id, domain_name="demo", config_json='{"seed":1}', config_revision=1,
        status="ready", initialized=True, logical_time=T0 + timedelta(hours=3), next_tick=3,
    )
    return replace(base, **changes)


def entity(entity_id: str, entity_type: str = "case", state: str = "open", **attributes) -> Entity:
    return Entity(id=entity_id, entity_type=entity_type, state=state, attributes=attributes,
                  created_at=T0, updated_at=T0 + timedelta(hours=1), version=1)


def transition(entity_id: str, source: str, target: str, *, tick: int | None = 0,
               owner: str | None = OWNER, entity_type: str = "case", minutes: int = 0,
               trigger: str | None = None) -> DomainEvent:
    return DomainEvent(
        event_id=f"{owner}:{entity_id}:{source}->{target}:{tick}:{minutes}",
        name="entity.state_transition", entity_type=entity_type, entity_id=entity_id,
        occurred_at=T0 + timedelta(minutes=minutes), tick=tick,
        payload={"trigger": trigger or f"to_{target}", "from_state": source, "to_state": target},
        owner_id=owner,
    )


class Store:
    """The read surface the producer uses: ``job_state``, ``events``, ``entity`` and
    the resource queue, occupancy and preemptive families (empty unless given)."""

    def __init__(self, *, states=(), events=(), entities=(), definitions=(), demands=(),
                 reservations=(), intents=(), occupancies=(), **attributes) -> None:
        self.states = {s.job_id: s for s in states}
        self._events = tuple(events)
        self._entities = {(e.entity_type, e.id): e for e in entities}
        self._resources = (tuple(definitions), tuple(demands), tuple(reservations),
                           tuple(intents), tuple(occupancies))
        for name, value in attributes.items():
            setattr(self, name, value)

    def job_state(self, job_id):
        return self.states.get(job_id)

    def events(self):
        return self._events

    def entity(self, entity_type, entity_id):
        return self._entities.get((entity_type, entity_id))

    def resource_definitions(self):
        return self._resources[0]

    def resource_demands(self):
        return self._resources[1]

    def resource_reservations(self):
        return self._resources[2]

    def resource_release_intents(self):
        return self._resources[3]

    def resource_occupancies(self):
        return self._resources[4]

    # The preemptive queue and its history (#909): empty unless given as attributes.
    def preemptive_resource_definitions(self):
        return getattr(self, "preemptive_definitions", ())

    def preemptive_resource_reservations(self):
        return getattr(self, "preemptive_reservations", ())

    def preemptive_occupancies(self):
        return getattr(self, "preemptive_history", ())
