"""A keyed readers/writers lock as a canonical block (ADR-0025 §3, "Keyed mechanisms").

``readers_writers_block(prefix, policy)`` guards one shared object per **key**, so a
host can lock, for example, one stock position per ``(warehouse, sku)``. Its state
is namespaced entities:

- one ``rw_lock`` per key: ``free``, ``shared`` or ``exclusive``, with its holders
  and the index of its active requests;
- one ``rw_request`` per request: ``waiting`` → ``granted`` → ``released``, with
  ``requested_at``, ``granted_at`` and ``released_at``;
- the block's case, which indexes the locks.

The port is ``read(key, holder)``, ``write(key, holder)``, ``granted(request)`` and
``release(request)``, plus ``active(key, holder, mode)`` to find a holder's active
request. A request stays active until the host releases it. A hold ends only by
an explicit ``release``: the block keeps no timers and makes no draws, and a host
that wants a random hold draws it from its own stream. Asking again while a
request is active returns that request. Asking after a release makes a new
request, because each lock counts each holder's acquisitions.

The block grants in its ``reconcile``, once per tick, at the position the host
documents, and grants what the policy admits:

- ``reader_preference``: every waiting read while no writer holds; a write only when
  no reader holds or waits, so a steady stream of readers starves writers;
- ``writer_preference``: a write as soon as no one holds; reads only while no
  writer holds or waits, so a waiting writer holds new readers back;
- ``fifo``: in request order, a run of reads together, a write alone.

Each step is atomic, or ordered so that ``reconcile`` completes what a crash cut
short, so a restart, or a recovered tick, equals a continuous run:

- a request is indexed on its lock and created in one transaction;
- a grant moves the lock first and the request second;
- a release moves the request first and the lock second.

A tick reads the indexed locks and their active requests only. This block supersedes
the standalone ``readers_writers`` canonical for embedding; that module stays
unchanged, because a keyed lock cannot reproduce its bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sose.api import EntityType
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace
from .readers_writers_entities import (
    CASE_COLUMNS,
    LOCK_COLUMNS,
    REQUEST_COLUMNS,
    LockChart,
    RequestChart,
    columns,
    indexed,
)

KIND = "readers_writers"
MODES = ("read", "write")
Policy = Literal["reader_preference", "writer_preference", "fifo"]
LockKey = str | tuple[str | int, ...]


class ReadersWritersBlockConfig(CanonicalBlockConfig):
    policy: Policy = "fifo"

    def block(self, prefix: str | None) -> CanonicalBlock:
        return readers_writers_block(prefix, self.policy)


def _parts(key: LockKey) -> tuple[str | int, ...]:
    return key if isinstance(key, tuple) else (key,)


@dataclass(frozen=True, slots=True)
class LockPort:
    """Request, poll and release reads and writes on keyed shared objects."""

    block: CanonicalBlock
    persistence: object
    engine: object
    backend: object
    config: ReadersWritersBlockConfig
    policy: Policy = "fifo"

    @property
    def lock_type(self) -> str:
        return self.block.namespace.name("rw_lock")

    @property
    def request_type(self) -> str:
        return self.block.namespace.name("rw_request")

    def read(self, key: LockKey, holder: str) -> str:
        return self._request("read", key, holder)

    def write(self, key: LockKey, holder: str) -> str:
        return self._request("write", key, holder)

    def granted(self, request: str) -> bool:
        return self._entity(self.request_type, request).state == "granted"

    def active(self, key: LockKey, holder: str, mode: str) -> str | None:
        """The holder's waiting or granted ``mode`` request on ``key``, or None."""
        lock = self.persistence.entity(self.lock_type, self._lock_id(_parts(key)))
        return None if lock is None else _active_entry(lock, holder, mode)

    def facts(self, request: str) -> dict[str, object]:
        """The request's state and recorded facts."""
        entity = self._entity(self.request_type, request)
        return {**entity.attributes, "state": entity.state}

    def release(self, request: str | None) -> None:
        """Release a grant now, or withdraw a request still waiting.

        Retry-safe: releasing a released request, or ``None``, does nothing beyond
        completing a release a crash cut short. A host releases with
        ``port.release(port.active(key, holder, mode))``, so a retried step finds no
        active request and does nothing.
        """
        if request is None:
            return
        entity = self._entity(self.request_type, request)
        if entity.state != "released":
            at = self.engine.context.clock.now.isoformat()
            self._send(entity, "release" if entity.state == "granted" else "withdraw", at=at)
        self._unlock(entity)

    def _entity(self, entity_type: str, entity_id: str):
        entity = self.persistence.entity(entity_type, entity_id)
        if entity is None:
            raise KeyError(f"unknown {entity_type} {entity_id!r}")
        return entity

    def _root(self) -> tuple[str, str]:
        return self.block.namespace.key(KIND)

    def _lock_id(self, parts) -> str:
        return deterministic_id("entity", self.lock_type, *self._root(), "lock", *parts)

    def _request_id(self, parts, holder: str, mode: str, acquisition: int) -> str:
        key = (*self._root(), "request", *parts, holder, mode, acquisition)
        return deterministic_id("entity", self.request_type, *key)

    def _request(self, mode: str, key: LockKey, holder: str) -> str:
        """Return the holder's active request, or index and create a new one atomically."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
        parts = _parts(key)
        with self.persistence.transaction(owner_id=self.engine.owner_id) as uow:
            lock = self._lock_in(uow, parts)
            request_id = _active_entry(lock, holder, mode)
            if request_id is not None:
                return request_id
            acquisition = lock.attributes["acquisitions"].get(holder, 0)
            request_id = self._request_id(parts, holder, mode, acquisition)
            now = self.engine.context.clock.now
            lock.attributes = indexed(lock.attributes, request_id, holder, mode, now.isoformat())
            lock.updated_at = now
            entry = lock.attributes["requests"][request_id]
            request = self.engine.context.entities.create(
                key=(*self._root(), "request", *parts, holder, mode, acquisition),
                entity_type=self.request_type,
                state="waiting",
                attributes={
                    "key": list(parts),
                    "lock_id": lock.id,
                    "holder": holder,
                    "mode": mode,
                    "acquisition": acquisition,
                    "sequence": entry["sequence"],
                    "requested_at": entry["requested_at"],
                    "granted_at": None,
                    "released_at": None,
                },
            )
            uow.save_entity(lock)
            uow.save_entity(request)
        return request_id

    def _lock_in(self, uow, parts):
        """The key's lock in ``uow``, created and indexed on the case when new."""
        lock_id = self._lock_id(parts)
        lock = uow.get_entity(self.lock_type, lock_id)
        if lock is not None:
            return lock
        lock = self.engine.context.entities.create(
            key=(*self._root(), "lock", *parts),
            entity_type=self.lock_type,
            state="free",
            attributes={
                "key": list(parts),
                "readers": [],
                "writer": None,
                "requests": {},
                "sequence": 0,
                "acquisitions": {},
            },
        )
        case = uow.get_entity(self.block.case_type, self.block.case_id)
        case.attributes = {**case.attributes, "locks": [*case.attributes["locks"], lock_id]}
        case.updated_at = self.engine.context.clock.now
        uow.save_entity(case)
        return lock

    def _send(self, entity, event: str, **payload: object) -> None:
        request = payload.get("request", "")
        command = self.engine.context.commands.create(
            event,
            target=entity,
            correlation_id=entity.id,
            payload=payload,
            key=(self.block.namespace.root, entity.id, event, request),
        )
        self.engine.dispatch(command)

    def _lock(self, request) -> None:
        lock = self._entity(self.lock_type, request.attributes["lock_id"])
        event = "share" if request.attributes["mode"] == "read" else "exclude"
        self._send(lock, event, request=request.id)

    def _unlock(self, request) -> None:
        lock = self._entity(self.lock_type, request.attributes["lock_id"])
        if request.id in lock.attributes["readers"]:
            self._send(lock, "unshare", request=request.id)
        elif lock.attributes["writer"] == request.id:
            self._send(lock, "unexclude", request=request.id)
        elif request.id in lock.attributes["requests"]:
            self._send(lock, "dequeue", request=request.id)

    def reconcile(self) -> None:
        """Complete half-applied steps, then grant what the policy admits, lock by lock."""
        now = self.engine.context.clock.now.isoformat()
        for lock_id in self._entity(self.block.case_type, self.block.case_id).attributes["locks"]:
            lock = self._entity(self.lock_type, lock_id)
            if not lock.attributes["requests"]:
                continue
            waiting = self._settle(lock, now)
            lock = self._entity(self.lock_type, lock_id)
            for request in admitted(self.policy, lock, waiting):
                self._lock(request)
                self._send(request, "grant", at=now)

    def _settle(self, lock, now: str) -> list:
        """Repair the lock's active requests; return those still waiting, in order."""
        waiting = []
        entries = sorted(lock.attributes["requests"].items(), key=lambda item: item[1]["sequence"])
        for request_id, _entry in entries:
            request = self._entity(self.request_type, request_id)
            holds = (
                request_id in lock.attributes["readers"] or lock.attributes["writer"] == request_id
            )
            if request.state == "released":  # a release cut between request and lock
                self._unlock(request)
            elif request.state == "waiting" and holds:  # a grant cut between lock and request
                self._send(request, "grant", at=now)
            elif request.state == "waiting":
                waiting.append(request)
        return waiting


