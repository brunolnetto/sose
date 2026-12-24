"""Marketing metrics of a run (#733), from persisted records only.

Inputs are the persisted ``entity.state_transition`` events (``trigger``,
``from_state``, logical ``occurred_at``) of campaigns, sessions, conversions,
leads and emails, plus identifying and configured attributes of those entities
(visitor, conversion kind, campaign budget, email response window). No latent
simulation state is read: the workload visitor's ``abandoned`` state, its
decisions and an email's planned ``response`` are never inputs. No wall-clock
time is read.

The window is ``[start_at, observed_until)``. A metric whose population is
empty is ``not_computable`` with a reason; a metric the domain cannot derive is
``not_derivable``. Neither is 0.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sose.core.entity_reads import entity_reads_of

from .foundation import CAMPAIGN, CONVERSION, DAY, EMAIL, LEAD, SESSION, parse_time
from .metric_catalog import BY_ID, METRICS

TRANSITION = "entity.state_transition"
_EMAIL_EVENTS = frozenset({"deliver", "open", "click", "unsubscribe"})


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: str  # "value", "not_computable" or "not_derivable"
    value: object = None
    sample_size: int | None = None
    detail: str | None = None


@dataclass(slots=True)
class FunnelRecords:
    """What one run persisted, reduced to the facts the metrics read."""

    start_at: datetime
    observed_until: datetime
    budgets: dict[str, int] = field(default_factory=dict)
    session_visitor: dict[str, str] = field(default_factory=dict)
    conversion_info: dict[str, tuple[str, str]] = field(default_factory=dict)  # id -> (kind, session)
    responses_close: dict[str, datetime] = field(default_factory=dict)
    # (entity type, trigger) -> {entity id: time}
    times: dict[tuple[str, str], dict[str, datetime]] = field(default_factory=lambda: defaultdict(dict))

    def in_window(self, at: datetime) -> bool:
        return self.start_at <= at < self.observed_until

    def at(self, entity_type: str, trigger: str) -> dict[str, datetime]:
        return self.times.get((entity_type, trigger), {})

    def count(self, entity_type: str, trigger: str) -> int:
        return sum(1 for at in self.at(entity_type, trigger).values() if self.in_window(at))


def _read_entity(records: FunnelRecords, entity) -> None:
    kind, attributes = entity.entity_type, entity.attributes
    if kind == CAMPAIGN:
        records.budgets[entity.id] = int(attributes["daily_budget_minor"])
    elif kind == SESSION:
        records.session_visitor[entity.id] = attributes["visitor_id"]
    elif kind == CONVERSION:
        records.conversion_info[entity.id] = (attributes["kind"], attributes["session_id"])
    elif kind == EMAIL:
        records.responses_close[entity.id] = parse_time(attributes["responses_close_at"])


_READ = {CAMPAIGN: {"launch", "end"}, SESSION: {"start", "end"}, CONVERSION: {"record"},
         LEAD: {"qualify", "accept", "reject"}, EMAIL: _EMAIL_EVENTS}


def read_records(persistence, *, start_at: datetime, observed_until: datetime) -> FunnelRecords:
    persistence = entity_reads_of(persistence)
    records = FunnelRecords(start_at=start_at, observed_until=observed_until)
    for entity in persistence.entities():
        _read_entity(records, entity)
    for event in persistence.events():
        trigger = event.payload.get("trigger") if event.name == TRANSITION else None
        if trigger in _READ.get(event.entity_type, ()) and event.occurred_at < observed_until:
            records.times[(event.entity_type, trigger)][event.entity_id] = event.occurred_at
    return records


def _value(metric_id, value, sample_size, detail=None) -> MetricResult:
    if value is None:
        return MetricResult(metric_id, "not_computable", sample_size=sample_size, detail=detail)
    return MetricResult(metric_id, "value", value, sample_size)


def _share(metric_id, numerator: int, denominator: int, empty: str) -> MetricResult:
    return _value(metric_id, numerator / denominator if denominator else None, denominator, empty)


def spend_minor(records: FunnelRecords) -> float:
    """Budgeted spend of every campaign over its live time inside the window."""
    ends = records.at(CAMPAIGN, "end")
    total = 0.0
    for cid, launched in records.at(CAMPAIGN, "launch").items():
        start = max(launched, records.start_at)
        stop = min(ends.get(cid, records.observed_until), records.observed_until)
        if stop > start:
            total += records.budgets[cid] * ((stop - start) / DAY)
    return total


def _leads(records: FunnelRecords) -> int:
    return sum(1 for cid, at in records.at(CONVERSION, "record").items()
               if records.in_window(at) and records.conversion_info[cid][0] == "lead")


def _costs(records: FunnelRecords) -> list[MetricResult]:
    spend = spend_minor(records)
    counts = {"lead": _leads(records), "mql": records.count(LEAD, "qualify"),
              "sql": records.count(LEAD, "accept")}
    return [_value(f"marketing.cost_per_{name}", spend / n if n else None, n,
                   f"no {name} in the window")
            for name, n in counts.items()]


def website_conversion_counts(records: FunnelRecords) -> tuple[int, int]:
    """(converted, ended): sessions ended in the window, and those with a recorded conversion."""
    ended = {s for s, at in records.at(SESSION, "end").items() if records.in_window(at)}
    converted = {records.conversion_info[c][1] for c in records.at(CONVERSION, "record")}
    return len(ended & converted), len(ended)


def email_counts(records: FunnelRecords) -> dict[str, tuple[int, int]]:
    """Trigger -> (emails that took it, delivered emails whose response window closed)."""
    delivered = {e for e, at in records.at(EMAIL, "deliver").items()
                 if records.in_window(at) and records.responses_close[e] <= records.observed_until}
    return {trigger: (len(delivered & set(records.at(EMAIL, trigger))), len(delivered))
            for trigger in ("open", "click", "unsubscribe")}


def review_counts(records: FunnelRecords) -> tuple[int, int]:
    """(accepted, reviewed) MQLs in the window."""
    accepted, rejected = records.count(LEAD, "accept"), records.count(LEAD, "reject")
    return accepted, accepted + rejected


def _rates(records: FunnelRecords) -> list[MetricResult]:
    emails = email_counts(records)
    empty = "no delivered email had its response window close in the window"
    return [
        _share("marketing.website_conversion_rate", *website_conversion_counts(records),
               "no session ended in the window"),
        _share("marketing.mql_to_sql_rate", *review_counts(records), "no MQL was reviewed in the window"),
        _share("marketing.email_open_rate", *emails["open"], empty),
        _share("marketing.email_click_rate", *emails["click"], empty),
        _share("marketing.unsubscribe_rate", *emails["unsubscribe"], empty),
    ]


def _volumes(records: FunnelRecords) -> list[MetricResult]:
    leads, sessions = _leads(records), records.count(SESSION, "start")
    mqls, sqls = records.count(LEAD, "qualify"), records.count(LEAD, "accept")
    return [_value("marketing.website_sessions", sessions, sessions),
            _value("marketing.leads_generated", leads, leads),
            _value("marketing.mql_volume", mqls, mqls),
            _value("marketing.sql_volume", sqls, sqls)]


def _not_derivable(metric_id: str) -> MetricResult:
    return MetricResult(metric_id, "not_derivable", detail=BY_ID[metric_id].missing_source)


def compute(records: FunnelRecords) -> dict[str, MetricResult]:
    """Every catalog marketing metric: a value, not computable, or not derivable."""
    results = [*_volumes(records), *_rates(records), *_costs(records),
               *(_not_derivable(m.metric_id) for m in METRICS if m.derivability == "not_derivable")]
    return dict(sorted((result.metric_id, result) for result in results))


def compute_metrics(persistence, *, start_at: datetime, observed_until: datetime) -> dict[str, MetricResult]:
    return compute(read_records(persistence, start_at=start_at, observed_until=observed_until))


def signup_bridge_counts(records: FunnelRecords) -> dict[str, int]:
    """Both sides of ``product.signup_conversion_rate`` as this domain records them.

    Not a catalog value: the product metric needs the join described in
    ``metric_catalog.BRIDGES`` before signups here can be counted as product users.
    """
    visitors = {records.session_visitor[s] for s, at in records.at(SESSION, "start").items()
                if records.in_window(at)}
    signups = sum(1 for c, at in records.at(CONVERSION, "record").items()
                  if records.in_window(at) and records.conversion_info[c][0] == "signup")
    return {"visitors": len(visitors), "signups": signups}
