from __future__ import annotations

from types import SimpleNamespace

from sose.core.runtime import StoreDefinition
from sose.core.stores import DurableStoreManager
from sose.examples.canonical import common as canonical_common
from sose.examples.canonical import (
    dining_philosophers,
    job_shop,
    producer_consumer,
    readers_writers,
    sleeping_barber,
)
from sose.persistence.memory import MemoryPersistence


def _reservation(request_id: str, *, resource_name: str = "r", sequence: int = 0):
    return SimpleNamespace(
        request_id=request_id,
        resource_name=resource_name,
        sequence=sequence,
        reservation_id=f"res-{request_id}",
    )


class _Resources:
    def __init__(self, reservations: dict[str, object] | None = None):
        self.reservations = dict(reservations or {})
        self.requests = set(self.reservations)
        self.released: list[str] = []
        self.ensured: list[str] = []

    def reservation_for(self, request_id: str):
        return self.reservations.get(request_id)

    def has_request(self, request_id: str) -> bool:
        return request_id in self.requests

    def ensure_requested(
        self, backend, *, resource_name: str, request_id: str, requested_at, priority=None
    ):
        self.requests.add(request_id)
        self.ensured.append(request_id)
        if request_id not in self.reservations:
            self.reservations[request_id] = _reservation(
                request_id,
                resource_name=resource_name,
                sequence=len(self.reservations),
            )

    def release(self, backend, reservation_id: str):
        self.released.append(reservation_id)
        for key, value in list(self.reservations.items()):
            if value.reservation_id == reservation_id:
                self.reservations.pop(key, None)


def _engine(resources=None):
    return SimpleNamespace(
        resources=resources or _Resources(),
        context=SimpleNamespace(clock=SimpleNamespace(tick=1, now=object())),
    )


class _Block:
    """Records the transitions a driver step asks for."""

    def __init__(self, block):
        self.namespace = block.namespace
        self.events: list[str] = []

    def transition(self, engine, current, event):
        self.events.append(event)


def _forks(resources, participants=2):
    block = dining_philosophers.dining_philosophers_block(None)
    return dining_philosophers.ForksPort(
        block,
        SimpleNamespace(resource_demands=lambda: (), resource_reservations=lambda: ()),
        _engine(resources),
        object(),
        dining_philosophers.DiningPhilosophersBlockConfig(participants=participants),
    )


def test_dining_philosophers_seed_skips_a_persistence_with_resources():
    persistence = MemoryPersistence()
    with persistence.transaction() as uow:
        from sose.core.runtime import ResourceDefinition

        uow.save_resource_definition(ResourceDefinition("other", 1))
    dining_philosophers.seed(
        persistence,
        dining_philosophers.DiningPhilosophersConfig(participants=3),
        owner_id="canonical-coverage-organization",
    )
    assert [entry.name for entry in persistence.resource_definitions()] == ["other"]


def test_dining_philosophers_helper_edges():
    assert dining_philosophers._active_candidate(_forks(_Resources()), 2) == "active:noop"

    both = _Resources(
        {
            "p0-fork-0": _reservation("p0-fork-0", resource_name="fork-0"),
            "p0-fork-1": _reservation("p0-fork-1", resource_name="fork-1"),
        }
    )
    dining_philosophers._step_philosopher(_forks(both), 0)
    assert both.released == ["res-p0-fork-0", "res-p0-fork-1"]

    second_only = _Resources({"p0-fork-1": _reservation("p0-fork-1", resource_name="fork-1")})
    dining_philosophers._step_philosopher(_forks(second_only), 0)
    assert second_only.released == ["res-p0-fork-1"]

    single = _Resources({"p0-fork-0": _reservation("p0-fork-0", resource_name="fork-0")})
    dining_philosophers._step_philosopher(_forks(single, participants=1), 0)
    assert single.released == ["res-p0-fork-0"]

    assert (
        dining_philosophers._candidate_for_state(
            _forks(_Resources()), current=SimpleNamespace(state="done"), participants=2
        )
        == "noop"
    )

    block = _Block(dining_philosophers.dining_philosophers_block(None))
    dining_philosophers._reconcile_ready_action(
        block,
        _forks(_Resources()),
        _engine(),
        current=SimpleNamespace(state="active"),
        participants=2,
    )
    dining_philosophers._reconcile_active_action(
        block,
        _forks(_Resources()),
        _engine(),
        current=SimpleNamespace(state="ready"),
        action="active:noop",
    )
    assert block.events == []
    dining_philosophers._reconcile_active_action(
        block,
        _forks(_Resources()),
        _engine(),
        current=SimpleNamespace(state="active"),
        action="active:noop",
    )
    assert block.events == ["finish"]