def _active_entry(lock, holder: str, mode: str) -> str | None:
    return next(
        (
            request_id
            for request_id, entry in lock.attributes["requests"].items()
            if entry["holder"] == holder and entry["mode"] == mode
        ),
        None,
    )


def _reader_preference(readers, reads, writes, waiting) -> list:
    return reads or ([] if readers else writes[:1])


def _writer_preference(readers, reads, writes, waiting) -> list:
    return ([] if readers else writes[:1]) if writes else reads


def _fifo(readers, reads, writes, waiting) -> list:
    if waiting[0].attributes["mode"] == "write":
        return [] if readers else waiting[:1]
    return list(_leading_reads(waiting))


ADMISSION = {
    "reader_preference": _reader_preference,
    "writer_preference": _writer_preference,
    "fifo": _fifo,
}
POLICIES = tuple(ADMISSION)


def admitted(policy: str, lock, waiting: list) -> list:
    """The waiting requests (in request order) the policy grants on ``lock`` now."""
    if lock.attributes["writer"] is not None or not waiting:
        return []
    reads = [request for request in waiting if request.attributes["mode"] == "read"]
    writes = [request for request in waiting if request.attributes["mode"] == "write"]
    return ADMISSION[policy](lock.attributes["readers"], reads, writes, waiting)


