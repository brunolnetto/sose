"""Corrupted variants of a clean reference set, with a ledger (#776).

``generate_variant`` applies an ``AnomalyPlan`` to a ``ReferenceSet`` and returns a
new ``AnomalyVariant``: rows (deep copies) and a ledger entry for every selected
(profile, record) pair. The reference set and any store it was read from are never
written. ``profile_variants`` gives one variant per profile, applied alone.

Selection. A profile selects a record when the record is in its scope, eligible for
its kind (``anomalies.md``, section 3) and ``bernoulli(rate, stream="anomaly",
entity_id=record.key, mechanism="<profile_id>:select")`` holds. Every other draw of a
profile is keyed the same way with its own mechanism. So a selection depends only on
the seed, the profile id and the record key: never on another profile, on the
record's position or on the other records.

Provenance. Every row a profile changed or added carries ``anomalies``: one mark per
applied profile, with ``anomaly_id``, ``profile_id``, ``kind``, ``rule`` and
``original_record_id``. Every row has the column (empty for an untouched row, which
otherwise equals its reference row). An absent record leaves no row: the ledger lists
it, as it lists a selection that another kind suppressed (section 5).
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource

from .anomalies import STREAM, AnomalyPlan, AnomalyProfile, fingerprint, plan_from_config
from .anomaly_records import ReferenceRecord, ReferenceSet, rows_sha256
from .config import ANOMALY_KINDS, FleetDatasetConfig
from .transactions import FINAL_KINDS, transaction_id

MARK_COLUMN = "anomalies"
APPLIED, SUPPRESSED = "applied", "suppressed"
COMBINED = "combined"
_MICROSECOND = timedelta(microseconds=1)
# A kind applied to a record suppresses these kinds selected for the same record.
SUPPRESSES: Mapping[str, frozenset[str]] = {
    "absence": ANOMALY_KINDS - {"absence"},
    "association_ambiguity": frozenset({"resolution_inconsistency"}),
}


@dataclass(frozen=True)
class AnomalyEntry:
    """One selection of one profile for one reference record, applied or suppressed."""

    anomaly_id: str
    profile_id: str
    kind: str
    rule: str
    record_type: str
    record_key: str
    original_record_id: str
    tenant_id: str
    status: str
    suppressed_by: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def mark(self) -> dict[str, str]:
        """The provenance a changed or added row carries."""
        return {"anomaly_id": self.anomaly_id, "profile_id": self.profile_id,
                "kind": self.kind, "rule": self.rule,
                "original_record_id": self.original_record_id}

    def as_row(self) -> dict[str, Any]:
        return {**self.mark(), "record_type": self.record_type, "record_key": self.record_key,
                "tenant_id": self.tenant_id, "status": self.status,
                "suppressed_by": self.suppressed_by, "details": dict(self.details)}


@dataclass(frozen=True)
class _Context:
    """What eligibility and the association kinds read of the whole reference set."""

    superseded: frozenset[str]
    vehicles: Mapping[str, tuple[str, ...]]

    @classmethod
    def of(cls, reference: ReferenceSet) -> _Context:
        return cls(reference.superseded(), reference.vehicles())

    def others(self, record: ReferenceRecord) -> tuple[str, ...]:
        """The tenant's other vehicles."""
        return tuple(item for item in self.vehicles.get(record.tenant_id, ())
                     if item != record.entity_id)


def _not_superseded(record: ReferenceRecord, context: _Context) -> bool:
    return record.record_id not in context.superseded


def _reassignable(record: ReferenceRecord, context: _Context) -> bool:
    return (record.spec.association is not None and record.entity_id is not None
            and bool(context.others(record)))


def _revisable(record: ReferenceRecord, context: _Context) -> bool:
    return (record.spec.supersedable and record.row.get("kind") not in FINAL_KINDS
            and _not_superseded(record, context))


def _any(record: ReferenceRecord, context: _Context) -> bool:
    return True


ELIGIBLE: Mapping[str, Callable[[ReferenceRecord, _Context], bool]] = {
    "absence": _not_superseded, "association_ambiguity": _reassignable,
    "resolution_inconsistency": _reassignable, "delay": _any, "duplication": _any,
    "revision": _revisable,
}


def is_selected(source: CounterRandomSource, profile: AnomalyProfile, record: ReferenceRecord,
                context: _Context) -> bool:
    rate = profile.rate_for(record)
    return (rate > 0 and ELIGIBLE[profile.kind](record, context)
            and source.bernoulli(rate, stream=STREAM, entity_id=record.key,
                                 mechanism=f"{profile.profile_id}:select"))


def selection(reference: ReferenceSet, plan: AnomalyPlan, source: CounterRandomSource
              ) -> dict[str, tuple[str, ...]]:
    """The record keys each profile selects, in reference order."""
    context = _Context.of(reference)
    return {profile.profile_id: tuple(record.key for record in reference.records
                                      if is_selected(source, profile, record, context))
            for profile in plan.profiles}


