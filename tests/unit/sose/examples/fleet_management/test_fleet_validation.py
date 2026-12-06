"""#775: the Fleet batch validator, rule by rule, on hand-built two-tenant histories.

``Fleet`` writes a small valid history of two tenants straight into a store (a test
fixture, not a generator): tenant A has two vehicles, two assignments, three trips,
a maintenance window, a toll and a fuel purchase; tenant B one assignment and one
trip. Each invalid fixture changes one record and must fail with exactly the
diagnostic of the rule it breaks; boundary fixtures sit where a plausible wrong rule
(closed intervals, ingestion order) would give the other verdict.
"""

from __future__ import annotations

import random
import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.assignment import Interval
from sose.examples.fleet_management.causality import REACTION_EVENT, TRANSITION_EVENT
from sose.examples.fleet_management.diagnostics import (
    FLAGGED,
    TELEMETRY,
    UNRESOLVED,
    VIOLATION,
    Allowance,
    Diagnostic,
    classify,
)
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.telemetry import TelemetryObservation
from sose.examples.fleet_management.validation import (
    partitions,
    validate_partition,
    validate_store,
)
from sose.examples.fleet_management.validation_rules import REFERENCE_RULES
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence

CONFIG, POPULATION = fixture_population(0, tenants=2, fleets_per_tenant=1, vehicles_per_fleet=2,
                                        drivers_per_fleet=3)
T0 = CONFIG.start_at
A, B = (tenant.tenant.entity_id for tenant in POPULATION.tenants)
VA0, VA1 = (item.entity_id for item in POPULATION.tenants[0].vehicles)
DA0, DA1, DA2 = (item.entity_id for item in POPULATION.tenants[0].drivers)
VB0 = POPULATION.tenants[1].vehicles[0].entity_id
DB0 = POPULATION.tenants[1].drivers[0].entity_id
CURRENCY = {tenant.tenant.entity_id: dict(tenant.tenant.attributes)["currency"]
            for tenant in POPULATION.tenants}
MISSING = "00000000-0000-5000-8000-000000000000"
OWNER = "fleet-validation-test"


def h(hours: float):
    return T0 + timedelta(hours=hours)


def _iso(value):
    return None if value is None else value.isoformat()


