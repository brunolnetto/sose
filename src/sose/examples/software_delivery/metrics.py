"""Engineering metrics of a Software delivery run (#735), from persisted records only.

Inputs are the persisted ``entity.state_transition`` events (``trigger`` and
logical ``occurred_at``) of changes, deployments, releases and incidents, plus
attributes set when those records were created: a deployment's ``kind`` and
``incident_id`` (why it exists) and an incident's ``deployment_id`` (what caused
it). No outcome attribute is read: the sampled decisions, the workload case
chart and the scripted configuration are never inputs, and no wall-clock time
is read.

The window is ``[start_at, observed_until)``. A metric whose population is empty
is ``not_computable`` with a reason; a metric the domain cannot derive is
``not_derivable``. Neither is 0.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median

from sose.core.entity_reads import entity_reads_of

from .identity import CHANGE, DEPLOYMENT, INCIDENT, RELEASE, ROLLBACK
from .metric_catalog import METRICS

TRANSITION = "entity.state_transition"
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
_READ = {CHANGE: {"submit", "deploy"}, DEPLOYMENT: {"go_live", "verify", "fail"},
         RELEASE: {"certify", "roll_back", "patch", "withdraw"}, INCIDENT: {"restore"}}
RELEASE_ENDS = ("certify", "roll_back", "patch", "withdraw")


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: str  # "value", "not_computable" or "not_derivable"
    value: object = None
    sample_size: int | None = None
    detail: str | None = None


@dataclass(slots=True)
class DeliveryRecords:
    """What one run persisted, reduced to the facts the metrics read."""

    start_at: datetime
    observed_until: datetime
    deployment_kind: dict[str, str] = field(default_factory=dict)
    remediation: set[str] = field(default_factory=set)
    incident_cause: dict[str, str] = field(default_factory=dict)
    # (entity type, trigger) -> {entity id: time}
    times: dict[tuple[str, str], dict[str, datetime]] = field(default_factory=lambda: defaultdict(dict))

    def in_window(self, at: datetime) -> bool:
        return self.start_at <= at < self.observed_until

    def at(self, entity_type: str, trigger: str) -> dict[str, datetime]:
        return self.times.get((entity_type, trigger), {})

    def within(self, entity_type: str, trigger: str) -> dict[str, datetime]:
        return {key: at for key, at in self.at(entity_type, trigger).items() if self.in_window(at)}


def _read_entity(records: DeliveryRecords, entity) -> None:
    if entity.entity_type == DEPLOYMENT:
        records.deployment_kind[entity.id] = entity.attributes["kind"]
        if entity.attributes["incident_id"] is not None:
            records.remediation.add(entity.id)
    elif entity.entity_type == INCIDENT:
        records.incident_cause[entity.id] = entity.attributes["deployment_id"]


def read_records(persistence, *, start_at: datetime, observed_until: datetime) -> DeliveryRecords:
    persistence = entity_reads_of(persistence)
    records = DeliveryRecords(start_at=start_at, observed_until=observed_until)
    for entity in persistence.entities():
        _read_entity(records, entity)
    for event in persistence.events():
        trigger = event.payload.get("trigger") if event.name == TRANSITION else None
        if trigger in _READ.get(event.entity_type, ()) and event.occurred_at < observed_until:
            records.times[(event.entity_type, trigger)][event.entity_id] = event.occurred_at
    return records


def _value(metric_id: str, value, sample_size: int, detail: str) -> MetricResult:
    if value is None:
        return MetricResult(metric_id, "not_computable", sample_size=sample_size, detail=detail)
    return MetricResult(metric_id, "value", value, sample_size)


def _share(metric_id: str, counts: tuple[int, int], empty: str) -> MetricResult:
    hits, size = counts
    return _value(metric_id, hits / size if size else None, size, empty)


def _median_hours(metric_id: str, spans: list[timedelta], empty: str) -> MetricResult:
    return _value(metric_id, median(spans) / HOUR if spans else None, len(spans), empty)


def change_fail_counts(records: DeliveryRecords) -> tuple[int, int]:
    """(failed, ended): release deployments whose bake window ended in the window."""
    failed = {d for d in records.within(DEPLOYMENT, "fail") if records.deployment_kind[d] != ROLLBACK}
    verified = {d for d in records.within(DEPLOYMENT, "verify") if records.deployment_kind[d] != ROLLBACK}
    return len(failed), len(failed) + len(verified)


def release_success_counts(records: DeliveryRecords) -> tuple[int, int]:
    """(certified, concluded): releases whose concluding transition is in the window."""
    concluded = {trigger: len(records.within(RELEASE, trigger)) for trigger in RELEASE_ENDS}
    return concluded["certify"], sum(concluded.values())


def rework_counts(records: DeliveryRecords) -> tuple[int, int]:
    """(remediation, all): deployments that went live in the window."""
    live = records.within(DEPLOYMENT, "go_live")
    return len(live.keys() & records.remediation), len(live)


def _lead_times(records: DeliveryRecords) -> list[timedelta]:
    submitted = records.at(CHANGE, "submit")
    return [at - submitted[change] for change, at in records.within(CHANGE, "deploy").items()]


def _recovery_times(records: DeliveryRecords) -> list[timedelta]:
    failed = records.at(DEPLOYMENT, "fail")
    return [at - failed[records.incident_cause[incident]]
            for incident, at in records.within(INCIDENT, "restore").items()]


def outage_intervals(records: DeliveryRecords) -> list[tuple[datetime, datetime]]:
    """[detection, restore) of every incident, clipped to the window; open ones end at its end."""
    failed, restored = records.at(DEPLOYMENT, "fail"), records.at(INCIDENT, "restore")
    intervals = []
    for incident, cause in records.incident_cause.items():
        if cause not in failed:
            continue
        start = max(failed[cause], records.start_at)
        stop = min(restored.get(incident, records.observed_until), records.observed_until)
        if stop > start:
            intervals.append((start, stop))
    return intervals


def _union(intervals: list[tuple[datetime, datetime]]) -> timedelta:
    total, reach = timedelta(0), None
    for start, stop in sorted(intervals):
        if reach is not None and start < reach:
            start = reach
        if stop > start:
            total += stop - start
            reach = stop
    return total


def _availability(records: DeliveryRecords) -> MetricResult:
    window = records.observed_until - records.start_at
    intervals = outage_intervals(records)
    value = 1 - _union(intervals) / window if window > timedelta(0) else None
    return _value("engineering.service_availability", value, len(intervals), "the window is empty")


def _volumes(records: DeliveryRecords) -> list[MetricResult]:
    live, deployed = len(records.within(DEPLOYMENT, "go_live")), len(records.within(CHANGE, "deploy"))
    days = (records.observed_until - records.start_at) / DAY
    return [_value("engineering.deployment_frequency", live / days if days > 0 else None, live,
                   "the window is empty"),
            _value("engineering.change_volume", deployed, deployed, "")]


def compute(records: DeliveryRecords) -> dict[str, MetricResult]:
    """Every catalog metric of this domain: a value, not computable, or not derivable."""
    results = [
        *_volumes(records),
        _share("engineering.change_fail_rate", change_fail_counts(records),
               "no release deployment ended its bake window in the window"),
        _share("engineering.release_success_rate", release_success_counts(records),
               "no release concluded in the window"),
        _share("engineering.deployment_rework_rate", rework_counts(records),
               "no deployment went live in the window"),
        _median_hours("engineering.change_lead_time", _lead_times(records),
                      "no change was deployed in the window"),
        _median_hours("engineering.failed_deployment_recovery_time", _recovery_times(records),
                      "no incident was restored in the window"),
        _availability(records),
        *(MetricResult(m.metric_id, "not_derivable", detail=m.missing_source)
          for m in METRICS if m.derivability == "not_derivable"),
    ]
    return dict(sorted((result.metric_id, result) for result in results))


def compute_metrics(persistence, *, start_at: datetime, observed_until: datetime) -> dict[str, MetricResult]:
    return compute(read_records(persistence, start_at=start_at, observed_until=observed_until))

