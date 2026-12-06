"""Declared anomaly profiles of the Fleet dataset (#776): kinds, scopes, rates, plan.

An anomaly profile declares one kind of imperfection that a heterogeneous source
introduces (``anomalies.md``, section 2), the records it may touch (its scope) and
the share of those records it touches (its rate, overridable per scope). A plan is
the set of enabled profiles; ``anomaly_variants`` applies it to a clean reference
set and returns a corrupted *copy* with a ledger, never changing the reference.

Selection is drawn from the ``anomaly`` stream of ``CounterRandomSource``, keyed by
the profile id and the record key (``anomaly_variants``), so enabling, removing or
reordering one profile never changes the records another profile selects.

``describe`` and ``fingerprint`` give the manifest fragment that records which
profiles were enabled and with which parameters (#777 carries it). The kinds are
``config.ANOMALY_KINDS``; ``plan_from_config`` turns the configuration's
``anomalies`` mapping (kind to rate) into a plan with the default parameters.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any, Protocol

from sose.export import encode_row

from .config import ANOMALY_KIND_ORDER, ANOMALY_KINDS, FleetDatasetConfig

STREAM = "anomaly"
ANOMALY_MODEL_VERSION = 1
# The parameters each kind reads; ``describe`` records only these.
PARAMETERS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "absence": (),
    "association_ambiguity": ("candidates",),
    "resolution_inconsistency": (),
    "delay": ("max_delay",),
    "duplication": ("max_delay",),
    "revision": ("max_delay", "reversal_share", "max_adjustment"),
})
# Kinds whose effect needs a positive ``max_delay``.
_DELAYED = frozenset({"delay", "duplication", "revision"})
# The default parameters of ``plan_from_config`` (assumed and synthetic, like #773).
DEFAULT_MAX_DELAY: Mapping[str, timedelta] = MappingProxyType({
    "delay": timedelta(hours=2), "duplication": timedelta(hours=1),
    "revision": timedelta(days=1),
})


class AnomalyError(ValueError):
    """An anomaly profile, scope or plan is invalid."""


class Scoped(Protocol):
    """What a scope reads of a record (``anomaly_records.ReferenceRecord``)."""

    @property
    def record_type(self) -> str: ...
    @property
    def tenant_id(self) -> str: ...
    @property
    def source(self) -> str: ...
    @property
    def entity_id(self) -> str | None: ...
    @property
    def occurred_at(self) -> datetime: ...


def _rate(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        raise AnomalyError(f"{name} must be a probability in [0, 1], got {value!r}")


def _names(name: str, values: Iterable[str]) -> frozenset[str]:
    if isinstance(values, str):
        raise AnomalyError(f"{name} must be a collection of names, not a string")
    found = frozenset(values)
    if any(not isinstance(value, str) or not value for value in found):
        raise AnomalyError(f"{name} must hold non-empty names")
    return found


@dataclass(frozen=True)
class AnomalyScope:
    """The records a profile (or a rate override) applies to.

    An empty set means "any". ``period`` is ``[start, end)`` on the record's event
    time (``occurred_at``, or ``observed_at`` for telemetry); either bound may be
    ``None``. ``sources`` are the reporting sources (``anomaly_records``): a card
    issuer, a toll operator, or ``telemetry:<channel>``; ``entities`` are vehicles.
    """

    tenants: frozenset[str] = frozenset()
    sources: frozenset[str] = frozenset()
    entities: frozenset[str] = frozenset()
    record_types: frozenset[str] = frozenset()
    start: datetime | None = None
    end: datetime | None = None

    def __post_init__(self) -> None:
        for name in ("tenants", "sources", "entities", "record_types"):
            object.__setattr__(self, name, _names(name, getattr(self, name)))
        for bound in (self.start, self.end):
            if bound is not None and bound.tzinfo is None:
                raise AnomalyError("a scope period must use timezone-aware instants")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise AnomalyError("a scope period must end after it starts")

    def contains(self, record: Scoped) -> bool:
        return (_member(self.tenants, record.tenant_id)
                and _member(self.sources, record.source)
                and _member(self.entities, record.entity_id)
                and _member(self.record_types, record.record_type)
                and (self.start is None or record.occurred_at >= self.start)
                and (self.end is None or record.occurred_at < self.end))

    def describe(self) -> dict[str, object]:
        data: dict[str, object] = {name: sorted(getattr(self, name)) for name in
                                   ("tenants", "sources", "entities", "record_types")}
        data["start"] = None if self.start is None else self.start.isoformat()
        data["end"] = None if self.end is None else self.end.isoformat()
        return data


def _member(names: frozenset[str], value: str | None) -> bool:
    return not names or value in names


@dataclass(frozen=True)
class ScopedRate:
    """A rate that replaces the profile's rate inside ``scope`` (``0`` excludes it)."""

    scope: AnomalyScope
    rate: float

    def __post_init__(self) -> None:
        _rate("an override rate", self.rate)

    def describe(self) -> dict[str, object]:
        return {"scope": self.scope.describe(), "rate": self.rate}