class Fleet:
    """A store with the valid two-tenant history of the module docstring."""

    def __init__(self) -> None:
        self.store = MemoryPersistence()
        persist_population(self.store, POPULATION, T0)
        self.event_count = 0
        self.assignment(A, 0, VA0, DA0, h(1), h(10))
        self.assignment(A, 1, VA1, DA1, h(1), h(10))
        self.assignment(B, 0, VB0, DB0, h(1), None)
        self.trip(A, VA0, 0, identity.assignment_id(A, 0), h(2), h(4))
        # Ends exactly at the end of its assignment: inside the half-open interval.
        self.trip(A, VA0, 1, identity.assignment_id(A, 0), h(4), h(10))
        self.trip(A, VA1, 0, identity.assignment_id(A, 1), h(2), h(5))
        self.trip(B, VB0, 0, identity.assignment_id(B, 0), h(2), h(3))
        self.window(VA1, h(5), h(7))
        self.work_order = self.save(Entity(id="wo-1", entity_type="work_order", state="planned",
                                           created_at=h(5), updated_at=h(5)))
        self.maintenance(VA1, 0, "wo-1", window=0, at=h(5))
        self.toll(A, "T-1", VA0, h(3), h(5))
        self.fuel(A, "F-1", VA0, h(3), h(4))

    # --- writers ------------------------------------------------------------------

    def save(self, entity: Entity) -> Entity:
        with self.store.transaction() as uow:
            uow.save_entity(entity)
        return entity

    def event(self, name: str, entity_type: str, entity_id: str, at, *, payload=None,
              causation_id=None, correlation_id=None) -> DomainEvent:
        self.event_count += 1
        event = DomainEvent(event_id=f"ev-{self.event_count}", name=name,
                            entity_type=entity_type, entity_id=entity_id, occurred_at=at,
                            payload=payload or {}, causation_id=causation_id,
                            correlation_id=correlation_id, owner_id=OWNER)
        with self.store.transaction() as uow:
            uow.append_event(event)
        return event

    def assignment(self, tenant, ordinal, vehicle, driver, start, end, *, state=None,
                   recorded=None) -> Entity:
        state = state or ("active" if end is None else "ended")
        entity_id = identity.assignment_id(tenant, ordinal)
        # The transitions that rebuild the assignment's history (``assignment.history``).
        for to_state, at in (("active", start), ("ended", end))[:1 + (state == "ended")]:
            self.event(TRANSITION_EVENT, "fleet_assignment", entity_id, at,
                       payload={"to_state": to_state, "trigger": to_state})
        return self.save(Entity(
            id=identity.assignment_id(tenant, ordinal), entity_type="fleet_assignment",
            state=state, attributes={"tenant_id": tenant, "ordinal": ordinal,
                                     "vehicle_id": vehicle, "driver_id": driver,
                                     "valid_from": _iso(start), "valid_to": _iso(end)},
            created_at=recorded or start, updated_at=end or start))

    def trip(self, tenant, vehicle, ordinal, assignment, departed, arrived, *,
             interruptions=()) -> Entity:
        state = "in_progress" if arrived is None else "completed"
        return self.save(Entity(
            id=identity.trip_id(vehicle, ordinal), entity_type="fleet_trip", state=state,
            attributes={"tenant_id": tenant, "ordinal": ordinal, "vehicle_id": vehicle,
                        "assignment_id": assignment, "origin_label": "depot",
                        "destination_label": "site", "departed_at": _iso(departed),
                        "arrived_at": _iso(arrived),
                        "interruptions": [list(pair) for pair in interruptions]},
            created_at=departed, updated_at=arrived or departed))

    def window(self, vehicle, start, end) -> None:
        self.event(TRANSITION_EVENT, "fleet_vehicle", vehicle, start,
                   payload={"from_state": "assigned", "to_state": "under_maintenance",
                            "trigger": "schedule_maintenance"})
        self.event(TRANSITION_EVENT, "fleet_vehicle", vehicle, end,
                   payload={"from_state": "under_maintenance", "to_state": "assigned",
                            "trigger": "maintenance_completed"})

    def maintenance(self, vehicle, ordinal, work_order, *, window, at) -> Entity:
        return self.save(Entity(
            id=identity.maintenance_id(vehicle, ordinal), entity_type="fleet_maintenance",
            attributes={"tenant_id": A, "ordinal": ordinal, "vehicle_id": vehicle,
                        "work_order_id": work_order, "reason": "scheduled", "window": window},
            created_at=at, updated_at=at))

    def _transaction(self, entity_type, tenant, external_id, vehicle, occurred, reported,
                     attributes) -> Entity:
        recipe = (identity.toll_transaction_id if entity_type == "fleet_toll_transaction"
                  else identity.fuel_transaction_id)
        return self.save(Entity(
            id=recipe(tenant, "src", external_id), entity_type=entity_type,
            attributes={"tenant_id": tenant, "source": "src", "external_id": external_id,
                        "supersedes": None, "vehicle_id": vehicle,
                        "currency": CURRENCY[tenant], "occurred_at": _iso(occurred),
                        **attributes},
            created_at=reported, updated_at=reported))

    def toll(self, tenant, external_id, vehicle, occurred, posted) -> Entity:
        return self._transaction("fleet_toll_transaction", tenant, external_id, vehicle,
                                 occurred, posted, {
                                     "kind": "charge", "tag_ref": "TAG-1", "toll_point": "P1",
                                     "amount_minor": 1_000, "posted_at": _iso(posted)})

    def fuel(self, tenant, external_id, vehicle, occurred, recorded, *, kind="purchase",
             supersedes=None, driver=None) -> Entity:
        record = self._transaction(
            "fleet_fuel_transaction", tenant, external_id, vehicle, occurred, recorded, {
                "kind": kind, "driver_id": driver, "card_ref": "CARD-1", "station": "S1",
                "fuel_type": "diesel", "volume_ml": 40_000, "amount_minor": 24_000,
                "recorded_at": _iso(recorded)})
        record.attributes["supersedes"] = supersedes
        return self.save(record)

    def change(self, entity_type: str, entity_id: str, **attributes) -> Entity:
        entity = self.store.entity(entity_type, entity_id)
        entity.attributes.update(attributes)
        return self.save(entity)

    def report(self, tenant=A, **options):
        return validate_partition(self.store, tenant, **options)


