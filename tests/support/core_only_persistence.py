"""A persistence adapter that offers the frozen core and nothing else (#978, ADR-0022).

It wraps a :class:`MemoryPersistence` and exposes only the methods of
``PersistenceCore``; its units of work expose only ``UnitOfWorkCore``. Any other
attribute raises :class:`AttributeError`, so ``isinstance`` checks against the
capability protocols fail exactly as they would for an out-of-tree adapter written
against v0.13.0.
"""

from __future__ import annotations

from contextlib import contextmanager

from sose.persistence import base
from sose.persistence.memory import MemoryPersistence


def protocol_methods(protocol: type) -> frozenset[str]:
    """Public members a protocol declares, its protocol bases included."""
    return frozenset(
        name
        for klass in protocol.__mro__
        if klass.__module__ == base.__name__
        for name in vars(klass)
        if not name.startswith("_")
    )


class _Restricted:
    _allowed: frozenset[str] = frozenset()

    def __init__(self, inner) -> None:
        self._inner = inner

    def __getattr__(self, name: str):
        if name.startswith("_") or name not in self._allowed:
            raise AttributeError(name)
        return getattr(self._inner, name)


class CoreOnlyUnitOfWork(_Restricted):
    _allowed = protocol_methods(base.UnitOfWorkCore)


class CoreOnlyPersistence(_Restricted):
    _allowed = protocol_methods(base.PersistenceCore) - {"transaction"}

    def __init__(self, inner: MemoryPersistence | None = None) -> None:
        super().__init__(inner if inner is not None else MemoryPersistence())
        self.closed = False

    @contextmanager
    def transaction(self, **kwargs):
        with self._inner.transaction(**kwargs) as uow:
            yield CoreOnlyUnitOfWork(uow)

    def close(self) -> None:
        self.closed = True
