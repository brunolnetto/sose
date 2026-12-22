"""Raw per-run samples for the multi-seed characterization (#906).

Everything is read from a ``WorkloadObservation``, that is from the stored
records of one run; nothing is recomputed from the generator here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.workload.observation import WorkloadObservation
from sose.workload.service import ServiceModel
from sose.workload.spec import ConstantAttribute, UniformAttribute, WorkloadSpec

_US = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class ServiceProbe:
    """A case transition pair whose elapsed time is the declared service, exactly.

    The first ``end_event`` after the first ``start_event`` of a case closes its
    first service round (the round the service model describes).
    """

    start_event: str
    end_event: str


@dataclass(frozen=True, slots=True)
class ServiceDistribution:
    """The declared distribution of per-case service, in multiples of the model's unit."""

    kind: str  # "uniform" or "constant"
    low: float
    high: float

    def cdf(self, value: float) -> float:
        if value <= self.low:
            return 0.0
        if value >= self.high:
            return 1.0
        return (value - self.low) / (self.high - self.low)

    def as_data(self) -> dict[str, object]:
        if self.kind == "constant":
            return {"distribution": "constant", "value": self.low}
        return {"distribution": "uniform", "low": self.low, "high": self.high}


def arrival_span(observation: WorkloadObservation) -> timedelta:
    """The span over which arrivals are expected: the window, cut at ``horizon.until``."""
    horizon = observation.spec.horizon
    window = observation.window
    if horizon is not None and horizon.until is not None:
        window = min(window, horizon.until)
    return window


def arrival_offsets(observation: WorkloadObservation) -> list[timedelta]:
    """Stored arrival offsets from ``start_at``, within the arrival span."""
    span = arrival_span(observation)
    offsets = []
    for case in observation.cases:
        if case.entity is None or "arrived_at" not in case.entity.attributes:
            continue
        offset = datetime.fromisoformat(case.entity.attributes["arrived_at"]) - observation.start_at
        if timedelta(0) <= offset <= span:
            offsets.append(offset)
    return offsets


def interval_counts(observation: WorkloadObservation, bins: int) -> list[int]:
    """Arrivals per equal interval of the arrival span; the end point falls in the last."""
    width_us = (arrival_span(observation) // _US) / bins
    counts = [0] * bins
    for offset in arrival_offsets(observation):
        counts[min(int((offset // _US) / width_us), bins - 1)] += 1
    return counts


def service_distribution(spec: WorkloadSpec, model: ServiceModel) -> ServiceDistribution | None:
    """The declared distribution behind the service model, or ``None`` when not derivable."""
    attribute = spec.attributes.get(model.attribute)
    if attribute is None:
        default = model.default
        return None if default is None else ServiceDistribution("constant", default, default)
    if isinstance(attribute, UniformAttribute):
        return ServiceDistribution("uniform", attribute.low, attribute.high)
    if isinstance(attribute, ConstantAttribute):
        value = float(attribute.value)
        return ServiceDistribution("constant", value, value)
    return None  # pragma: no cover - the model factory refuses other kinds first


def service_values(observation: WorkloadObservation, model: ServiceModel) -> list[float]:
    """Each created case's first-round service, from its persisted attributes."""
    values = []
    for case in observation.cases:
        value = None if case.entity is None else model.case_service(case.entity.attributes)
        if value is not None:
            values.append(value)
    return values


def _first_round(case, probe: ServiceProbe):
    start = next((e for e in case.transitions if e.payload.get("trigger") == probe.start_event), None)
    if start is None:
        return None, None
    end = next((e for e in case.transitions
                if e.payload.get("trigger") == probe.end_event and e.occurred_at >= start.occurred_at), None)
    return start, end


def service_durations(observation: WorkloadObservation, probe: ServiceProbe, model: ServiceModel,
                      longest: float) -> tuple[list[float], int]:
    """First-round service durations in ``model.unit``, and the rounds that never ended.

    Only rounds started at least ``longest`` units before the end of the window
    are kept: whether a round is kept then does not depend on its own duration,
    so the window's end does not censor the sample.
    """
    horizon = longest * model.unit
    durations, unfinished = [], 0
    for case in observation.cases:
        start, end = _first_round(case, probe)
        if start is None or start.occurred_at + horizon >= observation.observed_until:
            continue
        if end is None:
            unfinished += 1
        else:
            durations.append((end.occurred_at - start.occurred_at) / model.unit)
    return durations, unfinished