def obs(vehicle, trip, assignment, ordinal, observed, *, tenant=A, ingested=None,
        channel="position", delivery=0, flags=()) -> TelemetryObservation:
    return TelemetryObservation(
        identity.telemetry_observation_id(vehicle, channel, ordinal), tenant, vehicle, channel,
        ordinal, observed, observed if ingested is None else ingested, float(ordinal), trip,
        assignment, 0, delivery, tuple(flags))


TRIP_A0 = identity.trip_id(VA0, 0)
TRIP_A1 = identity.trip_id(VA0, 1)
ASG_A0 = identity.assignment_id(A, 0)


def batch() -> list[TelemetryObservation]:
    """A valid batch of VA0, delivered out of event order (a late record first)."""
    return [
        obs(VA0, TRIP_A0, ASG_A0, 2, h(3.5), ingested=h(3.5)),
        obs(VA0, TRIP_A0, ASG_A0, 0, h(2), ingested=h(3.9), flags=("late",)),
        obs(VA0, TRIP_A0, ASG_A0, 1, h(2.5)),
        obs(VA0, TRIP_A0, ASG_A0, 1, h(2.5), ingested=h(2.6), delivery=1, flags=("duplicate",)),
        # Observed at the arrival of trip 0, which is the departure of trip 1.
        obs(VA0, TRIP_A1, ASG_A0, 3, h(4)),
    ]


WINDOW = Interval(h(0), h(12))


def only(report) -> Diagnostic:
    """The report's single diagnostic; fails listing them all otherwise."""
    assert len(report.diagnostics) == 1, [str(item) for item in report.diagnostics]
    return report.diagnostics[0]


# --- valid histories ------------------------------------------------------------------


def test_the_valid_history_and_batch_pass_in_every_partition() -> None:
    fleet = Fleet()
    report = fleet.report(telemetry=batch(), window=WINDOW)
    assert report.ok and report.complete and report.diagnostics == ()
    assert fleet.report(B).diagnostics == ()
    assert partitions(fleet.store) == tuple(sorted((A, B)))
    assert [item.ok for item in validate_store(fleet.store)] == [True, True]


# --- one invalid fixture per rule -----------------------------------------------------


def _assert_only(report, rule, subject_type, subject_id) -> None:
    item = only(report)
    assert (item.rule, item.subject_type, item.subject_id, item.verdict) == (
        rule, subject_type, subject_id, VIOLATION), str(item)
    assert not report.ok


def test_ref_tenant_a_record_of_an_unknown_tenant() -> None:
    fleet = Fleet()
    fleet.save(Entity(id=identity.fleet_id("ghost", 0), entity_type="fleet_fleet",
                      attributes={"tenant_id": "ghost", "ordinal": 0}, created_at=T0))
    _assert_only(fleet.report("ghost"), "REF-TENANT", "fleet_fleet", identity.fleet_id("ghost", 0))
    assert fleet.report(A).ok and "ghost" in partitions(fleet.store)


def test_ref_fleet_a_vehicle_of_an_unrecorded_fleet() -> None:
    fleet = Fleet()
    fleet.change("fleet_vehicle", VA1, fleet_id=MISSING)
    _assert_only(fleet.report(), "REF-FLEET", "fleet_vehicle", VA1)


def test_ref_vehicle_a_trip_of_an_unrecorded_vehicle() -> None:
    fleet = Fleet()
    ghost = fleet.trip(A, MISSING, 0, ASG_A0, h(2), h(3))
    # FLEET-R4 (not under an assignment of its vehicle) reads through the broken reference.
    _assert_only(fleet.report(), "REF-VEHICLE", "fleet_trip", ghost.id)


