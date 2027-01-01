"""The entities of the keyed readers/writers block (ADR-0025 §3, #1093).

- ``LockCaseChart`` is the block's case. Its ``locks`` attribute indexes the keys
  the block has seen, so a tick reads only those locks.
- ``LockChart`` is one guarded object per key. Its ``requests`` attribute indexes the
  key's active (waiting or granted) requests. ``acquisitions`` counts each holder's
  requests on the key, so a holder that asks again after a release gets a new
  request.
- ``RequestChart`` is one read or write request.

The ``*_COLUMNS`` tables declare the export columns (ADR-0025 §5) under the block's
namespaced entity type names.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.domain.config import AttributeColumn


@probabilistic_transitions({}, excluded_events={"track"})
class LockCaseChart(StateChart):
    """The block's case: the index of its locks."""

    allow_event_without_transition = False

    ready = State(initial=True)
    track = ready.to.itself(on="add_lock")

    def add_lock(self, lock: str, **_kwargs: object) -> None:
        self.model.attributes["locks"] = [*self.model.attributes["locks"], lock]


@probabilistic_transitions(
    {}, excluded_events={"enqueue", "share", "exclude", "unshare", "unexclude", "dequeue"}
)
class LockChart(StateChart):
    """One shared object: free, shared by readers, or held by one writer."""

    allow_event_without_transition = False

    free = State(initial=True)
    shared = State()
    exclusive = State()
    enqueue = (
        free.to.itself(on="add_request")
        | shared.to.itself(on="add_request")
        | exclusive.to.itself(on="add_request")
    )
    dequeue = (
        free.to.itself(on="drop_request")
        | shared.to.itself(on="drop_request")
        | exclusive.to.itself(on="drop_request")
    )
    share = free.to(shared, on="add_reader") | shared.to.itself(on="add_reader")
    exclude = free.to(exclusive, on="set_writer")
    unshare = shared.to(free, cond="last_reader", on="remove_reader") | shared.to.itself(
        unless="last_reader", on="remove_reader"
    )
    unexclude = exclusive.to(free, on="clear_writer")

    def add_request(self, request: str, holder: str, mode: str, at: str, **_kwargs: object):
        attributes = self.model.attributes
        acquisition = attributes["acquisitions"].get(holder, 0)
        attributes["requests"] = {
            **attributes["requests"],
            request: {
                "holder": holder,
                "mode": mode,
                "acquisition": acquisition,
                "sequence": attributes["sequence"],
                "requested_at": at,
            },
        }
        attributes["sequence"] += 1
        attributes["acquisitions"] = {**attributes["acquisitions"], holder: acquisition + 1}

    def drop_request(self, request: str, **_kwargs: object) -> None:
        self.model.attributes["requests"] = {
            key: value for key, value in self.model.attributes["requests"].items() if key != request
        }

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
        self.drop_request(request)

    def clear_writer(self, request: str, **_kwargs: object) -> None:
        self.model.attributes["writer"] = None
        self.drop_request(request)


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

    def record_release(self, at: str, **_kwargs: object) -> None:
        self.model.attributes["released_at"] = at


# (attribute, type, nullable, meaning, value kind) of each entity type's export columns.
CASE_COLUMNS = (
    ("canonical", "string", False, "the embedded canonical", "category"),
    ("policy", "string", False, "the lock's admission policy", "category"),
    ("locks", "json", False, "locks the block has seen", "document"),
)
LOCK_COLUMNS = (
    ("key", "json", False, "the guarded object's key", "document"),
    ("readers", "json", False, "requests holding the object for reading", "document"),
    ("writer", "string", True, "request holding the object for writing", "identifier"),
    ("requests", "json", False, "active requests on the object", "document"),
    ("sequence", "integer", False, "requests made on the object so far", "count"),
    ("acquisitions", "json", False, "requests made on the object, per holder", "document"),
)
REQUEST_COLUMNS = (
    ("key", "json", False, "the guarded object's key", "document"),
    ("lock_id", "string", False, "lock of the guarded object", "identifier"),
    ("holder", "string", False, "host's name of the requester", "identifier"),
    ("mode", "string", False, "read or write", "category"),
    ("acquisition", "integer", False, "the holder's request ordinal on the key", "ordinal"),
    ("sequence", "integer", False, "request order on the key", "ordinal"),
    ("requested_at", "timestamp", False, "when the request was made", "timestamp"),
    ("granted_at", "timestamp", True, "when the lock was granted", "timestamp"),
    ("released_at", "timestamp", True, "when the lock was released or withdrawn", "timestamp"),
)


def columns(entity_type: str, table) -> tuple[AttributeColumn, ...]:
    return tuple(
        AttributeColumn(
            entity_type, name, kind, nullable=nullable, meaning=meaning, value_kind=value_kind
        )
        for name, kind, nullable, meaning, value_kind in table
    )
