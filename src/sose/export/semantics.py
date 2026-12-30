"""Semantic bindings of the canonical export columns (#753, dataset bindings v1).

The export manifest says what each column *is* (type, role, source); this
registry says what each column *means* to a downstream catalog: a stable
semantic identifier, a value kind and a fidelity. It never restates a type,
role or nullability: those are read from the export manifest, and
``value_kind`` and ``fidelity`` are checked against them (``compatible``).

Fidelity:

- ``exact``: the column holds the named quantity, copied or derived by its
  declared rule. Never allowed on a ``projected`` column.
- ``assumed``: the value rests on a stated modelling assumption (``note``).
- ``proxy``: a nearby quantity standing in for the named one (``note``).
- ``missing``: the column exists but SOSE does not persist the value; every
  row holds null (``note``).

Gaps with no column at all are listed in ``GAPS``. Metric formulas stay in the
downstream catalog: nothing here computes or names a metric.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import posting_semantics
from .schema import ExportContractError

FIDELITIES = frozenset({"exact", "assumed", "proxy", "missing"})
# The column types a value kind may be stored as.
VALUE_KINDS = {
    "identifier": frozenset({"string"}),
    "category": frozenset({"string"}),
    "text": frozenset({"string"}),
    "timestamp": frozenset({"timestamp"}),
    "count": frozenset({"integer"}),
    "ordinal": frozenset({"integer"}),
    "quantity": frozenset({"integer", "number"}),
    # An amount of money in integer minor units; its currency is another column (#1033).
    "money_minor": frozenset({"integer"}),
    "flag": frozenset({"boolean"}),
    "document": frozenset({"json"}),
}
# Value kind of an entity attribute column, which the domain types but does not classify.
ATTRIBUTE_VALUE_KINDS = {"string": "text", "integer": "quantity", "number": "quantity",
                         "boolean": "flag", "timestamp": "timestamp", "json": "document"}
ATTRIBUTE_SEMANTIC_ID = "sose.entity.attribute"
TIME_BASIS = "sose_logical_time"
TRACKING = "#838"


@dataclass(frozen=True, slots=True)
class ColumnSemantics:
    semantic_id: str
    value_kind: str
    meaning: str
    fidelity: str = "exact"
    note: str | None = None

    def __post_init__(self) -> None:
        if self.value_kind not in VALUE_KINDS or self.fidelity not in FIDELITIES:
            raise ExportContractError(f"{self.semantic_id}: unknown value kind or fidelity")
        if self.fidelity != "exact" and not self.note:
            raise ExportContractError(f"{self.semantic_id}: a {self.fidelity} binding needs a note")


@dataclass(frozen=True, slots=True)
class KindSemantics:
    """What one row of a dataset kind describes, and the meaning of its canonical columns."""

    describes: str
    grain: str
    columns: dict[str, ColumnSemantics]
    # Entity datasets also carry one domain attribute column per exported attribute.
    attribute_columns: bool = False
    absent_when: str = ""


@dataclass(frozen=True, slots=True)
class Gap:
    """A quantity a consumer may expect that the export has no column for."""

    semantic_id: str
    kind: str
    reason: str
    proxy_column: str | None = None
    proxy_note: str | None = None

    def to_dict(self) -> dict:
        return {"semantic_id": self.semantic_id, "kind": self.kind, "fidelity": "missing",
                "reason": self.reason, "proxy_column": self.proxy_column,
                "proxy_note": self.proxy_note, "tracking": TRACKING}


def _s(semantic_id: str, value_kind: str, meaning: str, **extra) -> ColumnSemantics:
    return ColumnSemantics(semantic_id, value_kind, meaning, **extra)


_RUN = _s("sose.run.id", "identifier", "Identity of the run (store namespace, job, domain).")
_BATCH = _s("sose.export.batch_id", "identifier",
            "Identity of this dataset at this cut; export metadata, never a business fact.")
_ENTITY_ID = _s("sose.entity.id", "identifier", "Deterministic identity of the domain entity.")
_SELECTED = "the entity.state_transition event into the state"

_ENTITY = KindSemantics(
    describes="entity",
    grain="one row per entity of the type that the run transitioned, as committed at the cut",
    attribute_columns=True,
    absent_when="the run has no entity.state_transition event of the type",
    columns={
        "run_id": _RUN, "batch_id": _BATCH, "entity_id": _ENTITY_ID,
        "state": _s("sose.entity.current_state", "category", "Lifecycle state at the cut."),
        "version": _s("sose.entity.version", "ordinal",
                      "Committed revision counter of the entity at the cut."),
        "created_at": _s("sose.entity.created_at", "timestamp",
                         "Logical time the entity was created."),
        "updated_at": _s("sose.entity.updated_at", "timestamp",
                         "Logical time of the entity's last committed change at or before the cut."),
    },
)
_STATE_ENTRY = KindSemantics(
    describes="state_entry",
    grain="one row per entry of an entity into a state (re-entries are separate rows); "
          "the initial state has no row",
    absent_when="the run has no entity.state_transition event of the type",
    columns={
        "run_id": _RUN, "batch_id": _BATCH, "entity_id": _ENTITY_ID,
        "state": _s("sose.state_entry.state", "category", "State the entity entered."),
        "entry_ordinal": _s("sose.state_entry.ordinal", "ordinal",
                            "1 for the first entry of the entity into the state, 2 for the next."),
        "entered_at": _s("sose.state_entry.entered_at", "timestamp",
                         f"Logical time of {_SELECTED}."),
        "entered_tick": _s("sose.state_entry.entered_tick", "ordinal",
                           f"Tick of {_SELECTED}."),
        "from_state": _s("sose.state_entry.from_state", "category",
                         "State the entity left by this entry."),
        "trigger": _s("sose.state_entry.trigger", "category",
                      "StateChart trigger that caused the entry."),
        "source_event_id": _s("sose.event.id", "identifier", f"event_id of {_SELECTED}."),
    },
)
_RESOURCE = KindSemantics(
    describes="resource_request",
    grain="one row per request of the run on the resource's durable queue at the cut: "
          "waiting (a demand) or occupying (a reservation); released reservations have no row",
    absent_when="the run has no owner-stamped waiting or occupying request on any resource "
                "at the cut (a standalone job stamps no owner on its queue)",
    columns={
        "run_id": _RUN, "batch_id": _BATCH,
        "reservation_id": _s("sose.resource.reservation_id", "identifier",
                             "Reservation identity; for a waiting request, the id its grant "
                             "will carry."),
        "request_id": _s("sose.resource.request_id", "identifier", "Identity of the request."),
        "owner_id": _s("sose.run.owner_id", "identifier", "Owner of the request: the run's job."),
        "sequence": _s("sose.resource.request_sequence", "ordinal",
                       "Order number given when the request was made: one more than the "
                       "highest outstanding request of the store; it orders requests and is "
                       "not a time."),
        "capacity": _s("sose.resource.capacity", "quantity",
                       "Capacity of the resource definition.",
                       note="store-wide capacity shared with every owner, not this run's share"),
        "priority": _s("sose.resource.request_priority", "ordinal",
                       "Queue priority of a waiting request.",
                       note="null once granted: the reservation does not keep it; "
                            "resource_occupancy keeps it for a granted request"),
        "requested_at": _s("sose.resource.requested_at", "timestamp",
                           "Logical time a waiting request was made.",
                           note="null once granted: the reservation does not keep it; "
                                "resource_occupancy keeps it for a granted request"),
        "acquired_at": _s("sose.resource.granted_at", "timestamp",
                          "Logical time the request was granted; null while waiting."),
        "release_requested_at": _s(
            "sose.resource.release_requested_at", "timestamp",
            "Logical time a release was requested.",
            note="a release intent only, never the effective release"),
        "phase": _s("sose.resource.request_phase", "category",
                    "'waiting' (demand) or 'occupying' (reservation) at the cut."),
        "interval_start": _s(
            "sose.resource.occupancy_start", "timestamp", "Start of occupancy of the resource.",
            fidelity="assumed",
            note="assumes occupancy starts at the grant: the value is acquired_at; no separate "
                 "start-of-service record exists"),
        "interval_end": _s(
            "sose.resource.occupancy_end", "timestamp", "Effective release of the resource.",
            fidelity="missing",
            note="not in this dataset: the queue deletes a reservation on release, so every "
                 "row holds null; resource_occupancy.released_at has the effective release"),
    },
)
_GRANT = "the request when it was granted"
_OCCUPANCY = KindSemantics(
    describes="resource_grant",
    grain="one row per granted request of the run on the resource's durable queue, still "
          "occupying at the cut or released; waiting requests have no row",
    absent_when="the run has no owner-stamped grant on any resource (a standalone job stamps "
                "no owner on its queue, so it records no occupancy)",
    columns={
        "run_id": _RUN, "batch_id": _BATCH,
        "occupancy_id": _s("sose.resource.occupancy_id", "identifier",
                           "Identity of the grant: its reservation and grant ordinal."),
        "reservation_id": _s("sose.resource.reservation_id", "identifier",
                             "Identity of the reservation the grant created; a request id "
                             "requested again after its release reuses it."),
        "grant_ordinal": _s("sose.resource.grant_ordinal", "ordinal",
                            "1 for the first grant of the reservation identity, 2 for the "
                            "next one after a release."),
        "request_id": _s("sose.resource.request_id", "identifier", "Identity of the request."),
        "owner_id": _s("sose.run.owner_id", "identifier", "Owner of the request: the run's job."),
        "sequence": _s("sose.resource.request_sequence", "ordinal",
                       "Order number given when the request was made; it orders requests and "
                       "is not a time."),
        "capacity": _s("sose.resource.capacity", "quantity",
                       "Capacity of the resource definition.",
                       note="store-wide capacity shared with every owner, not this run's share"),
        "priority": _s("sose.resource.request_priority", "ordinal",
                       f"Queue priority of {_GRANT}.",
                       note="null only for a grant recorded before the occupancy history existed"),
        "requested_at": _s("sose.resource.requested_at", "timestamp",
                           "Logical time the request was made; the wait is "
                           "[requested_at, acquired_at).",
                           note="null only for a grant recorded before the occupancy history "
                                "existed"),
        "acquired_at": _s("sose.resource.granted_at", "timestamp",
                          "Logical time the request was granted."),
        "released_at": _s(
            "sose.resource.released_at", "timestamp",
            "Logical time of the effective release; null while the reservation is held.",
            fidelity="assumed",
            note="the release is recorded at the logical time of its release intent: a live "
                 "release commits at that time, and a release that restart recovery finishes "
                 "keeps it, so a crash never moves it"),
        "phase": _s("sose.resource.grant_phase", "category",
                    "'occupying' (held at the cut) or 'released'."),
        "interval_start": _s(
            "sose.resource.occupancy_start", "timestamp", "Start of occupancy of the resource.",
            fidelity="assumed",
            note="assumes occupancy starts at the grant: the value is acquired_at; no separate "
                 "start-of-service record exists"),
        "interval_end": _s(
            "sose.resource.occupancy_end", "timestamp", "Effective release of the resource.",
            fidelity="assumed",
            note="the value is released_at, with its assumption; null while held at the cut"),
    },
)
_PREEMPTIVE = "the preemptive grant"
_PREEMPTION = KindSemantics(
    describes="preemptive_resource_grant",
    grain="one row per granted request of the run on a preemptive resource, occupying at the "
          "cut, released, or preempted; waiting requests have no row",
    absent_when="the run has no owner-stamped grant on any preemptive resource",
    columns={
        "run_id": _RUN, "batch_id": _BATCH,
        "occupancy_id": _s("sose.resource.preemptive_occupancy_id", "identifier",
                           "Identity of the grant: its reservation and grant ordinal."),
        "reservation_id": _s("sose.resource.reservation_id", "identifier",
                             "Identity of the reservation; a request requested again after a "
                             "preemption or release reuses it."),
        "grant_ordinal": _s("sose.resource.grant_ordinal", "ordinal",
                            "1 for the first grant of the reservation identity, then 2, 3..."),
        "request_id": _s("sose.resource.request_id", "identifier", "Identity of the request."),
        "owner_id": _s("sose.run.owner_id", "identifier", "Owner of the request: the run's job."),
        "sequence": _s("sose.resource.request_sequence", "ordinal",
                       "Order number given when the request was made; not a time."),
        "capacity": _s("sose.resource.capacity", "quantity",
                       "Capacity of the preemptive resource definition.",
                       note="store-wide capacity shared with every owner, not this run's share"),
        "priority": _s("sose.resource.request_priority", "ordinal",
                       f"Queue priority of {_PREEMPTIVE}; lower values win."),
        "preempt": _s("sose.resource.request_may_preempt", "flag",
                      "Whether the request was allowed to preempt a lower-priority holder."),
        "requested_at": _s("sose.resource.requested_at", "timestamp",
                           "Logical time the request was made; the wait is "
                           "[requested_at, acquired_at)."),
        "acquired_at": _s("sose.resource.granted_at", "timestamp",
                          "Logical time the request was granted; for a resumed request, the "
                          "resume time."),
        "ended_at": _s("sose.resource.grant_ended_at", "timestamp",
                       "Logical time the grant ended, by release or preemption; null while "
                       "held.", fidelity="assumed",
                       note="a release is recorded at its release intent's logical time; a "
                            "preemption at the preemption result's preempted_at"),
        "end_reason": _s("sose.resource.grant_end_reason", "category",
                         "'released' or 'preempted'; null while held."),
        "preemption_result_id": _s("sose.resource.preemption_result_id", "identifier",
                                   "The preemption that ended the grant; null otherwise."),
        "preempted_by_request_id": _s(
            "sose.resource.preempting_request_id", "identifier",
            "The request that preempted the grant, when it belongs to the run's owner.",
            note="null when another owner preempted the grant: other owners are never named"),
        "preempted_by_other_owner": _s("sose.resource.preempted_by_other_owner", "flag",
                                       "Whether another owner's request preempted the grant."),
        "resumes_occupancy_id": _s("sose.resource.resumed_occupancy_id", "identifier",
                                   "The preempted grant this grant resumes, if any."),
        "phase": _s("sose.resource.grant_phase", "category",
                    "'occupying' (held at the cut), 'released' or 'preempted'."),
        "interval_start": _s(
            "sose.resource.occupancy_start", "timestamp", "Start of occupancy of the resource.",
            fidelity="assumed", note="the value is acquired_at"),
        "interval_end": _s(
            "sose.resource.occupancy_end", "timestamp",
            "End of occupancy: the effective release or the preemption.",
            fidelity="assumed", note="the value is ended_at, with its assumption"),
    },
)
_TRIGGER = "the completed job trigger"
_JOB_TRIGGER = KindSemantics(
    describes="job_trigger",
    grain="one row per completed job trigger of the run; present, possibly empty, at every cut",
    columns={
        "run_id": _RUN, "batch_id": _BATCH,
        "trigger_id": _s("sose.job.trigger_id", "identifier", "Identity of the trigger."),
        "requested_ticks": _s("sose.job.requested_ticks", "count",
                              "Number of ticks the trigger asked for."),
        "start_tick": _s("sose.job.start_tick", "ordinal", f"First tick run by {_TRIGGER}."),
        "end_tick": _s("sose.job.end_tick", "ordinal",
                       f"Job next_tick after {_TRIGGER} (exclusive end)."),
        "config_revision": _s("sose.job.config_revision", "ordinal",
                              f"Configuration revision at the end of {_TRIGGER}."),
        "logical_time": _s("sose.job.completed_logical_time", "timestamp",
                           f"Job logical clock at the end of {_TRIGGER}."),
        "run_count": _s("sose.job.run_count", "count",
                        f"Job run counter at the end of {_TRIGGER}."),
    },
)
_POSTING_ENTRY = KindSemantics(
    describes=posting_semantics.DESCRIBES, grain=posting_semantics.GRAIN,
    absent_when=posting_semantics.ABSENT_WHEN,
    columns={"run_id": _RUN, "batch_id": _BATCH,
             **{name: _s(*binding) for name, binding in posting_semantics.COLUMNS.items()}},
)

# The currency column of each money_minor column, by (kind, column).
CURRENCY_COLUMNS: dict[tuple[str, str], str] = {
    ("posting_entry", column): currency
    for column, currency in posting_semantics.CURRENCY_COLUMNS.items()
}
MINOR_UNIT_EXPONENT = "ISO 4217 minor unit of the currency column's code"

# Semantics per (kind, schema major). A new major needs its own entry.
SEMANTICS: dict[tuple[str, int], KindSemantics] = {
    ("entity", 1): _ENTITY,
    ("state_entry", 1): _STATE_ENTRY,
    ("resource_interval", 1): _RESOURCE,
    ("resource_occupancy", 1): _OCCUPANCY,
    ("resource_preemption", 1): _PREEMPTION,
    ("job_trigger", 1): _JOB_TRIGGER,
    ("posting_entry", 1): _POSTING_ENTRY,
}

GAPS: tuple[Gap, ...] = (
    Gap("sose.state_entry.initial_entered_at", "state_entry",
        "the initial state has no transition event, so it has no state_entry row",
        proxy_column="entity.created_at",
        proxy_note="the entity is created in its initial state; created_at is the creation "
                   "time, not an observed state entry"),
    Gap("sose.state_entry.exited_at", "state_entry",
        "the exit time of a state is not exported; it is not a column of any dataset"),
    Gap("sose.job.trigger_scheduled_at", "job_trigger",
        "the scheduled or wall-clock time of a trigger is not persisted",
        proxy_column="job_trigger.logical_time",
        proxy_note="logical clock at the end of the trigger, never a wall-clock or scheduled "
                   "time"),
    Gap("sose.job.failed_trigger", "job_trigger",
        "failed or still active triggers, and ticks run outside a trigger, have no record"),
)


def kind_semantics(kind: str, schema_major: int) -> KindSemantics:
    try:
        return SEMANTICS[(kind, schema_major)]
    except KeyError:
        raise ExportContractError(
            f"no semantic bindings for dataset kind {kind!r} schema major {schema_major}"
        ) from None


def compatible(column_type: str, role: str, nullable: bool, semantics: ColumnSemantics) -> str | None:
    """Why a column cannot carry ``semantics``, or ``None`` when it can."""
    if column_type not in VALUE_KINDS[semantics.value_kind]:
        return f"a {semantics.value_kind} is never a {column_type} column"
    if role == "projected" and semantics.fidelity == "exact":
        return "a projected column cannot be bound as exact"
    if semantics.fidelity == "missing" and not nullable:
        return "a missing value needs a nullable column"
    return None