def test_ref_driver_an_assignment_of_an_unrecorded_driver() -> None:
    fleet = Fleet()
    fleet.assignment(A, 2, VA1, MISSING, h(11), h(12))
    _assert_only(fleet.report(), "REF-DRIVER", "fleet_assignment", identity.assignment_id(A, 2))


def test_ref_assignment_a_trip_under_an_unrecorded_assignment() -> None:
    fleet = Fleet()
    fleet.change("fleet_trip", TRIP_A1, assignment_id=MISSING)
    _assert_only(fleet.report(), "REF-ASSIGNMENT", "fleet_trip", TRIP_A1)


def test_ref_transaction_a_correction_of_an_unrecorded_record() -> None:
    fleet = Fleet()
    record = fleet.fuel(A, "F-2", VA0, h(3), h(6), kind="correction", supersedes=MISSING)
    _assert_only(fleet.report(), "REF-TRANSACTION", "fleet_fuel_transaction", record.id)


def test_ref_work_order_a_maintenance_link_to_an_unrecorded_work_order() -> None:
    fleet = Fleet()
    link = fleet.change("fleet_maintenance", identity.maintenance_id(VA1, 0),
                        work_order_id="wo-missing")
    _assert_only(fleet.report(), "REF-WORK-ORDER", "fleet_maintenance", link.id)


def test_fleet_r1_a_trip_under_another_tenants_assignment() -> None:
    fleet = Fleet()
    fleet.change("fleet_trip", TRIP_A1, assignment_id=identity.assignment_id(B, 0))
    item = only(fleet.report())
    assert (item.rule, item.subject_id) == ("FLEET-R1", TRIP_A1)
    assert f"belongs to tenant {B}, not {A}" in item.detail
    assert fleet.report(B).ok  # tenant B's records are untouched and still valid


def test_fleet_t1_an_ended_assignment_that_ends_at_its_start() -> None:
    fleet = Fleet()
    fleet.assignment(A, 2, VA1, DA2, h(11), h(11))
    report = fleet.report()
    _assert_only(report, "FLEET-T1", "fleet_assignment", identity.assignment_id(A, 2))
    assert not report.complete


def test_fleet_t2_a_trip_that_arrives_before_it_departs() -> None:
    fleet = Fleet()
    fleet.change("fleet_trip", TRIP_A0, arrived_at=_iso(h(1.5)))
    _assert_only(fleet.report(), "FLEET-T2", "fleet_trip", TRIP_A0)


def test_fleet_t2_a_trip_that_outlasts_its_assignment() -> None:
    fleet = Fleet()
    fleet.change("fleet_trip", TRIP_A1, arrived_at=_iso(h(10) + timedelta(seconds=1)))
    _assert_only(fleet.report(), "FLEET-T2", "fleet_trip", TRIP_A1)


def test_fleet_t3_an_assignment_before_its_vehicle_exists() -> None:
    fleet = Fleet()
    fleet.assignment(A, 2, VA1, DA2, h(-2), h(-1) + timedelta(minutes=30), recorded=T0)
    _assert_only(fleet.report(), "FLEET-T3", "fleet_assignment", identity.assignment_id(A, 2))


def test_fleet_t3_a_toll_before_its_vehicle_exists_is_not_also_unresolved() -> None:
    fleet = Fleet()
    record = fleet.toll(A, "T-2", VA0, h(-1), h(1))
    _assert_only(fleet.report(), "FLEET-T3", "fleet_toll_transaction", record.id)


def test_fleet_t4_a_toll_posted_before_it_occurred() -> None:
    fleet = Fleet()
    record = fleet.toll(A, "T-2", VA0, h(3), h(2))
    _assert_only(fleet.report(), "FLEET-T4", "fleet_toll_transaction", record.id)


def test_record_a_vehicle_with_a_malformed_plate_stops_the_later_rules() -> None:
    fleet = Fleet()
    fleet.change("fleet_vehicle", VA0, plate="bad")
    fleet.change("fleet_trip", TRIP_A1, arrived_at=_iso(h(11)))  # FLEET-T2, not evaluated
    report = fleet.report(telemetry=[obs(VA0, MISSING, ASG_A0, 9, h(3))])
    _assert_only(report, "RECORD", "fleet_vehicle", VA0)
    assert not report.complete


