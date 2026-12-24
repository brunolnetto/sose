"""Product metrics of a run (#731), from persisted records only.

Inputs are the persisted ``entity.state_transition`` events (``trigger``,
``from_state``, ``to_state``, logical ``occurred_at``) of sessions, feature
uses, trials, onboarding and activation records, plus the identifying
attributes of those entities (user, feature key, first-session day, signup
time). No latent simulation state is read: the workload user's ``abandoned``
state and its decisions are never inputs. No wall-clock time is read.

The window is ``[start_at, observed_until)``; day ``k`` is complete when
``start_at + (k + 1) days <= observed_until``. A metric whose population is
empty or whose period is not fully observed is ``not_computable`` with a
reason; a metric the domain cannot derive is ``not_derivable``. Neither is 0.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of

from .foundation import ACTIVATION, DAY, FEATURE_USE, ONBOARDING, SESSION, TRIAL, USER
from .metric_catalog import BY_ID, METRICS
from .workload import CASE_TYPE

TRANSITION = "entity.state_transition"
USER_TYPES = frozenset({USER, CASE_TYPE})


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: str  # "value", "not_computable" or "not_derivable"
    value: object = None
    sample_size: int | None = None
    detail: str | None = None


@dataclass(slots=True)
class UsageRecords:
    """What one run persisted, reduced to the facts the metrics read."""

    start_at: datetime
    observed_until: datetime
    signed_up: dict[str, datetime] = field(default_factory=dict)
    closed: dict[str, datetime] = field(default_factory=dict)
    first_day: dict[str, int] = field(default_factory=dict)
    session_user: dict[str, str] = field(default_factory=dict)
    starts: dict[str, datetime] = field(default_factory=dict)
    ends: dict[str, datetime] = field(default_factory=dict)
    use_info: dict[str, tuple[str, str, bool]] = field(default_factory=dict)
    use_times: dict[str, datetime] = field(default_factory=dict)
    # (entity type, trigger, from_state) -> [(entity id, time)]
    outcomes: dict[tuple[str, str, str], list] = field(default_factory=lambda: defaultdict(list))
    milestone_use: dict[str, str] = field(default_factory=dict)
    activation_user: dict[str, str] = field(default_factory=dict)

    @property
    def complete_days(self) -> int:
        return max(0, (self.observed_until - self.start_at) // DAY)

    def day_of(self, at: datetime) -> int:
        return (at - self.start_at) // DAY

    def in_window(self, at: datetime) -> bool:
        return self.start_at <= at < self.observed_until

    def outcome(self, entity_type: str, trigger: str, from_state: str) -> list:
        return [(i, t) for i, t in self.outcomes.get((entity_type, trigger, from_state), ())
                if self.in_window(t)]


def _read_entity(records: UsageRecords, entity) -> None:
    kind, attributes = entity.entity_type, entity.attributes
    if kind in USER_TYPES and entity.state != "pending":
        records.signed_up[entity.id] = datetime.fromisoformat(str(attributes["signed_up_at"]))
    elif kind == SESSION:
        records.session_user[entity.id] = attributes["user_id"]
    elif kind == FEATURE_USE:
        records.use_info[entity.id] = (attributes["user_id"], attributes["feature_key"],
                                       bool(attributes["key_feature"]))
    elif kind == ACTIVATION:
        records.first_day[attributes["user_id"]] = int(attributes["first_day"])
        records.activation_user[entity.id] = attributes["user_id"]
        if attributes.get("milestone_use_id"):
            records.milestone_use[attributes["user_id"]] = attributes["milestone_use_id"]


def _read_event(records: UsageRecords, event) -> None:
    trigger, at = event.payload.get("trigger"), event.occurred_at
    kind = event.entity_type
    if kind == SESSION and trigger in {"start", "end"}:
        (records.starts if trigger == "start" else records.ends)[event.entity_id] = at
    elif kind == FEATURE_USE and trigger == "use":
        records.use_times[event.entity_id] = at
    elif kind == USER and trigger == "close":
        records.closed[event.entity_id] = at
    elif kind in {TRIAL, ONBOARDING, ACTIVATION}:
        records.outcomes[(kind, trigger, event.payload.get("from_state"))].append((event.entity_id, at))


def read_records(persistence, *, start_at: datetime, observed_until: datetime) -> UsageRecords:
    persistence = entity_reads_of(persistence)
    records = UsageRecords(start_at=start_at, observed_until=observed_until)
    for entity in persistence.entities():
        _read_entity(records, entity)
    for event in persistence.events():
        if event.name == TRANSITION and event.occurred_at < observed_until:
            _read_event(records, event)
    return records


def _value(metric_id, value, sample_size, detail=None) -> MetricResult:
    if value is None:
        return MetricResult(metric_id, "not_computable", sample_size=sample_size, detail=detail)
    return MetricResult(metric_id, "value", value, sample_size)


def _share(metric_id, numerator: int, denominator: int, empty: str) -> MetricResult:
    return _value(metric_id, numerator / denominator if denominator else None, denominator, empty)


def _active_users(records: UsageRecords, first: int, last: int) -> dict[int, set[str]]:
    """Product day -> users with a session start that day, for days ``first..last``."""
    days: dict[int, set[str]] = {day: set() for day in range(first, last + 1)}
    for session, at in records.starts.items():
        day = records.day_of(at)
        if first <= day <= last:
            days[day].add(records.session_user[session])
    return days


def _period(records: UsageRecords, length: int) -> tuple[int, int] | None:
    last = records.complete_days - 1
    return None if records.complete_days < length else (last - length + 1, last)


def _actives(records: UsageRecords, metric_id: str, length: int, *, ratio=False) -> MetricResult:
    period = _period(records, length)
    if period is None:
        return _value(metric_id, None, 0, f"fewer than {length} complete days were observed")
    days = _active_users(records, *period)
    distinct = set().union(*days.values())
    if not ratio:
        return _value(metric_id, len(distinct), len(distinct))
    mean_daily = sum(len(users) for users in days.values()) / length
    return _value(metric_id, mean_daily / len(distinct) if distinct else None, len(distinct),
                  "no user was active in the period")


def _dau(records: UsageRecords) -> MetricResult:
    if not records.complete_days:
        return _value("product.dau", None, 0, "no complete day was observed")
    days = _active_users(records, 0, records.complete_days - 1)
    return _value("product.dau", sum(map(len, days.values())) / len(days), len(days))


def _session_duration(records: UsageRecords) -> MetricResult:
    minutes = [(end - records.starts[s]) / timedelta(minutes=1)
               for s, end in records.ends.items() if records.in_window(end) and s in records.starts]
    return _value("product.avg_session_duration", sum(minutes) / len(minutes) if minutes else None,
                  len(minutes), "no session ended in the window")


def _session_frequency(records: UsageRecords) -> MetricResult:
    period = _period(records, 7)
    if period is None:
        return _value("product.session_frequency", None, 0, "fewer than 7 complete days were observed")
    sessions = [s for s, at in records.starts.items() if period[0] <= records.day_of(at) <= period[1]]
    users = {records.session_user[s] for s in sessions}
    return _value("product.session_frequency", len(sessions) / len(users) if users else None,
                  len(users), "no user was active in the period")


def _uses_in_window(records: UsageRecords):
    return [(records.use_info[u], at) for u, at in records.use_times.items() if records.in_window(at)]


def _features(records: UsageRecords) -> tuple[MetricResult, MetricResult]:
    active = {records.session_user[s] for s, at in records.starts.items() if records.in_window(at)}
    adopters: dict[str, set[str]] = defaultdict(set)
    counts: dict[str, int] = defaultdict(int)
    for (user, feature, _), _at in _uses_in_window(records):
        adopters[feature].add(user)
        counts[feature] += 1
    adoption = {f: len(users) / len(active) for f, users in sorted(adopters.items())} if active else None
    frequency = {f: counts[f] / len(users) for f, users in sorted(adopters.items())} or None
    return (_value("product.feature_adoption_rate", adoption, len(active), "no user was active"),
            _value("product.feature_usage_frequency", frequency, sum(counts.values()), "no feature use"))


def _north_star(records: UsageRecords) -> MetricResult:
    period = _period(records, 7)
    if period is None:
        return _value("product.north_star_value", None, 0, "fewer than 7 complete days were observed")
    uses = [1 for (info, at) in _uses_in_window(records)
            if info[2] and period[0] <= records.day_of(at) <= period[1]]
    return _value("product.north_star_value", len(uses), len(uses))


def retention_counts(records: UsageRecords, n: int) -> tuple[int, int]:
    """(retained, eligible): cohort users with a complete day ``n``, and those active on it."""
    eligible = [u for u, day in records.first_day.items() if day + n < records.complete_days]
    active = _active_users(records, 0, records.complete_days - 1)
    retained = sum(1 for u in eligible if u in active[records.first_day[u] + n])
    return retained, len(eligible)


def _retention(records: UsageRecords, n: int) -> MetricResult:
    retained, eligible = retention_counts(records, n)
    return _share(f"product.retention_d{n}", retained, eligible, f"no cohort user has a complete day {n}")


def _rates(records: UsageRecords) -> list[MetricResult]:
    activated = records.outcome(ACTIVATION, "activate", "tracking")
    missed = records.outcome(ACTIVATION, "miss", "tracking")
    completed = records.outcome(ONBOARDING, "complete", "in_progress")
    lapsed = records.outcome(ONBOARDING, "lapse", "in_progress")
    converted = records.outcome(TRIAL, "purchase", "active")
    expired = records.outcome(TRIAL, "expire", "active")
    cancelled = records.outcome(TRIAL, "cancel", "active")
    upgraded = records.outcome(TRIAL, "purchase", "expired")
    return [
        _share("product.activation_rate", len(activated), len(activated) + len(missed),
               "no activation window closed in the window"),
        _share("product.onboarding_completion_rate", len(completed), len(completed) + len(lapsed),
               "no onboarding was resolved in the window"),
        _share("product.trial_to_paid_rate", len(converted),
               len(converted) + len(expired) + len(cancelled), "no trial ended in the window"),
        _share("product.free_to_paid_rate", len(upgraded), len(expired),
               "no trial expired to the free tier in the window"),
    ]


def _time_to_activation(records: UsageRecords) -> MetricResult:
    hours = []
    for activation_id, _at in records.outcome(ACTIVATION, "activate", "tracking"):
        owner = records.activation_user[activation_id]
        milestone = records.use_times.get(records.milestone_use.get(owner, ""))
        if milestone is not None:
            hours.append((milestone - records.signed_up[owner]) / timedelta(hours=1))
    return _value("product.time_to_activation", sum(hours) / len(hours) if hours else None,
                  len(hours), "no user was activated in the window")


def _registered(records: UsageRecords, at: datetime) -> int:
    return sum(1 for u, t in records.signed_up.items()
               if t < at and not (u in records.closed and records.closed[u] < at))


def _growth(records: UsageRecords) -> MetricResult:
    period = _period(records, 7)
    if period is None:
        return _value("product.user_growth_rate", None, 0, "fewer than 7 complete days were observed")
    end = records.start_at + (period[1] + 1) * DAY
    before, after = _registered(records, end - 7 * DAY), _registered(records, end)
    return _value("product.user_growth_rate", (after - before) / before if before else None, before,
                  "no user was registered at the start of the period")


def _not_derivable(metric_id: str) -> MetricResult:
    return MetricResult(metric_id, "not_derivable", detail=BY_ID[metric_id].missing_source)


def compute(records: UsageRecords) -> dict[str, MetricResult]:
    """Every catalog product metric: a value, not computable, or not derivable."""
    results = [
        _dau(records), _session_duration(records), _session_frequency(records), _north_star(records),
        _actives(records, "product.wau", 7), _actives(records, "product.mau", 30),
        _actives(records, "product.dau_mau_ratio", 30, ratio=True), *_features(records),
        *(_retention(records, n) for n in (1, 7, 30)), *_rates(records),
        _time_to_activation(records), _growth(records),
        *(_not_derivable(m.metric_id) for m in METRICS if m.derivability == "not_derivable"),
    ]
    return dict(sorted((result.metric_id, result) for result in results))


def compute_metrics(persistence, *, start_at: datetime, observed_until: datetime) -> dict[str, MetricResult]:
    return compute(read_records(persistence, start_at=start_at, observed_until=observed_until))