@dataclass
class _Delivery:
    """The variant rows of one reference record while its profiles apply."""

    source: CounterRandomSource
    record: ReferenceRecord
    context: _Context
    row: dict[str, Any]
    ingested: datetime
    marks: list[dict[str, str]] = field(default_factory=list)
    extra: list[dict[str, Any]] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)
    absent: bool = False

    def draw(self, profile: AnomalyProfile, mechanism: str, suffix: str = "") -> float:
        return self.source.uniform(stream=STREAM, entity_id=self.record.key + suffix,
                                   mechanism=f"{profile.profile_id}:{mechanism}")

    def delay(self, profile: AnomalyProfile, mechanism: str) -> timedelta:
        return max(_MICROSECOND, profile.max_delay * self.draw(profile, mechanism))

    def ranked(self, profile: AnomalyProfile, mechanism: str) -> list[str]:
        """The tenant's other vehicles, ordered by one keyed draw each."""
        return sorted(self.context.others(self.record),
                      key=lambda item: (self.draw(profile, mechanism, f"|{item}"), item))

    def copy_row(self, mark: dict[str, str], marks: list[dict[str, str]]) -> dict[str, Any]:
        row = copy.deepcopy(self.row)
        row[MARK_COLUMN] = [*copy.deepcopy(marks), mark]
        return row


Mark = Callable[[str], dict[str, str]]
Handler = Callable[[_Delivery, AnomalyProfile, Mark], tuple[str, dict[str, Any]]]


def _absence(state: _Delivery, profile: AnomalyProfile, mark: Mark
             ) -> tuple[str, dict[str, Any]]:
    state.absent = True
    return "absence.not_delivered", {}


def _ambiguity(state: _Delivery, profile: AnomalyProfile, mark: Mark
               ) -> tuple[str, dict[str, Any]]:
    name, original = state.record.spec.association, state.record.entity_id
    decoys = state.ranked(profile, "candidate")[:profile.candidates - 1]
    state.row[name] = None  # type: ignore[index]
    return "association_ambiguity.unresolved", {
        "field": name, "original_value": original,
        "candidates": sorted([original, *decoys])}


def _inconsistency(state: _Delivery, profile: AnomalyProfile, mark: Mark
                   ) -> tuple[str, dict[str, Any]]:
    name, original = state.record.spec.association, state.record.entity_id
    assigned = state.ranked(profile, "reassign")[0]
    state.row[name] = assigned  # type: ignore[index]
    return "resolution_inconsistency.reassigned", {
        "field": name, "original_value": original, "assigned_value": assigned}


def _delay(state: _Delivery, profile: AnomalyProfile, mark: Mark
           ) -> tuple[str, dict[str, Any]]:
    extra, before = state.delay(profile, "delay"), state.ingested
    state.ingested = before + extra
    state.row[state.record.spec.ingested] = state.ingested.isoformat()
    return "delay.ingested_later", {"delay_seconds": extra.total_seconds(),
                                    "original_ingested_at": before.isoformat(),
                                    "ingested_at": state.ingested.isoformat()}


def _duplication(state: _Delivery, profile: AnomalyProfile, mark: Mark
                 ) -> tuple[str, dict[str, Any]]:
    extra, rule = state.delay(profile, "redelivery"), "duplication.redelivered"
    ingested = (state.ingested + extra).isoformat()
    row = state.copy_row(mark(rule), state.marks)
    row[state.record.spec.ingested] = ingested
    state.extra.append(row)
    return rule, {"delay_seconds": extra.total_seconds(),
                                       "ingested_at": ingested}


def _revision(state: _Delivery, profile: AnomalyProfile, mark: Mark
              ) -> tuple[str, dict[str, Any]]:
    record, spec = state.record, state.record.spec
    reference, reported_field = record.row, str(spec.reported)
    reported = datetime.fromisoformat(reference[reported_field]) + state.delay(profile, "report")
    kind = "reversal" if state.draw(profile, "kind") < profile.reversal_share else "correction"
    external = f"{reference['external_id']}~{profile.profile_id}"
    revision_id = transaction_id(record.record_type, record.tenant_id, record.source, external)
    row = {**copy.deepcopy(dict(reference)), "id": revision_id, "external_id": external,
           "kind": kind, "supersedes": record.record_id, reported_field: reported.isoformat(),
           spec.ingested: max(reported, state.ingested).isoformat(),
           MARK_COLUMN: [mark(f"revision.{kind}")]}
    details: dict[str, Any] = {"revision_kind": kind, "revision_record_id": revision_id,
                               "reported_at": reported.isoformat()}
    if kind == "reversal":
        row["occurred_at"] = reported.isoformat()
    else:
        row["amount_minor"] = details["amount_minor"] = _adjusted(state, profile)
    state.extra.append(row)
    return f"revision.{kind}", details


def _adjusted(state: _Delivery, profile: AnomalyProfile) -> int:
    amount: int = state.record.row["amount_minor"]
    factor = 1 + profile.max_adjustment * (2 * state.draw(profile, "adjustment") - 1)
    adjusted = max(1, round(amount * factor))
    return adjusted if adjusted != amount else amount + 1


HANDLERS: Mapping[str, Handler] = {
    "absence": _absence, "association_ambiguity": _ambiguity,
    "resolution_inconsistency": _inconsistency, "delay": _delay,
    "duplication": _duplication, "revision": _revision,
}