def test_fleet_x1_two_assignments_of_one_vehicle_overlap() -> None:
    fleet = Fleet()
    fleet.assignment(A, 2, VA1, DA2, h(9), h(11))
    _assert_only(fleet.report(), "FLEET-X1", "fleet_assignment", identity.assignment_id(A, 2))


def test_fleet_x2_two_assignments_of_one_driver_overlap() -> None:
    fleet = Fleet()
    fleet.change("fleet_assignment", identity.assignment_id(A, 1),
                 valid_from=_iso(h(10)), valid_to=_iso(h(11)))
    fleet.change("fleet_trip", identity.trip_id(VA1, 0), departed_at=_iso(h(10)),
                 arrived_at=_iso(h(10.5)))
    fleet.assignment(A, 2, VA1, DA0, h(9), h(10))
    _assert_only(fleet.report(), "FLEET-X2", "fleet_assignment", identity.assignment_id(A, 2))


def test_fleet_x3_two_trips_of_one_vehicle_overlap() -> None:
    fleet = Fleet()
    second = fleet.trip(A, VA0, 2, ASG_A0, h(9), h(10))
    _assert_only(fleet.report(), "FLEET-X3", "fleet_trip", second.id)


def test_fleet_x4_a_trip_during_a_maintenance_window() -> None:
    fleet = Fleet()
    late = fleet.trip(A, VA1, 1, identity.assignment_id(A, 1), h(6), h(6.5))
    _assert_only(fleet.report(), "FLEET-X4", "fleet_trip", late.id)


def test_cause_1_an_event_that_occurs_before_its_cause_is_reported_in_its_tenant() -> None:
    fleet = Fleet()
    cause = fleet.event("fleet.note", "fleet_vehicle", VA0, h(3))
    effect = fleet.event("fleet.note", "fleet_vehicle", VA0, h(2), causation_id=cause.event_id)
    _assert_only(fleet.report(), "CAUSE-1", "event", effect.event_id)
    assert fleet.report(B).ok  # the event's owner is tenant A


def test_cause_1_of_a_work_order_is_reported_in_the_tenant_of_its_maintenance_link() -> None:
    fleet = Fleet()
    cause = fleet.event("fleet.note", "work_order", "wo-1", h(6))
    effect = fleet.event("fleet.note", "work_order", "wo-1", h(5.5), causation_id=cause.event_id)
    orphan = fleet.event("fleet.note", "work_order", "wo-unlinked", h(5),
                         causation_id=cause.event_id)
    report = fleet.report()
    assert [(i.rule, i.subject_id) for i in report.diagnostics] == [
        ("CAUSE-1", effect.event_id)]
    # Owned by no tenant: outside every tenant partition.
    assert orphan.event_id not in {i.subject_id for r in validate_store(fleet.store)
                                   for i in r.diagnostics}
    assert fleet.report(B).ok


def test_cause_2_a_reaction_whose_declared_effect_was_never_recorded() -> None:
    fleet = Fleet()
    reaction = fleet.event(REACTION_EVENT, "fleet_vehicle", VA0, h(3), payload={
        "reaction": "breakdown", "effects": [["fleet_vehicle", VA0, "report_fault"]]})
    _assert_only(fleet.report(), "CAUSE-2", "event", reaction.event_id)


def test_mnt_window_a_link_to_a_window_its_vehicle_never_entered() -> None:
    fleet = Fleet()
    link = fleet.change("fleet_maintenance", identity.maintenance_id(VA1, 0), window=1)
    _assert_only(fleet.report(), "MNT-WINDOW", "fleet_maintenance", link.id)


@pytest.mark.parametrize(("hours", "valid"), [(5, True), (6.99, True), (7, False), (4.99, False)])
def test_mnt_window_a_link_is_recorded_inside_its_half_open_window(hours, valid) -> None:
    fleet = Fleet()
    link = fleet.store.entity("fleet_maintenance", identity.maintenance_id(VA1, 0))
    fleet.save(replace(link, created_at=h(hours)))
    report = fleet.report()
    if valid:
        assert report.diagnostics == ()
    else:
        _assert_only(report, "MNT-WINDOW", "fleet_maintenance", link.id)


