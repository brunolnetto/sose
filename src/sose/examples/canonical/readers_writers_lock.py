"""A keyed readers/writers lock as a canonical block (ADR-0025 §3, "Keyed mechanisms").

``readers_writers_block(prefix, policy)`` guards one shared object per **key**, so a
host can lock, for example, one stock position per ``(warehouse, sku)``. Its state
is namespaced entities: one ``rw_lock`` per key (``free``, ``shared`` or
``exclusive``, with its holders) and one ``rw_request`` per request (``waiting`` →
``granted`` → ``released``, with ``requested_at``, ``granted_at`` and
``released_at``). The port is ``read(key, holder, hold)``, ``write(key, holder,
hold)``, ``granted(request)`` and ``release(request)``.

The block grants in its ``reconcile``, once per tick, at the position the host
documents: first it releases every grant whose hold has elapsed (``released_at`` is
``granted_at + hold``, exactly), then it grants what the policy admits:

- ``reader_preference``: every waiting read while no writer holds; a write only when
  no reader holds or waits, so a steady stream of readers starves writers;
- ``writer_preference``: a write as soon as no one holds; reads only while no
  writer holds or waits, so a waiting writer holds new readers back;
- ``fifo``: in request order, a run of reads together, a write alone.

A grant moves the lock first and the request second, and a release the request
first and the lock second; ``reconcile`` repairs a half-applied step left by a
crash, so a restart equals a continuous run. ``hold`` is a ``timedelta``, ``None``
(held until ``release``), or :class:`HoldBounds`, drawn once per request from a
seeded counter stream scoped under ``block.stream_scope``. This block supersedes
the standalone ``readers_writers`` canonical for embedding; that module stays
unchanged, because a keyed lock cannot reproduce its bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sose.api import EntityType
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import draw_uniform

from .blocks import CanonicalBlock, CanonicalBlockConfig, Namespace
from .readers_writers_entities import (
    LOCK_COLUMNS,
    REQUEST_COLUMNS,
    LockChart,
    RequestChart,
    columns,
)

KIND = "readers_writers"
Policy = Literal["reader_preference", "writer_preference", "fifo"]
LockKey = str | tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class HoldBounds:
    """A hold drawn uniformly in ``[low, high]`` from the block's seeded stream."""

    low: timedelta
    high: timedelta

    def __post_init__(self) -> None:
        if not timedelta(0) <= self.low <= self.high:
            raise ValueError("hold bounds need 0 <= low <= high")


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

    def read(self, key: LockKey, holder: str, hold: timedelta | HoldBounds | None = None) -> str:
        return self._request("read", key, holder, hold)

    def write(self, key: LockKey, holder: str, hold: timedelta | HoldBounds | None = None) -> str:
        return self._request("write", key, holder, hold)

    def granted(self, request: str) -> bool:
        return self._entity(self.request_type, request).state == "granted"

    def release(self, request: str) -> None:
        """Release a grant now, or withdraw a request still waiting."""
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

    def _hold_seconds(self, request_id: str, hold) -> float | None:
        if not isinstance(hold, HoldBounds):
            return None if hold is None else hold.total_seconds()
        scope = self.block.stream_scope
        draw = draw_uniform(
            self.engine.context.random,
            stream=":".join(scope),
            entity_id=request_id,
            mechanism="hold",
            legacy_scope=(*scope, request_id),
        )
        return (hold.low + (hold.high - hold.low) * draw).total_seconds()

    def _request(self, mode: str, key: LockKey, holder: str, hold) -> str:
        parts, root = _parts(key), self.block.namespace.key(KIND)
        request_key = (*root, "request", mode, holder, *parts)
        request_id = deterministic_id("entity", self.request_type, *request_key)
        with self.persistence.transaction(owner_id=self.engine.owner_id) as uow:
            if uow.get_entity(self.request_type, request_id) is not None:
                return request_id
            sequence = sum(
                1 for entity in uow.entities() if entity.entity_type == self.request_type
            )
            lock = self.engine.context.entities.create(
                key=(*root, "lock", *parts),
                entity_type=self.lock_type,
                state="free",
                attributes={"key": list(parts), "readers": [], "writer": None},
            )
            if uow.get_entity(self.lock_type, lock.id) is None:
                uow.save_entity(lock)
            request = self.engine.context.entities.create(
                key=request_key,
                entity_type=self.request_type,
                state="waiting",
                attributes={
                    "key": list(parts),
                    "lock_id": lock.id,
                    "holder": holder,
                    "mode": mode,
                    "sequence": sequence,
                    "hold_seconds": self._hold_seconds(request_id, hold),
                    "requested_at": self.engine.context.clock.now.isoformat(),
                    "granted_at": None,
                    "due_at": None,
                    "released_at": None,
                },
            )
            uow.save_entity(request)
        return request_id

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
        self._send(
            lock, "share" if request.attributes["mode"] == "read" else "exclude", request=request.id
        )

    def _unlock(self, request) -> None:
        lock = self._entity(self.lock_type, request.attributes["lock_id"])
        if request.id in lock.attributes["readers"]:
            self._send(lock, "unshare", request=request.id)
        elif lock.attributes["writer"] == request.id:
            self._send(lock, "unexclude", request=request.id)

    def reconcile(self) -> None:
        """Repair, release what is due, then grant what the policy admits."""
        requests = _requests(self.persistence, self.request_type)
        locks = {
            entity.id: entity
            for entity in self.persistence.entities()
            if entity.entity_type == self.lock_type
        }
        now = self.engine.context.clock.now
        for request in requests:
            self._settle(request, locks[request.attributes["lock_id"]], now)
        requests = _requests(self.persistence, self.request_type)
        for lock_id in sorted(locks):
            lock = self._entity(self.lock_type, lock_id)
            waiting = [
                request
                for request in requests
                if request.state == "waiting" and request.attributes["lock_id"] == lock_id
            ]
            for request in admitted(self.policy, lock, waiting):
                self._lock(request)
                self._send(request, "grant", at=now.isoformat())

    def _settle(self, request, lock, now: datetime) -> None:
        holds = request.id in lock.attributes["readers"] or lock.attributes["writer"] == request.id
        if request.state == "waiting" and holds:  # a grant cut between lock and request
            self._send(request, "grant", at=now.isoformat())
        elif request.state == "released" and holds:  # a release cut between request and lock
            self._unlock(request)
        elif request.state == "granted" and _due(request, now):
            self._send(request, "release", at=request.attributes["due_at"])
            self._unlock(request)


def _due(request, now: datetime) -> bool:
    due_at = request.attributes["due_at"]
    return due_at is not None and datetime.fromisoformat(due_at) <= now


def _requests(persistence, request_type: str) -> list:
    return sorted(
        (entity for entity in persistence.entities() if entity.entity_type == request_type),
        key=lambda entity: entity.attributes["sequence"],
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
    del current  # the lock keeps no case state beyond its seed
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
        case_attributes=lambda config: {"policy": config.policy},
        extra_entity_types=(
            EntityType(namespace.name("rw_lock"), LockChart),
            EntityType(namespace.name("rw_request"), RequestChart),
        ),
        export_attributes=(
            *columns(namespace.name("rw_lock"), LOCK_COLUMNS),
            *columns(namespace.name("rw_request"), REQUEST_COLUMNS),
        ),
    )


__all__ = [
    "POLICIES",
    "HoldBounds",
    "LockChart",
    "LockPort",
    "ReadersWritersBlockConfig",
    "RequestChart",
    "admitted",
    "readers_writers_block",
]
