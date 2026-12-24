"""Capability checks that see through delegating wrappers (#978, ADR-0022).

``isinstance`` against a ``runtime_checkable`` protocol looks attributes up
statically (``inspect.getattr_static``, Python 3.12+), so it never reaches a
wrapper's ``__getattr__``: a wrapper that delegates to a capable persistence or
unit of work would look incapable. :func:`supports` asks the object itself, with
``getattr``, so a delegating wrapper reports exactly what its inner object can do,
neither more nor less.
"""

from __future__ import annotations

from functools import cache


@cache
def protocol_members(protocol: type) -> frozenset[str]:
    """The public members a protocol declares, its protocol bases included."""
    return frozenset(
        name
        for klass in protocol.__mro__
        if getattr(klass, "_is_protocol", False) and klass.__module__ != "typing"
        for name in vars(klass)
        if not name.startswith("_")
    )


def supports(obj: object, protocol: type) -> bool:
    """Whether ``obj`` offers every member of ``protocol`` as a callable."""
    return all(callable(getattr(obj, name, None)) for name in protocol_members(protocol))


__all__ = ["protocol_members", "supports"]