# --- telemetry rules ------------------------------------------------------------------


def _telemetry_only(records, rule, *, window=WINDOW, tenant=A):
    report = Fleet().report(tenant, telemetry=records, window=window)
    item = only(report)
    assert (item.rule, item.subject_type, item.verdict) == (rule, TELEMETRY, VIOLATION), str(item)
    return item


def test_tel_correlation_an_observation_at_the_arrival_of_its_trip() -> None:
    # A closed interval would accept it: the arrival instant belongs to the next trip.
    record = obs(VA0, TRIP_A0, ASG_A0, 3, h(4))
    item = _telemetry_only([*batch()[:4], record], "TEL-CORRELATION")
    assert item.subject_id == record.observation_id and "outside the interval" in item.detail


def test_tel_correlation_a_wrong_assignment_and_a_foreign_trip() -> None:
    wrong = obs(VA0, TRIP_A0, identity.assignment_id(A, 1), 0, h(2))
    assert "not the assignment" in _telemetry_only([wrong], "TEL-CORRELATION").detail
    foreign = obs(VA0, identity.trip_id(VA1, 0), identity.assignment_id(A, 1), 0, h(2))
    assert "is a trip of vehicle" in _telemetry_only([foreign], "TEL-CORRELATION").detail


def test_tel_ingestion_a_record_ingested_before_it_was_observed() -> None:
    record = obs(VA0, TRIP_A0, ASG_A0, 0, h(2), ingested=h(2) - timedelta(microseconds=1))
    _telemetry_only([record], "TEL-INGESTION")


def test_tel_window_the_window_end_is_exclusive() -> None:
    records = batch()
    assert Fleet().report(telemetry=records, window=Interval(h(2), h(4) + timedelta(seconds=1))).ok
    item = _telemetry_only(records, "TEL-WINDOW", window=Interval(h(2), h(4)))
    assert item.subject_id == records[-1].observation_id


def test_fleet_t5_event_time_order_not_ingestion_order() -> None:
    records = batch()
    # Delivered in ingestion order, which differs from event order: still valid.
    by_ingestion = sorted(records, key=lambda record: record.ingested_at)
    assert [r.ordinal for r in by_ingestion] != sorted(r.ordinal for r in by_ingestion)
    assert Fleet().report(telemetry=by_ingestion, window=WINDOW).ok
    # Two samples whose event times go backwards against their ordinals.
    swapped = [obs(VA0, TRIP_A0, ASG_A0, 0, h(2.5)), obs(VA0, TRIP_A0, ASG_A0, 1, h(2.2))]
    item = _telemetry_only(swapped, "FLEET-T5")
    assert item.subject_id == swapped[1].observation_id


def test_fleet_t5_a_repeated_first_delivery_but_not_a_flagged_redelivery() -> None:
    again = obs(VA0, TRIP_A0, ASG_A0, 1, h(2.5))
    _telemetry_only([*batch(), again], "FLEET-T5")


def test_telemetry_references_and_tenant_isolation() -> None:
    item = _telemetry_only([obs(MISSING, TRIP_A0, ASG_A0, 0, h(2))], "REF-VEHICLE")
    assert MISSING in item.detail
    _telemetry_only([obs(VA0, MISSING, ASG_A0, 0, h(2))], "REF-TRIP")
    # A record of tenant B in tenant A's batch; a record of A naming B's vehicle or trip.
    _telemetry_only([obs(VB0, identity.trip_id(VB0, 0), identity.assignment_id(B, 0), 0,
                         h(2), tenant=B)], "FLEET-R1")
    _telemetry_only([obs(VB0, identity.trip_id(VB0, 0), identity.assignment_id(B, 0), 0,
                         h(2))], "FLEET-R1")
    _telemetry_only([obs(VA0, identity.trip_id(VB0, 0), identity.assignment_id(B, 0), 0,
                         h(2))], "FLEET-R1")
    # The same record is valid in its own tenant's partition.
    own = obs(VB0, identity.trip_id(VB0, 0), identity.assignment_id(B, 0), 0, h(2), tenant=B)
    assert Fleet().report(B, telemetry=[own], window=WINDOW).ok