def _leading_reads(waiting: list):
    for request in waiting:
        if request.attributes["mode"] != "read":
            return
        yield request


def _tick(block, persistence, engine, backend, config, current) -> None:
    del current  # the port reads the case's lock index itself
    block.port(persistence, engine, backend, config).reconcile()


def readers_writers_block(prefix: str | None, policy: Policy = "fifo") -> CanonicalBlock:
    """A keyed readers/writers lock named by ``prefix`` under ``policy``."""
    if policy not in ADMISSION:
        raise ValueError(f"policy must be one of {POLICIES}, not {policy!r}")
    namespace = Namespace(prefix)

    def port(block, persistence, engine, backend, config) -> LockPort:
        return LockPort(block, entity_reads_of(persistence), engine, backend, config, policy)

    return CanonicalBlock(
        kind=KIND,
        namespace=namespace,
        config_model=ReadersWritersBlockConfig,
        port_factory=port,
        tick=_tick,
        case_attributes=lambda config: {"policy": config.policy, "locks": []},
        extra_entity_types=(
            EntityType(namespace.name("rw_lock"), LockChart),
            EntityType(namespace.name("rw_request"), RequestChart),
        ),
        export_attributes=(
            *columns(namespace.name("case"), CASE_COLUMNS),
            *columns(namespace.name("rw_lock"), LOCK_COLUMNS),
            *columns(namespace.name("rw_request"), REQUEST_COLUMNS),
        ),
    )


__all__ = [
    "POLICIES",
    "LockChart",
    "LockPort",
    "ReadersWritersBlockConfig",
    "RequestChart",
    "admitted",
    "readers_writers_block",
]