@dataclass(frozen=True)
class AnomalyProfile:
    """One declared anomaly kind with its scope, rates and parameters.

    The rate of a record is the rate of the first override whose scope contains it,
    else ``rate``; a record outside ``scope`` is never selected. Parameters:

    - ``max_delay`` (``delay``, ``duplication``, ``revision``): the bound of the drawn
      extra delay, ``max(1 µs, U(0, 1) * max_delay)``;
    - ``reversal_share`` (``revision``): the probability that a revision is a reversal
      rather than a correction;
    - ``max_adjustment`` (``revision``): a correction scales the amount by a factor
      drawn in ``[1 - max_adjustment, 1 + max_adjustment]``;
    - ``candidates`` (``association_ambiguity``): how many vehicles of the tenant,
      the true one included, the ambiguity lists.
    """

    profile_id: str
    kind: str
    rate: float
    scope: AnomalyScope = field(default_factory=AnomalyScope)
    overrides: tuple[ScopedRate, ...] = ()
    max_delay: timedelta = timedelta(0)
    reversal_share: float = 0.5
    max_adjustment: float = 0.2
    candidates: int = 2

    def __post_init__(self) -> None:
        if not isinstance(self.profile_id, str) or not self.profile_id:
            raise AnomalyError("profile_id must be a non-empty string")
        if self.kind not in ANOMALY_KINDS:
            raise AnomalyError(f"unknown anomaly kind {self.kind!r}; known kinds: "
                               f"{', '.join(ANOMALY_KIND_ORDER)}")
        _rate("rate", self.rate)
        object.__setattr__(self, "overrides", tuple(self.overrides))
        _check_parameters(self)

    def rate_for(self, record: Scoped) -> float:
        """The selection rate of ``record``: ``0`` outside the scope."""
        if not self.scope.contains(record):
            return 0.0
        for override in self.overrides:
            if override.scope.contains(record):
                return override.rate
        return self.rate

    def describe(self) -> dict[str, object]:
        data: dict[str, object] = {
            "profile_id": self.profile_id, "kind": self.kind, "rate": self.rate,
            "scope": self.scope.describe(),
            "overrides": [override.describe() for override in self.overrides],
        }
        for name in PARAMETERS[self.kind]:
            value = getattr(self, name)
            data[name] = value.total_seconds() if isinstance(value, timedelta) else value
        return data


def _check_parameters(profile: AnomalyProfile) -> None:
    _rate("reversal_share", profile.reversal_share)
    if isinstance(profile.max_adjustment, bool) or not 0 < profile.max_adjustment < 1:
        raise AnomalyError("max_adjustment must be in (0, 1)")
    if isinstance(profile.candidates, bool) or not isinstance(profile.candidates, int) \
            or profile.candidates < 2:
        raise AnomalyError("candidates must be an integer >= 2")
    if profile.kind in _DELAYED and profile.max_delay <= timedelta(0):
        raise AnomalyError(f"a {profile.kind} profile needs max_delay > 0")


@dataclass(frozen=True)
class AnomalyPlan:
    """The enabled profiles: unique ids, at most one profile of each kind.

    One profile per kind keeps the interaction of kinds a fixed table (``anomalies.md``,
    section 5); a per-tenant, per-source, per-entity or per-period rate is an override.
    """

    profiles: tuple[AnomalyProfile, ...] = ()

    def __post_init__(self) -> None:
        profiles = tuple(sorted(self.profiles,
                                key=lambda item: ANOMALY_KIND_ORDER.index(item.kind)))
        object.__setattr__(self, "profiles", profiles)
        ids = [profile.profile_id for profile in profiles]
        kinds = [profile.kind for profile in profiles]
        if len(set(ids)) != len(ids):
            raise AnomalyError(f"profile ids must be unique, got {sorted(ids)}")
        if len(set(kinds)) != len(kinds):
            raise AnomalyError(f"a plan holds at most one profile of each kind, got "
                               f"{sorted(kinds)}")

    def only(self, profile_id: str) -> AnomalyPlan:
        """The plan with profile ``profile_id`` alone."""
        for profile in self.profiles:
            if profile.profile_id == profile_id:
                return AnomalyPlan((profile,))
        raise AnomalyError(f"no profile {profile_id!r} in the plan")

    def describe(self) -> dict[str, object]:
        return {
            "model_version": ANOMALY_MODEL_VERSION, "stream": STREAM,
            "profiles": [profile.describe() for profile in
                         sorted(self.profiles, key=lambda item: item.profile_id)],
        }


def fingerprint(plan: AnomalyPlan) -> str:
    """SHA-256 of the canonical JSON of ``plan.describe()``."""
    return hashlib.sha256(encode_row(plan.describe()).encode("utf-8")).hexdigest()


def default_profile(kind: str, rate: float, *, profile_id: str | None = None,
                    **values: Any) -> AnomalyProfile:
    """A profile (named after its kind by default) with the default parameters of the kind."""
    values.setdefault("max_delay", DEFAULT_MAX_DELAY.get(kind, timedelta(0)))
    return AnomalyProfile(profile_id or kind, kind, rate, **values)


def plan_from_config(config: FleetDatasetConfig) -> AnomalyPlan:
    """The plan of ``config.anomalies``: one dataset-wide profile per enabled kind."""
    return AnomalyPlan(tuple(default_profile(kind, rate)
                             for kind, rate in sorted(config.anomalies.items())))