def test_a_redelivery_names_its_delivery() -> None:
    record = obs(VA0, TRIP_A0, ASG_A0, 0, h(2), ingested=h(1), delivery=1,
                 flags=("duplicate",))
    item = _telemetry_only([record], "TEL-INGESTION")
    assert item.detail.startswith("delivery 1:") and item.flags == ("duplicate",)


# --- unresolved is not a violation ----------------------------------------------------


def test_an_unattributed_transaction_is_unresolved_and_a_dangling_one_is_a_violation() -> None:
    fleet = Fleet()
    record = fleet.toll(A, "T-2", None, h(3), h(5))
    item = only(fleet.report())
    assert (item.rule, item.subject_id, item.verdict) == ("UNRESOLVED-VEHICLE", record.id,
                                                          UNRESOLVED)
    assert "2 candidate trips" in item.detail  # trips of VA0 and VA1 contain 03:00
    assert fleet.report().ok
    fleet.change("fleet_toll_transaction", record.id, vehicle_id=MISSING)
    _assert_only(fleet.report(), "REF-VEHICLE", "fleet_toll_transaction", record.id)


@pytest.mark.parametrize(("hours", "unresolved"), [(3.99, False), (4, False), (10, True)])
def test_a_toll_outside_every_trip_is_unresolved(hours, unresolved) -> None:
    fleet = Fleet()
    record = fleet.toll(A, "T-2", VA0, h(hours), h(11))
    report = fleet.report()
    assert report.ok
    if unresolved:  # trip 1 ends at 10:00, exclusive
        assert [(i.rule, i.subject_id, i.verdict) for i in report.diagnostics] == [
            ("UNRESOLVED-TRIP", record.id, UNRESOLVED)]
    else:
        assert report.diagnostics == ()


@pytest.mark.parametrize(("hours", "unresolved"), [(1, False), (9.99, False), (10, True)])
def test_a_fuel_purchase_at_the_end_of_its_assignment_has_no_assignment(hours,
                                                                        unresolved) -> None:
    fleet = Fleet()
    record = fleet.fuel(A, "F-2", VA0, h(hours), h(11))
    report = fleet.report()
    assert report.ok
    assert report.rules(UNRESOLVED) == ({"UNRESOLVED-ASSIGNMENT"} if unresolved else set())
    assert all(item.subject_id == record.id for item in report.unresolved)


# --- intentional anomalies: flagged, not violations -----------------------------------


def test_a_declared_flag_turns_only_its_rules_into_flagged() -> None:
    allowance = Allowance("anomaly:clock_skew", frozenset({"TEL-INGESTION"}))
    skewed = obs(VA0, TRIP_A0, ASG_A0, 0, h(2), ingested=h(1), flags=("anomaly:clock_skew",))
    report = Fleet().report(telemetry=[skewed], window=WINDOW, allowances=[allowance])
    assert report.ok and [item.verdict for item in report.diagnostics] == [FLAGGED]
    assert report.flagged[0].flags == ("anomaly:clock_skew",)
    # The same flag does not excuse another rule.
    misplaced = replace(skewed, observed_at=h(4.5), ingested_at=h(4.5))
    report = Fleet().report(telemetry=[misplaced], window=WINDOW, allowances=[allowance])
    assert report.rules() == {"TEL-CORRELATION"} and not report.ok
    # Without the allowance the flag alone excuses nothing.
    assert Fleet().report(telemetry=[skewed], window=WINDOW).rules() == {"TEL-INGESTION"}


def test_provenance_declares_flags_of_stored_records() -> None:
    fleet = Fleet()
    second = fleet.trip(A, VA0, 2, ASG_A0, h(9), h(10))
    report = fleet.report(provenance={("fleet_trip", second.id): ["anomaly:overlap"]},
                          allowances=[Allowance("anomaly:overlap", frozenset({"FLEET-X3"}))])
    assert report.ok
    assert [(i.rule, i.verdict, i.flags) for i in report.diagnostics] == [
        ("FLEET-X3", FLAGGED, ("anomaly:overlap",))]
    assert validate_store(fleet.store)[0].rules() == {"FLEET-X3"}


