"""Integrated Fleet scenarios and causality (#769), on memory.

The integration tests run every scenario on every adapter, with replay, restart and
crashes; these check what each scenario means, the reaction rules and their guards,
and that ``check_history`` detects every rule it states.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.examples.fleet_management import causality
from sose.examples.fleet_management.assignment import ASSIGNMENT_TYPE, assignments
from sose.examples.fleet_management.causality import (
    REACTION_EVENT,
    FleetCausalityError,
    effects_of,
    provenance,
    reactions,
    records_of,
)
from sose.examples.fleet_management.history_checks import Violation, check_history
from sose.examples.fleet_management.maintenance import windows
from sose.examples.fleet_management.maintenance_lifecycle import raise_work_order
from sose.examples.fleet_management.scenario_catalog import (
    BREAKDOWN,
    LATE_TRANSACTIONS,
    REGULAR_OPERATION,
    SCENARIOS,
    SCHEDULED_MAINTENANCE,
    VEHICLE_TRANSFER,
)
from sose.examples.fleet_management.scenarios import (
    FleetScenario,
    FleetScenarioError,
    ScenarioRun,
    step,
)
from sose.examples.fleet_management.statecharts import (
    CLEAR_FAULT_WEIGHT,
    REQUEST_MAINTENANCE_WEIGHT,
)
from sose.examples.fleet_management.transaction_ingest import RECORDED_EVENTS
from sose.examples.fleet_management.transactions import (
    FUEL_TRANSACTION_TYPE,
    TOLL_TRANSACTION_TYPE,
    correlate_assignment,
    correlate_trip,
    history_of,
    transactions,
)
from sose.examples.fleet_management.trip import FleetTripError
from sose.examples.fleet_management.trip_lifecycle import plan_trip, start_trip
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import FaultInjector, InjectedCrash

TRANSITION = "entity.state_transition"
DOCS = Path(__file__).resolve().parents[5] / "docs/examples/fleet-management"


def _run(scenario: FleetScenario, until: int | None = None) -> ScenarioRun:
    run = ScenarioRun(MemoryPersistence(), scenario)
    steps = scenario.steps if until is None else tuple(
        item for item in scenario.steps if item.tick <= until)
    return run.run(steps)


def _transition(run: ScenarioRun, entity_id: str, trigger: str) -> DomainEvent:
    return next(e for e in run.persistence.events() if e.name == TRANSITION
                and e.entity_id == entity_id and e.payload["trigger"] == trigger)


def _recorded(run: ScenarioRun, record) -> DomainEvent:
    return next(e for e in run.persistence.events()
                if e.name == RECORDED_EVENTS[record.entity_type] and e.entity_id == record.id)


def _event(event_id: str, name: str, entity_id: str, at, **fields) -> DomainEvent:
    return DomainEvent(event_id, name, "fleet_vehicle", entity_id, at, owner_id="test", **fields)


def _names(chain) -> list[str]:
    return [e.payload.get("reaction") or e.payload.get("trigger") or e.name for e in chain]


# --- the catalog -----------------------------------------------------------------------


def test_the_catalog_has_one_normal_and_four_alternative_scenarios() -> None:
    kinds = [scenario.kind for scenario in SCENARIOS.values()]
    assert kinds.count("normal") == 1 and kinds.count("alternative") == 4
    assert set(SCENARIOS) == {"regular_operation", "scheduled_maintenance", "breakdown",
                              "vehicle_transfer", "late_transactions"}
    for scenario in SCENARIOS.values():
        assert len(scenario.vehicle_triggers) == 2 and scenario.summary
    assert step(3, "advance", vehicle=0, trip=1, decision=2).kwargs == {
        "vehicle": 0, "trip": 1, "decision": 2}


@pytest.mark.parametrize(("change", "message"), [
    ({"kind": "rare"}, "kind"),
    ({"steps": (step(2, "reconcile"), step(1, "reconcile"))}, "tick order"),
    ({"steps": (step(-1, "reconcile"),)}, "tick order"),
    ({"steps": (step(0, "teleport"),)}, "unknown actions"),
])
def test_a_malformed_scenario_is_refused(change, message) -> None:
    fields = {"name": "x", "kind": "normal", "seed": 0, "summary": "s", "steps": (),
              "vehicle_triggers": ((), ()), **change}
    with pytest.raises(FleetScenarioError, match=message):
        FleetScenario(**fields)


def test_a_step_before_the_engine_clock_is_refused() -> None:
    run = ScenarioRun(MemoryPersistence(), REGULAR_OPERATION).run((step(4, "reconcile"),))
    with pytest.raises(FleetScenarioError, match="after tick 4"):
        run.run((step(3, "reconcile"),))


# --- what each scenario means ----------------------------------------------------------


def test_regular_operation_completes_every_trip_and_correlates_the_transactions() -> None:
    run = _run(REGULAR_OPERATION)
    store = run.persistence
    assert check_history(store, run.tenant) == ()
    assert {run.trip(0, 0).state, run.trip(0, 1).state, run.trip(1, 0).state} == {"completed"}
    assert [item.state for item in assignments(store, run.tenant)] == ["ended", "ended"]
    assert reactions(store) == ()

    (fuel,) = transactions(store, run.tenant, FUEL_TRANSACTION_TYPE)
    (toll,) = transactions(store, run.tenant, TOLL_TRANSACTION_TYPE)
    for record, trip in ((fuel, run.trip(0, 0)), (toll, run.trip(0, 1))):
        assert correlate_trip(store, record).trip == trip
        event = _recorded(run, record)
        cause = store.events()[[e.event_id for e in store.events()].index(event.causation_id)]
        assert (cause.entity_id, cause.correlation_id) == (trip.id, trip.id)
        assert event.correlation_id == record.id
        assert cause.occurred_at <= record.occurred_at < record.reported_at <= event.occurred_at


def test_scheduled_maintenance_keeps_trips_out_of_the_window() -> None:
    run = _run(SCHEDULED_MAINTENANCE, until=5)
    planned = plan_trip(run.engine, run.assignment(0), ordinal=1, origin="O", destination="D")
    before = (len(run.persistence.entities()), len(run.persistence.events()))
    with pytest.raises(FleetTripError, match="FLEET-X3, FLEET-X4"):
        start_trip(run.engine, planned)                   # out of service
    assert (len(run.persistence.entities()), len(run.persistence.events())) == before

    run = _run(SCHEDULED_MAINTENANCE)
    assert check_history(run.persistence, run.tenant) == ()
    (window,) = windows(run.persistence, run.vehicle(0))
    link = run.maintenance(0, 0)
    assert (window.start, window.end, window.work_order_ids) == (
        run.instant(5), run.instant(9), (link.work_order_id,))
    assert link.reason == "scheduled"
    (returned,) = reactions(run.persistence)
    assert _names(provenance(run.persistence, returned)) == ["complete"]
    assert run.trip(0, 1).departed_at == run.instant(10)


def test_a_breakdown_is_reported_triaged_repaired_and_traced_to_the_aborted_trip() -> None:
    run = _run(BREAKDOWN)
    store = run.persistence
    assert check_history(store, run.tenant) == ()
    broken = run.trip(0, 0)
    assert broken.state == "aborted" and len(broken.interruptions) == 1

    recorded = reactions(store)
    assert [(e.payload["reaction"], e.tick) for e in recorded] == [
        (causality.BREAKDOWN, 4), (causality.FAULT_TRIAGE, 5),
        (causality.FAULT_MAINTENANCE, 6), (causality.RETURN_TO_SERVICE, 10)]
    triage = recorded[1]
    assert triage.payload["decision"] == "request_maintenance"
    assert triage.payload["probability"] == pytest.approx(
        REQUEST_MAINTENANCE_WEIGHT / (REQUEST_MAINTENANCE_WEIGHT + CLEAR_FAULT_WEIGHT))
    link = run.maintenance(0, 0)
    assert (link.reason, link.window) == ("fault", 0)
    assert records_of(recorded[2]) == (("fleet_maintenance", link.id),)
    assert effects_of(recorded[2]) == ()

    fault = _transition(run, run.vehicles[0], "request_maintenance")
    assert _names(provenance(store, fault)) == [
        causality.FAULT_TRIAGE, "report_fault", causality.BREAKDOWN, "abort"]
    assert fault.correlation_id == broken.id              # the breakdown joins the trip
    back = _transition(run, run.vehicles[0], "maintenance_completed")
    assert _names(provenance(store, back)) == [causality.RETURN_TO_SERVICE, "complete"]
    assert back.payload["to_state"] == "assigned"         # its assignment stayed open
    assert run.trip(0, 1).state == "completed"


def test_a_transfer_hands_the_driver_over_while_the_vehicle_is_maintained() -> None:
    run = _run(VEHICLE_TRANSFER)
    store = run.persistence
    assert check_history(store, run.tenant) == ()
    first, second = run.assignment(0), run.assignment(1)
    assert second.transferred_from == first.id
    assert first.valid_to == second.valid_from == run.instant(6)
    assert (first.driver_id, second.vehicle_id) == (run.drivers[0], run.vehicles[1])
    assert run.trip(1, 0).assignment_id == second.id
    assert (run.vehicle(0).state, run.vehicle(1).state) == ("available", "available")

    activated = _transition(run, second.id, "activate")
    assert _names(provenance(store, activated)) == [causality.TRANSFER, "schedule_maintenance"]
    (transfer, _) = reactions(store)
    assert records_of(transfer) == ((ASSIGNMENT_TYPE, second.id),)


def test_late_transactions_change_nothing_and_correlate_by_their_own_instants() -> None:
    run = _run(LATE_TRANSACTIONS, until=5)
    store = run.persistence
    before = sorted((e.entity_type, e.id, e.state, e.version, e.attributes)
                    for e in store.entities())
    run.run(tuple(item for item in LATE_TRANSACTIONS.steps if item.tick > 5))
    after = sorted((e.entity_type, e.id, e.state, e.version, e.attributes)
                   for e in store.entities() if not e.entity_type.endswith("_transaction"))
    assert after == before
    assert check_history(store, run.tenant) == ()

    trip, assignment = run.trip(0, 0), run.assignment(0)
    by_reference = {record.external_id: record for entity_type in (
        FUEL_TRANSACTION_TYPE, TOLL_TRANSACTION_TYPE)
        for record in transactions(store, run.tenant, entity_type)}
    fuel, correction = by_reference["F-1"], by_reference["F-2"]
    outside, late = by_reference["T-1"], by_reference["T-2"]
    assert assignment.state == "ended" and assignment.valid_to < fuel.ingested_at
    assert late.ingested_at - trip.arrived_at > timedelta(hours=20)
    for record in (fuel, late):
        assert correlate_trip(store, record).trip == trip
        assert [fact.assignment_id for fact in correlate_assignment(store, record)] == [
            assignment.id]
    assert correlate_trip(store, outside).status == "no_trip"
    assert _recorded(run, outside).causation_id is None       # no trip caused it
    assert provenance(store, _recorded(run, outside)) == ()
    assert _names(provenance(store, _recorded(run, correction))) == [
        RECORDED_EVENTS[FUEL_TRANSACTION_TYPE], "start"]
    assert _recorded(run, correction).causation_id == _recorded(run, fuel).event_id
    assert history_of(store, fuel).status == "corrected"


# --- reaction guards ---------------------------------------------------------------------


def test_reactions_without_their_cause_do_nothing() -> None:
    run = _run(REGULAR_OPERATION)
    vehicle = run.vehicle(0)
    for rule in (causality.triage_fault, causality.maintain_after_fault,
                 causality.return_to_service):
        assert rule(run.engine, vehicle) is None
    assert causality.react_to_breakdown(run.engine, run.trip(0, 0)) is None
    with pytest.raises(FleetCausalityError, match="not recorded"):
        causality.triage_fault(run.engine, Entity(id="nope", entity_type="fleet_vehicle"))
    assert provenance(run.persistence, _transition(run, run.vehicles[0], "assign")) == ()


def test_a_reaction_waits_for_a_later_instant_than_its_cause() -> None:
    run = _run(BREAKDOWN, until=3)                    # aborted at tick 3
    assert causality.reconcile_fleet(run.engine, run.tenant) == ()
    run = _run(BREAKDOWN, until=9)                    # MRO completed at tick 9
    assert causality.return_to_service(run.engine, run.vehicle(0)) is None
    run.run((step(10, "reconcile"),))
    assert run.vehicle(0).state == "assigned"


def test_a_breakdown_waits_until_the_trip_released_the_vehicle() -> None:
    run = ScenarioRun(MemoryPersistence(), BREAKDOWN)
    faults = FaultInjector()
    run.engine._save_entity = faults.before("save-entity", run.engine._save_entity)
    faults.arm("save-entity", occurrence=7)           # the vehicle ``arrive`` after the abort
    with pytest.raises(InjectedCrash):
        run.run(tuple(item for item in BREAKDOWN.steps if item.tick <= 3))
    assert (run.trip(0, 0).state, run.vehicle(0).state) == ("aborted", "in_operation")
    run.run((step(4, "reconcile"),))
    assert reactions(run.persistence) == ()           # nothing until the vehicle arrived
    assert run.vehicle(0).state == "in_operation"

    ScenarioRun(run.persistence, BREAKDOWN).run()     # the whole script, again
    reference = _run(BREAKDOWN).persistence
    assert [e.event_id for e in run.persistence.events()] == [
        e.event_id for e in reference.events()]


def test_fault_maintenance_only_follows_a_triage_and_never_doubles_a_link() -> None:
    run = _run(SCHEDULED_MAINTENANCE, until=6)
    assert causality.maintain_after_fault(run.engine, run.vehicle(0)) is None   # scheduled

    run = _run(BREAKDOWN, until=5)                    # triaged to the workshop at tick 5
    run.clock.advance()
    link = raise_work_order(run.engine, run.vehicle(0), ordinal=0, reason="fault")
    assert causality.maintain_after_fault(run.engine, run.vehicle(0)) is None   # linked
    assert causality.return_to_service(run.engine, run.vehicle(0)) is None      # not done
    assert [e.payload["reaction"] for e in reactions(run.persistence)] == [
        causality.BREAKDOWN, causality.FAULT_TRIAGE]
    assert link.reason == "fault"


@pytest.mark.parametrize(("ordinal", "vehicle", "until", "message"), [
    (0, 1, 4, "not under maintenance"),               # vehicle 0 still in service
    (0, 0, 5, "not under maintenance"),               # the same vehicle; same instant
    (0, 1, 5, "not under maintenance"),               # the entry is not earlier yet
    (7, 1, 6, "not recorded"),
])
def test_a_transfer_needs_a_vehicle_already_in_the_workshop(ordinal, vehicle, until,
                                                            message) -> None:
    run = _run(VEHICLE_TRANSFER, until=until - 1)
    run.clock.advance(until - run.clock.tick)
    target = Entity(id=f"{ordinal}", entity_type=ASSIGNMENT_TYPE) if ordinal == 7 else (
        run.assignment(ordinal))
    with pytest.raises(FleetCausalityError, match=message):
        causality.transfer_on_maintenance(run.engine, target, vehicle_id=run.vehicles[vehicle],
                                          ordinal=1)


def test_provenance_stops_at_a_cycle() -> None:
    store = MemoryPersistence()
    run = _run(REGULAR_OPERATION)
    at = run.start
    first = _event("e1", "x", "v", at, causation_id="e2")
    second = _event("e2", "x", "v", at, causation_id="e1")
    with store.transaction() as uow:
        uow.append_event(first)
        uow.append_event(second)
    assert provenance(store, first) == (second, first)


# --- check_history detects every rule ----------------------------------------------------


def _save(run: ScenarioRun, entity: Entity, **attributes) -> None:
    with run.persistence.transaction() as uow:
        uow.save_entity(replace(entity, attributes={**entity.attributes, **attributes}))


def _append(run: ScenarioRun, *events: DomainEvent) -> None:
    with run.persistence.transaction() as uow:
        for event in events:
            uow.append_event(event)


def _rules(run: ScenarioRun) -> set[str]:
    found = check_history(run.persistence, run.tenant)
    assert all(isinstance(item, Violation) and item.subject and item.detail for item in found)
    return {item.rule for item in found}


def _broken_interval(run):
    _save(run, run.assignment(1), valid_to=run.assignment(1).attributes["valid_from"])


def _overlapping_assignment(run):
    extra = replace(run.assignment(0), id="extra", attributes={
        **run.assignment(0).attributes, "driver_id": run.drivers[1], "valid_to": None})
    _save(run, replace(extra, state="active"))


def _foreign_trip(run):
    _save(run, run.trip(0, 0), assignment_id=run.assignment(1).id)


def _trip_before_assignment(run):
    _save(run, run.assignment(1), valid_from=run.instant(3).isoformat())


def _trip_before_vehicle(run):
    with run.persistence.transaction() as uow:
        uow.save_entity(replace(run.vehicle(0), created_at=run.instant(3)))


def _overlapping_trips(run):
    _save(run, run.trip(0, 1), departed_at=run.trip(0, 0).attributes["departed_at"])


def _trip_in_a_window(run):
    vehicle = run.vehicles[0]
    _append(run,
            _event("w1", TRANSITION, vehicle, run.instant(1, 10),
                        payload={"trigger": "schedule_maintenance", "from_state": "assigned",
                                 "to_state": "under_maintenance"}),
            _event("w2", TRANSITION, vehicle, run.instant(1, 20),
                        payload={"trigger": "maintenance_completed",
                                 "from_state": "under_maintenance", "to_state": "assigned"}))


def _early_toll(run):
    (toll,) = transactions(run.persistence, run.tenant, TOLL_TRANSACTION_TYPE)
    _save(run, toll, posted_at=run.instant(0).isoformat())


def _cause_after_effect(run):
    first = run.persistence.events()[0]
    _append(run, _event("late", "x", "v", first.occurred_at - timedelta(1),
                             causation_id=first.event_id))


def _unfulfilled_reaction(run):
    vehicle = run.vehicle(0)
    _append(run,
            _event("r1", REACTION_EVENT, vehicle.id, run.instant(1),
                        payload={"effects": [["fleet_vehicle", vehicle.id, "report_fault"]],
                                 "records": [["fleet_maintenance", "missing"]]}),
            _event("r2", REACTION_EVENT, "elsewhere", run.instant(1),
                        payload={"effects": [["fleet_vehicle", "elsewhere", "x"]]}))


@pytest.mark.parametrize(("corrupt", "rules"), [
    (_broken_interval, {"FLEET-T1", "FLEET-T2"}),
    (_overlapping_assignment, {"FLEET-X1", "FLEET-X2"}),
    (_foreign_trip, {"FLEET-R4"}),
    (_trip_before_assignment, {"FLEET-T2"}),
    (_trip_before_vehicle, {"FLEET-T3"}),
    (_overlapping_trips, {"FLEET-X3"}),
    (_trip_in_a_window, {"FLEET-X4"}),
    (_early_toll, {"FLEET-T4"}),
    (_cause_after_effect, {"CAUSE-1"}),
    (_unfulfilled_reaction, {"CAUSE-2"}),
])
def test_check_history_detects_each_rule(corrupt, rules) -> None:
    run = _run(REGULAR_OPERATION)
    assert check_history(run.persistence, run.tenant) == ()
    corrupt(run)
    assert _rules(run) == rules



def test_the_document_lists_every_scenario_rule_and_path() -> None:
    text = (DOCS / "scenarios.md").read_text(encoding="utf-8")
    for scenario in SCENARIOS.values():
        row = next(line for line in text.splitlines() if line.startswith(f"| `{scenario.name}`"))
        cells = [cell.strip() for cell in row.split("|")[1:-1]]
        assert cells[1:3] == [scenario.kind, str(scenario.seed)]
        assert [cell.split(", ") if cell != "none" else [] for cell in cells[4:6]] == [
            list(triggers) for triggers in scenario.vehicle_triggers]
    for name in (*causality.REACTIONS, "FLEET-X4", "CAUSE-1", "CAUSE-2", "PREC-10"):
        assert name in text, name
    readme = (DOCS / "README.md").read_text(encoding="utf-8")
    assert "[scenarios.md](scenarios.md) | #769" in readme