def _machines(persistence, resources=None, participants=2, machines=2):
    block = job_shop.job_shop_block(None)
    return job_shop.MachinesPort(
        block,
        persistence,
        _engine(resources),
        object(),
        job_shop.JobShopBlockConfig(participants=participants, machines=machines),
    )


def test_job_shop_helper_edges(monkeypatch):
    empty = SimpleNamespace(store_items=lambda: ())
    assert job_shop._candidate_state(current_state="done", port=_machines(empty)) == "noop"

    markers: list[str] = []
    monkeypatch.setattr(
        job_shop,
        "DurableStoreManager",
        lambda _persistence: SimpleNamespace(
            ensure_put=lambda backend, **kwargs: markers.append(kwargs["item_id"])
        ),
    )
    port = _machines(empty)
    port.complete("job-1-op-0")
    assert markers == ["job-1-op-0-done"]
    assert port.engine.resources.released == []

    resources = _Resources()
    resources.requests.add("job-1-op-1")
    port = _machines(empty, resources)
    port.admit_next(0, (0, 1), {"job-0-op-1-done"})
    port.admit_next(1, (1, 0), {"job-1-op-0-done"})
    assert resources.ensured == []

    block = _Block(job_shop.job_shop_block(None))
    job_shop._reconcile_active(
        block,
        port,
        port.engine,
        port.config,
        current=SimpleNamespace(state="active"),
        action="active:noop",
    )
    assert block.events == [] and resources.ensured == []


def test_canonical_block_config_names_no_block_by_default():
    import pytest

    from sose.examples.canonical.blocks import CanonicalBlockConfig

    with pytest.raises(NotImplementedError, match="names no block factory"):
        CanonicalBlockConfig().block("x")


def test_readers_writers_edge_paths(monkeypatch):
    assert (
        readers_writers._active_candidate(SimpleNamespace(resource_reservations=lambda: ()))
        == "active:noop"
    )

    assert not readers_writers._reconcile_ready_action(
        SimpleNamespace(context=SimpleNamespace(clock=SimpleNamespace(now=object()))),
        object(),
        readers_writers.ReadersWritersConfig(participants=3, readers=2),
        current=SimpleNamespace(state="active"),
        resources=_Resources(),
    )

    assert not readers_writers._reconcile_active_action(
        SimpleNamespace(resource_demands=lambda: (), resource_reservations=lambda: ()),
        object(),
        object(),
        current=SimpleNamespace(state="ready"),
        action="active:writer-0",
        resources=_Resources(),
    )

    assert readers_writers._reconcile_active_action(
        SimpleNamespace(resource_demands=lambda: (), resource_reservations=lambda: ()),
        object(),
        object(),
        current=SimpleNamespace(state="active"),
        action="active:writer-0",
        resources=_Resources(),
    )

    transitioned: list[str] = []
    monkeypatch.setattr(
        readers_writers,
        "transition",
        lambda engine, current, event: transitioned.append(event),
    )
    monkeypatch.setattr(
        readers_writers,
        "resolve_tick_action",
        lambda *args, **kwargs: "ready",
    )
    current = SimpleNamespace(state="active", id="C1")
    readers_writers.reconcile(
        SimpleNamespace(
            entity=lambda *args, **kwargs: current,
            resource_reservations=lambda: (),
            resource_demands=lambda: (),
        ),
        SimpleNamespace(
            resources=_Resources(),
            context=SimpleNamespace(clock=SimpleNamespace(tick=1, now=object())),
        ),
        object(),
        readers_writers.ReadersWritersConfig(participants=3, readers=2),
        SimpleNamespace(id="C1"),
    )
    assert transitioned == []