def _entry(profile: AnomalyProfile, record: ReferenceRecord, rule: str, status: str,
           suppressed_by: str | None = None, details: Mapping[str, Any] | None = None
           ) -> AnomalyEntry:
    return AnomalyEntry(deterministic_id("sose.fleet.anomaly", profile.profile_id, record.key),
                        profile.profile_id, profile.kind, rule, record.record_type,
                        record.key, record.record_id, record.tenant_id, status, suppressed_by,
                        details or {})


def _marker(profile: AnomalyProfile, record: ReferenceRecord) -> Mark:
    return lambda rule: _entry(profile, record, rule, APPLIED).mark()


def _blocker(state: _Delivery, kind: str) -> str | None:
    return next((applied for applied in state.applied
                 if kind in SUPPRESSES.get(applied, frozenset())), None)


def _apply_record(source: CounterRandomSource, record: ReferenceRecord,
                  profiles: list[AnomalyProfile], context: _Context
                  ) -> tuple[list[dict[str, Any]], list[AnomalyEntry]]:
    state = _Delivery(source, record, context, copy.deepcopy(dict(record.row)),
                      record.ingested_at)
    entries = []
    for profile in profiles:  # the plan keeps them in ANOMALY_KIND_ORDER
        blocker = _blocker(state, profile.kind)
        if blocker is not None:
            entries.append(_entry(profile, record, f"{profile.kind}.suppressed", SUPPRESSED,
                                  blocker))
            continue
        rule, details = HANDLERS[profile.kind](state, profile, _marker(profile, record))
        entry = _entry(profile, record, rule, APPLIED, None, details)
        state.applied.append(profile.kind)
        entries.append(entry)
        if profile.kind not in ("duplication", "revision"):
            state.marks.append(entry.mark())
    if state.absent:
        return [], entries
    state.row[MARK_COLUMN] = state.marks
    return [state.row, *state.extra], entries


@dataclass(frozen=True)
class AnomalyVariant:
    """A corrupted copy of a reference set: rows in reference order, and the ledger.

    The rows of one reference record follow each other: its delivered row (unless
    absent), then a redelivery, then a revision record.
    """

    name: str
    plan: AnomalyPlan
    seed: int
    reference_sha256: str
    rows: tuple[Mapping[str, Any], ...]
    ledger: tuple[AnomalyEntry, ...]

    def sha256(self) -> str:
        return rows_sha256(self.rows)

    def summary(self) -> dict[str, dict[str, int]]:
        """Applied and suppressed selections per profile."""
        counts = {profile.profile_id: {APPLIED: 0, SUPPRESSED: 0}
                  for profile in self.plan.profiles}
        for entry in self.ledger:
            counts[entry.profile_id][entry.status] += 1
        return counts

    def manifest(self) -> dict[str, object]:
        return {"variant": self.name, "plan_fingerprint": fingerprint(self.plan),
                "profiles": sorted(profile.profile_id for profile in self.plan.profiles),
                "rows": len(self.rows), "variant_sha256": self.sha256(),
                "summary": self.summary()}


def generate_variant(reference: ReferenceSet, plan: AnomalyPlan, source: CounterRandomSource,
                     *, name: str = COMBINED) -> AnomalyVariant:
    """Apply every profile of ``plan`` to a copy of ``reference``."""
    context = _Context.of(reference)
    rows: list[Mapping[str, Any]] = []
    ledger: list[AnomalyEntry] = []
    for record in reference.records:
        chosen = [profile for profile in plan.profiles
                  if is_selected(source, profile, record, context)]
        out, entries = _apply_record(source, record, chosen, context)
        rows.extend(out)
        ledger.extend(entries)
    return AnomalyVariant(name, plan, source.root_seed, reference.sha256(), tuple(rows),
                          tuple(ledger))


def profile_variants(reference: ReferenceSet, plan: AnomalyPlan, source: CounterRandomSource
                     ) -> dict[str, AnomalyVariant]:
    """One variant per profile, each applied alone, named by the profile id."""
    return {profile.profile_id: generate_variant(reference, plan.only(profile.profile_id),
                                                 source, name=profile.profile_id)
            for profile in plan.profiles}


def anomaly_manifest(reference: ReferenceSet, plan: AnomalyPlan, seed: int,
                     variants: Mapping[str, AnomalyVariant]) -> dict[str, object]:
    """The manifest fragment: plan, its fingerprint, the reference digest, the variants."""
    return {"seed": seed, "plan": plan.describe(), "plan_fingerprint": fingerprint(plan),
            "reference_sha256": reference.sha256(),
            "variants": [variants[name].manifest() for name in sorted(variants)]}


def config_variants(config: FleetDatasetConfig, reference: ReferenceSet
                    ) -> dict[str, AnomalyVariant]:
    """The per-profile and combined variants of ``config.anomalies``, from its seed."""
    plan, source = plan_from_config(config), CounterRandomSource(config.seed)
    return {**profile_variants(reference, plan, source),
            COMBINED: generate_variant(reference, plan, source)}