def test_an_allowance_needs_a_flag_and_a_rule() -> None:
    with pytest.raises(ValueError, match="at least one rule"):
        Allowance("anomaly:x", frozenset())
    with pytest.raises(ValueError, match="at least one rule"):
        Allowance("", frozenset({"FLEET-X3"}))


def test_classify_keeps_unresolved_findings_unresolved() -> None:
    finding = Diagnostic("UNRESOLVED-TRIP", "fleet_toll_transaction", "t", "x", UNRESOLVED,
                         ("anomaly:x",))
    [item] = classify([finding], [Allowance("anomaly:x", frozenset({"UNRESOLVED-TRIP"}))])
    assert item.verdict == UNRESOLVED
    assert str(item) == "unresolved UNRESOLVED-TRIP fleet_toll_transaction t: x"
    assert item.as_row()["flags"] == ["anomaly:x"]


# --- read-only and deterministic ------------------------------------------------------


def _snapshot(store) -> list[str]:
    return [dumps(item) for item in (*store.entities(), *store.events())]


def test_validation_corrects_nothing() -> None:
    fleet = Fleet()
    fleet.trip(A, VA0, 2, ASG_A0, h(9), h(10))
    fleet.toll(A, "T-2", VA0, h(3), h(2))
    records = [*batch(), obs(VA0, TRIP_A0, ASG_A0, 3, h(4))]
    before, given = _snapshot(fleet.store), list(records)
    assert fleet.report(telemetry=records).rules() == {"FLEET-T4"}  # malformed: X3 not reached
    assert [report.ok for report in validate_store(fleet.store)] == [False, True]
    assert _snapshot(fleet.store) == before
    assert records == given  # same records, same order, nothing dropped


def test_reports_are_deterministic_and_independent_of_delivery_order() -> None:
    def violated(seed: int):
        fleet = Fleet()
        fleet.trip(A, VA0, 2, ASG_A0, h(9), h(10))
        fleet.assignment(A, 2, VA1, DA2, h(9), h(11))
        records = [*batch(), obs(VA0, TRIP_A0, ASG_A0, 3, h(4)),
                   obs(VA0, MISSING, ASG_A0, 4, h(4.5))]
        random.Random(seed).shuffle(records)
        report = fleet.report(telemetry=records, window=WINDOW)
        return [item.as_row() for item in report.diagnostics]

    first = violated(0)
    # X1, X3, TEL-CORRELATION and FLEET-T5 (ordinal 3 delivered twice), REF-TRIP.
    assert sorted(row["rule"] for row in first) == [
        "FLEET-T5", "FLEET-X1", "FLEET-X3", "REF-TRIP", "TEL-CORRELATION"]
    assert all(violated(seed) == first for seed in range(1, 6))
    assert first == sorted(first, key=lambda row: (row["subject_type"], row["subject_id"],
                                                   row["rule"], row["detail"], row["verdict"]))


DOCS = Path(__file__).parents[5] / "docs/examples/fleet-management"


def test_the_document_lists_every_rule_the_validator_reports() -> None:
    text = (DOCS / "validation.md").read_text(encoding="utf-8")
    sources = "".join((Path(__file__).parents[5] / "src/sose/examples/fleet_management" / name)
                      .read_text(encoding="utf-8")
                      for name in ("validation_rules.py", "validation_telemetry.py"))
    emitted = set(re.findall(r'"((?:REF|TEL|MNT|UNRESOLVED|FLEET)-[A-Z0-9-]+)"', sources))
    assert set(REFERENCE_RULES.values()) <= emitted
    for rule in sorted(emitted | {"RECORD", "CAUSE-1", "CAUSE-2"}):
        assert f"`{rule}`" in text, rule
    readme = (DOCS / "README.md").read_text(encoding="utf-8")
    assert "[validation.md](validation.md) | #775" in readme