def test_sleeping_barber_edge_paths():
    persistence = MemoryPersistence()
    with persistence.transaction() as uow:
        from sose.core.runtime import ResourceDefinition

        uow.save_resource_definition(ResourceDefinition("other", 1))
    config = sleeping_barber.SleepingBarberConfig(participants=2, waiting_chairs=0)
    sleeping_barber.seed(persistence, config, owner_id="canonical-coverage-organization")
    assert [entry.name for entry in persistence.resource_definitions()] == ["other"]

    block = sleeping_barber.sleeping_barber_block(None)
    port = sleeping_barber.BarberPort(
        block,
        SimpleNamespace(resource_demands=lambda: (), resource_reservations=lambda: ()),
        _engine(),
        object(),
        sleeping_barber.SleepingBarberBlockConfig(),
    )
    recorder = _Block(block)
    assert not sleeping_barber._reconcile_ready_action(
        recorder, port, port.engine, config, current=SimpleNamespace(state="active")
    )
    sleeping_barber._reconcile_active_action(
        recorder, port, port.engine, current=SimpleNamespace(state="ready"), action="active:noop"
    )
    assert recorder.events == []
    sleeping_barber._reconcile_active_action(
        recorder, port, port.engine, current=SimpleNamespace(state="active"), action="active:noop"
    )
    sleeping_barber._reconcile_active_action(
        recorder,
        port,
        port.engine,
        current=SimpleNamespace(state="active"),
        action="active:customer-1",
    )
    assert recorder.events == ["finish", "finish"]


def test_canonical_common_and_other_helpers_cover_noop_edges(monkeypatch):
    persistence = MemoryPersistence()
    DurableStoreManager(persistence).define(StoreDefinition(canonical_common.ACTION_STORE))
    seeded = canonical_common.seed_case(
        persistence,
        name="producer_consumer",
        owner_id="canonical-coverage-organization",
        attributes={},
    )
    assert seeded.entity_type == "canonical_case"

    preseeded = MemoryPersistence()
    DurableStoreManager(preseeded).define(StoreDefinition("other"))
    producer_consumer.seed(
        preseeded,
        producer_consumer.ProducerConsumerConfig(participants=2, capacity=2),
        owner_id="canonical-coverage-organization",
    )
    assert "buffer" not in {entry.name for entry in preseeded.store_definitions()}
    block = producer_consumer.producer_consumer_block(None)
    port = producer_consumer.BufferPort(
        block,
        preseeded,
        _engine(),
        object(),
        producer_consumer.ProducerConsumerBlockConfig(participants=2),
    )
    monkeypatch.setattr(DurableStoreManager, "ensure_selection", lambda *_args, **_kwargs: None)
    recorder = _Block(block)
    producer_consumer._reconcile_active(
        recorder, port, port.engine, port.config, current=SimpleNamespace(state="active")
    )
    assert recorder.events == []

    existing_resources = MemoryPersistence()
    with existing_resources.transaction() as uow:
        from sose.core.runtime import ResourceDefinition

        uow.save_resource_definition(ResourceDefinition("reader_slots", 2))
        uow.save_resource_definition(ResourceDefinition("writer_gate", 1))
    readers_writers.seed(
        existing_resources,
        readers_writers.ReadersWritersConfig(participants=3, readers=2),
        owner_id="canonical-coverage-organization",
    )
    assert readers_writers._reconcile_active_action(
        SimpleNamespace(resource_demands=lambda: (), resource_reservations=lambda: ()),
        object(),
        object(),
        current=SimpleNamespace(state="active"),
        action="active:noop",
        resources=_Resources(),
    )
