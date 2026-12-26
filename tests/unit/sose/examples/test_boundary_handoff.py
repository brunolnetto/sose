"""Incremental boundary egress (#1042): ``sose.examples.boundary_handoff``.

A publisher reads only the events appended since its last publication, through
the ``event_log_reads`` capability or, without it, a slice of ``events()``; the
messages are those a full rescan finds, in the same order.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.examples import boundary_handoff
from sose.examples.boundary_handoff import TransitionSource, pending_transitions
from sose.examples.storefront.foundation import ORDER
from sose.examples.storefront.release_handoff import (
    pending_releases,
    publish_releases,
    release_message_id,
)
from sose.persistence.base import EventLogReads
from sose.persistence.memory import MemoryPersistence
from sose.persistence.registry import builtin_persistence_registry
from tests.support.core_only_persistence import CoreOnlyPersistence

T0 = datetime(2026, 1, 5, tzinfo=UTC)
OWNER = "storefront"


def _order(store, index: int) -> str:
    order_id = f"order-{index}"
    with store.transaction() as uow:
        uow.save_entity(Entity(id=order_id, entity_type=ORDER, state="released",
                               attributes={"lines": [["tee", 2, 1000]]}))
    return order_id


def _event(store, order_id: str, *, minutes: int, trigger: str = "release", owner: str = OWNER) -> DomainEvent:
    event = DomainEvent(event_id=f"{order_id}:{trigger}", name="entity.state_transition", entity_type=ORDER,
                        entity_id=order_id, occurred_at=T0 + timedelta(minutes=minutes),
                        payload={"trigger": trigger}, correlation_id=f"c-{order_id}", owner_id=owner)
    with store.transaction() as uow:
        uow.append_event(event)
    return event


def _release(store, index: int, *, minutes: int | None = None) -> str:
    order_id = _order(store, index)
    _event(store, order_id, minutes=index if minutes is None else minutes)
    return order_id


def _ids(messages) -> list[str]:
    return [message.source_identity for message in messages]


class _Counting:
    """A memory store that counts the events its reads return."""

    def __init__(self) -> None:
        self.inner = MemoryPersistence()
        self.read = 0

    def __getattr__(self, name: str):
        return getattr(self.inner, name)

    def events(self):
        result = self.inner.events()
        self.read += len(result)
        return result

    def events_from(self, start: int):
        result = self.inner.events_from(start)
        self.read += len(result)
        return result


@pytest.mark.parametrize("name", ["memory", "sqlite", "sqlite_incremental", "jsonl", "duckdb"])
def test_events_from_is_the_event_log_from_a_position(name, tmp_path) -> None:
    store = builtin_persistence_registry().create(name, base_dir=tmp_path)
    try:
        assert isinstance(store, EventLogReads)
        for index in range(3):
            _release(store, index)
        log = store.events()
        assert [store.events_from(start) for start in range(5)] == [log[start:] for start in range(5)]
        for bad in (-1, True, 1.0):
            with pytest.raises(ValueError, match="non-negative integer"):
                store.events_from(bad)
    finally:
        getattr(store, "close", lambda: None)()


def test_each_publication_reads_only_the_events_appended_since_the_last() -> None:
    store = _Counting()
    first = [_release(store, index) for index in range(5)]
    assert _ids(publish_releases(store, owner_id=OWNER, until=T0 + timedelta(hours=1))) == first
    assert store.read == 5
    store.read = 0
    second = [_release(store, index) for index in range(5, 8)]
    assert _ids(publish_releases(store, owner_id=OWNER, until=T0 + timedelta(hours=1))) == second
    assert store.read == 1 + 3  # the event last read, which anchors the position, and the new ones
    store.read = 0
    assert publish_releases(store, owner_id=OWNER, until=T0 + timedelta(hours=1)) == ()
    assert store.read == 1


def test_a_transition_after_until_waits_for_a_later_publication() -> None:
    store = MemoryPersistence()
    early, late = _release(store, 0, minutes=5), _release(store, 1, minutes=50)
    also_early = _release(store, 2, minutes=10)
    assert _ids(publish_releases(store, owner_id=OWNER, until=T0 + timedelta(minutes=30))) == [early, also_early]
    assert _ids(publish_releases(store, owner_id=OWNER, until=T0 + timedelta(minutes=30))) == []
    assert _ids(publish_releases(store, owner_id=OWNER, until=T0 + timedelta(hours=1))) == [late]


def test_other_transitions_owners_and_destinations_are_read_apart() -> None:
    store = MemoryPersistence()
    released = _release(store, 0)
    _event(store, _order(store, 1), minutes=1, trigger="cancel")
    _event(store, _order(store, 2), minutes=2, owner="another-job")
    until = T0 + timedelta(hours=1)
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == [released]
    # A second handoff of the same transitions keeps its own position.
    other = TransitionSource(entity_type=ORDER, trigger="release", owner_id=OWNER, reader="audit")
    seen = pending_transitions(store, other, until=until, message_id=lambda entity_id: f"audit:{entity_id}",
                               build=lambda uow, event: event)
    assert [event.entity_id for event in seen] == [released]


def test_pending_releases_never_moves_the_position() -> None:
    store = MemoryPersistence()
    released = _release(store, 0)
    until = T0 + timedelta(hours=1)
    assert _ids(pending_releases(store, owner_id=OWNER, until=until)) == [released]
    assert _ids(pending_releases(store, owner_id=OWNER, until=until)) == [released]
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == [released]
    assert pending_releases(store, owner_id=OWNER, until=until) == ()


def test_a_failed_publication_is_read_again_by_the_retry(monkeypatch) -> None:
    store = MemoryPersistence()
    released = _release(store, 0)
    until = T0 + timedelta(hours=1)

    def crash(self, message, **_kwargs):
        raise RuntimeError("crash before the publication commits")

    original = boundary_handoff.BoundaryService.publish
    monkeypatch.setattr(boundary_handoff.BoundaryService, "publish", crash)
    with pytest.raises(RuntimeError, match="crash"):
        publish_releases(store, owner_id=OWNER, until=until)
    monkeypatch.setattr(boundary_handoff.BoundaryService, "publish", original)
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == [released]


def test_a_store_rebuilt_in_place_is_read_from_the_start() -> None:
    store = MemoryPersistence()
    until = T0 + timedelta(hours=1)
    publish_releases(store, owner_id=OWNER, until=until)  # an empty log: nothing to anchor
    _release(store, 0)
    publish_releases(store, owner_id=OWNER, until=until)
    # Replace the committed state: the event at the remembered position is another one.
    fresh = MemoryPersistence()
    replaced = [_release(fresh, index) for index in (7, 8)]
    store._state = fresh._state
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == replaced


def test_without_the_capability_the_messages_are_the_same() -> None:
    capable, core_only = MemoryPersistence(), CoreOnlyPersistence()
    assert not isinstance(core_only, EventLogReads)
    until = T0 + timedelta(hours=1)
    published = {}
    for name, store in (("capable", capable), ("core_only", core_only)):
        batches = []
        for batch in ((0, 1, 2), (3,), (), (4, 5)):
            for index in batch:
                _release(store, index)
            batches.append(publish_releases(store, owner_id=OWNER, until=until))
        published[name] = batches
    assert published["capable"] == published["core_only"]
    assert [len(batch) for batch in published["capable"]] == [3, 1, 0, 2]


def test_a_persistence_without_weak_references_rescans_every_time() -> None:
    class Slotted:
        __slots__ = ("inner",)

        def __init__(self) -> None:
            self.inner = MemoryPersistence()

        def __getattr__(self, name: str):
            return getattr(self.inner, name)

    store = Slotted()
    until = T0 + timedelta(hours=1)
    first = _release(store, 0)
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == [first]
    second = _release(store, 1)
    assert _ids(publish_releases(store, owner_id=OWNER, until=until)) == [second]
    with store.transaction() as uow:
        assert uow.get_boundary_message(release_message_id(first)) is not None
