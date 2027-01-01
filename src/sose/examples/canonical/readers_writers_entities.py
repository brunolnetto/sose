"""The entities of the keyed readers/writers block (ADR-0025 §3, #1093).

``LockChart`` is one guarded object per key and ``RequestChart`` one read or write
request; ``lock_columns`` and ``request_columns`` declare their export columns
(ADR-0025 §5) under the block's namespaced entity type names.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.domain.config import AttributeColumn


@probabilistic_transitions({}, excluded_events={"share", "exclude", "unshare", "unexclude"})
class LockChart(StateChart):
    """One shared object: free, shared by readers, or held by one writer."""

    allow_event_without_transition = False

    free = State(initial=True)
    shared = State()
    exclusive = State()
    share = free.to(shared, on="add_reader") | shared.to.itself(on="add_reader")
    exclude = free.to(exclusive, on="set_writer")
    unshare = shared.to(free, cond="last_reader", on="remove_reader") | shared.to.itself(
        unless="last_reader", on="remove_reader"
    )
    unexclude = exclusive.to(free, on="clear_writer")

    def add_reader(self, request: str, **_kwargs: object) -> None:
        self.model.attributes["readers"] = [*self.model.attributes["readers"], request]

    def set_writer(self, request: str, **_kwargs: object) -> None:
        self.model.attributes["writer"] = request

    def last_reader(self, request: str, **_kwargs: object) -> bool:
        return self.model.attributes["readers"] == [request]

    def remove_reader(self, request: str, **_kwargs: object) -> None:
        self.model.attributes["readers"] = [
            reader for reader in self.model.attributes["readers"] if reader != request
        ]

    def clear_writer(self, **_kwargs: object) -> None:
        self.model.attributes["writer"] = None


@probabilistic_transitions({}, excluded_events={"grant", "release", "withdraw"})
class RequestChart(StateChart):
    """One read or write request on one key."""

    allow_event_without_transition = False

    waiting = State(initial=True)
    granted = State()
    released = State(final=True)
    grant = waiting.to(granted, on="record_grant")
    release = granted.to(released, on="record_release")
    withdraw = waiting.to(released, on="record_release")

    def record_grant(self, at: str, **_kwargs: object) -> None:
        self.model.attributes["granted_at"] = at
        hold = self.model.attributes["hold_seconds"]
        if hold is not None:
            due = datetime.fromisoformat(at) + timedelta(seconds=hold)
            self.model.attributes["due_at"] = due.isoformat()

    def record_release(self, at: str, **_kwargs: object) -> None:
        self.model.attributes["released_at"] = at


# (attribute, type, nullable, meaning, value kind) of each entity type's export columns.
LOCK_COLUMNS = (
    ("key", "json", False, "the guarded object's key", "document"),
    ("readers", "json", False, "requests holding the object for reading", "document"),
    ("writer", "string", True, "request holding the object for writing", "identifier"),
)
REQUEST_COLUMNS = (
    ("key", "json", False, "the guarded object's key", "document"),
    ("lock_id", "string", False, "lock of the guarded object", "identifier"),
    ("holder", "string", False, "host's name of the requester", "identifier"),
    ("mode", "string", False, "read or write", "category"),
    ("sequence", "integer", False, "request order within the block", "ordinal"),
    (
        "hold_seconds",
        "number",
        True,
        "how long a grant is held; null: until the host releases it",
        "quantity",
    ),
    ("requested_at", "timestamp", False, "when the request was made", "timestamp"),
    ("granted_at", "timestamp", True, "when the lock was granted", "timestamp"),
    ("due_at", "timestamp", True, "when the hold ends", "timestamp"),
    ("released_at", "timestamp", True, "when the lock was released", "timestamp"),
)


def columns(entity_type: str, columns) -> tuple[AttributeColumn, ...]:
    return tuple(
        AttributeColumn(
            entity_type, name, kind, nullable=nullable, meaning=meaning, value_kind=value_kind
        )
        for name, kind, nullable, meaning, value_kind in columns
    )
