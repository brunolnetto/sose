"""Fuel and toll transactions (#767): records, money, correction policy, idempotency,
unresolved references and the derived trip and driver correlation.

Every test records through the real ``Engine`` on a memory store over a persisted
population, a real assignment (#764) and real trips (#766).
"""

from __future__ import annotations

import random
import re
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.examples.fleet_management import identity, vocabulary
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    create_assignment,
    dispatch_vehicle_event,
)
from sose.examples.fleet_management.entities import build_registry
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.quantities import fuel_purchase, toll_charge
from sose.examples.fleet_management.statecharts import TRIP_OPEN_STATES
from sose.examples.fleet_management.transaction_ingest import (
    RECORDED_EVENTS,
    FuelReport,
    TollReport,
    millilitres,
    minor_units,
    record_fuel_transaction,
    record_toll_transaction,
)
from sose.examples.fleet_management.transactions import (
    FUEL_KINDS,
    FUEL_TRANSACTION_TYPE,
    TOLL_KINDS,
    TOLL_TRANSACTION_TYPE,
    UNITS,
    FleetFuelTransaction,
    FleetTollTransaction,
    FleetTransactionError,
    as_transaction,
    correlate_assignment,
    correlate_trip,
    duplicates,
    histories,
    history_of,
    transactions,
    unattributed,
    validate_transaction,
)
from sose.examples.fleet_management.trip import FleetTrip
from sose.examples.fleet_management.trip_lifecycle import advance_trip, plan_trip, start_trip
from sose.persistence.memory import MemoryPersistence

DOC = Path(__file__).parents[5] / "docs/examples/fleet-management/transactions.md"
OWNER = "fleet-transactions"
HOUR = timedelta(hours=1)


class World:
    """One tenant on a real Engine, with an active assignment of driver 0 on vehicle 0."""

    def __init__(self, seed: int = 767) -> None:
        config, population = fixture_population(seed, tenants=2, vehicles_per_fleet=2)
        self.store = MemoryPersistence()
        persist_population(self.store, population, config.start_at)
        self.t0 = config.start_at
        self.clock = SimulationClock(now=config.start_at, step=HOUR)
        self.source = CounterRandomSource(config.seed)
        context = SimulationContext(clock=self.clock, random=self.source, scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=self.store, owner_id=OWNER)
        tenant, other = population.tenants[0], population.tenants[1]
        self.tenant = tenant.tenant.entity_id
        self.currency = self.store.entity("fleet_tenant", self.tenant).attributes["currency"]
        self.vehicles = [v.entity_id for v in tenant.vehicles]
        self.drivers = [d.entity_id for d in tenant.drivers]
        self.other_vehicle = other.vehicles[0].entity_id
        self.other_tenant = other.tenant.entity_id
        created = create_assignment(self.engine, tenant=self.tenant, ordinal=0,
                                    vehicle_id=self.vehicles[0], driver_id=self.drivers[0],
                                    valid_from=self.t0)
        self.assignment = activate_assignment(self.engine, created)

    def at(self, hours: float) -> datetime:
        return self.t0 + hours * HOUR

    def toll(self, external_id: str = "T-1", **values) -> TollReport:
        fields = {"tenant_id": self.tenant, "source": "operator-a", "external_id": external_id,
                  "kind": "charge", "occurred_at": self.at(0), "posted_at": self.at(0),
                  "currency": self.currency, "amount_minor": 850,
                  "vehicle_id": self.vehicles[0], "tag_ref": "TAG-0", "toll_point": "Plaza 1"}
        return TollReport(**{**fields, **values})

    def fuel(self, external_id: str = "F-1", **values) -> FuelReport:
        fields = {"tenant_id": self.tenant, "source": "issuer-a", "external_id": external_id,
                  "kind": "purchase", "occurred_at": self.at(0), "recorded_at": self.at(0),
                  "currency": self.currency, "amount_minor": 21_040, "volume_ml": 40_000,
                  "vehicle_id": self.vehicles[0], "driver_id": None, "card_ref": "CARD-0",
                  "station": "Station 1", "fuel_type": "diesel"}
        return FuelReport(**{**fields, **values})

    def trip(self, ordinal: int = 0, *, interrupted: bool = False) -> FleetTrip:
        """Run trips from ``ordinal`` until one ends in ``completed`` with (or without)
        an interruption; one hour per step."""
        for number in range(ordinal, ordinal + 200):
            trip = start_trip(self.engine, plan_trip(self.engine, self.assignment,
                                                     ordinal=number, origin="A",
                                                     destination="B"))
            while trip.state in TRIP_OPEN_STATES:
                self.clock.advance()
                trip = advance_trip(self.engine, trip)
            self.clock.advance()
            if trip.state == "completed" and bool(trip.interruptions) == interrupted:
                return trip
        raise AssertionError("no such trip")

    def snapshot(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())

    def others(self) -> list:
        return sorted((e.entity_type, e.id, e.state, e.version, e.attributes)
                      for e in self.store.entities() if not e.entity_type.endswith("transaction"))


@pytest.fixture
def world() -> World:
    return World()


# --- identity, units and money -------------------------------------------------------


def test_identity_is_scoped_by_tenant_source_and_external_id() -> None:
    first = identity.fuel_transaction_id("t1", "issuer", "1")
    assert first == identity.fuel_transaction_id("t1", "issuer", "1")
    assert len({first, identity.fuel_transaction_id("t2", "issuer", "1"),
                identity.fuel_transaction_id("t1", "other", "1"),
                identity.fuel_transaction_id("t1", "issuer", "2"),
                identity.toll_transaction_id("t1", "issuer", "1")}) == 5
    with pytest.raises(ValueError, match="must not be empty"):
        identity.toll_transaction_id("t1", "", "1")


def test_money_is_integer_minor_units_and_volume_integer_millilitres() -> None:
    assert minor_units(1000.1, "BRL") == 100_010
    assert minor_units("12.34", "EUR") == 1234
    assert millilitres(40.25) == 40_250
    with pytest.raises(FleetTransactionError, match="more than 2 decimal places"):
        minor_units(1.005, "USD")
    with pytest.raises(FleetTransactionError, match="unknown currency"):
        minor_units(1, "JPY")
    with pytest.raises(FleetTransactionError, match="more than 3 decimal places"):
        millilitres(0.0001)
    assert set(vocabulary.CURRENCY_EXPONENTS) == set(vocabulary.CURRENCIES)
    assert set(UNITS) == {"volume_ml", "amount_minor"}


def test_quantity_draws_convert_exactly(world: World, monkeypatch) -> None:
    monkeypatch.setattr(random, "random", lambda: pytest.fail("global RNG used"))
    for index in range(50):
        purchase = fuel_purchase(world.source, f"tx-{index}", "light_truck", "diesel",
                                 world.currency)
        charge = toll_charge(world.source, f"tx-{index}", "light_truck", world.currency)
        assert minor_units(purchase.amount, world.currency) == round(purchase.amount * 100)
        assert millilitres(purchase.volume_l) == round(purchase.volume_l * 1000)
        assert minor_units(charge.amount, world.currency) == round(charge.amount * 100)


# --- records ------------------------------------------------------------------------


def _record(type_: str, kind: str, **changes) -> Entity:
    common = {"tenant_id": "t", "source": "s", "external_id": "e", "kind": kind,
              "supersedes": None, "vehicle_id": None, "currency": "BRL", "amount_minor": 100,
              "occurred_at": "2026-01-05T00:00:00+00:00"}
    if type_ == FUEL_TRANSACTION_TYPE:
        common |= {"recorded_at": "2026-01-05T01:00:00+00:00", "driver_id": None,
                   "card_ref": "c", "station": "s", "fuel_type": "diesel", "volume_ml": 1000}
    else:
        common |= {"posted_at": "2026-01-05T01:00:00+00:00", "tag_ref": "g", "toll_point": "p"}
    attributes = {**common, **changes}
    return Entity(id=identity.fuel_transaction_id("t", "s", "e") if type_ == FUEL_TRANSACTION_TYPE
                  else identity.toll_transaction_id("t", "s", "e"),
                  entity_type=type_, attributes=attributes)


@pytest.mark.parametrize(("type_", "kind", "changes", "message"), [
    (TOLL_TRANSACTION_TYPE, "charge", {"amount_minor": 1.5}, "invalid attributes"),
    (TOLL_TRANSACTION_TYPE, "charge", {"amount_minor": 0}, "invalid attributes"),
    (TOLL_TRANSACTION_TYPE, "charge", {"currency": "JPY"}, "invalid attributes"),
    (TOLL_TRANSACTION_TYPE, "purchase", {}, "invalid attributes"),
    (TOLL_TRANSACTION_TYPE, "charge", {"occurred_at": "2026-01-05T00:00:00"},
     "invalid attributes"),
    (TOLL_TRANSACTION_TYPE, "charge", {"trip_id": "x"}, "unknown attributes"),
    (FUEL_TRANSACTION_TYPE, "purchase", {"fuel_type": "flex"}, "invalid attributes"),
    (FUEL_TRANSACTION_TYPE, "purchase", {"volume_ml": None}, "records its quantity"),
    (FUEL_TRANSACTION_TYPE, "declined", {"volume_ml": None}, "sold nothing"),
    (FUEL_TRANSACTION_TYPE, "purchase", {"supersedes": "x"}, "supersedes a record"),
    (TOLL_TRANSACTION_TYPE, "reversal", {}, "supersedes a record"),
    (TOLL_TRANSACTION_TYPE, "charge", {"external_id": "other"}, "does not recompute"),
    (TOLL_TRANSACTION_TYPE, "charge", {"posted_at": "2026-01-04T23:00:00+00:00"}, "FLEET-T4"),
])
def test_invalid_records_are_refused(type_, kind, changes, message) -> None:
    with pytest.raises(FleetTransactionError, match=message):
        validate_transaction(_record(type_, kind, **changes))


def test_records_have_no_state_and_are_not_ingested_before_reported() -> None:
    record = _record(TOLL_TRANSACTION_TYPE, "charge")
    assert validate_transaction(record).signed_amount_minor == 100
    with pytest.raises(FleetTransactionError, match="no lifecycle state"):
        validate_transaction(replace(record, state="posted"))
    early = replace(record, created_at=datetime.fromisoformat("2026-01-05T00:30:00+00:00"))
    with pytest.raises(FleetTransactionError, match="ingested before"):
        validate_transaction(early)
    declined = validate_transaction(_record(FUEL_TRANSACTION_TYPE, "declined", volume_ml=None,
                                            amount_minor=None))
    assert declined.signed_amount_minor is None and declined.volume_ml is None


def test_only_transactions_are_typed_as_transactions(world: World) -> None:
    with pytest.raises(FleetTransactionError, match="not a Fleet transaction type"):
        as_transaction(world.store.entity("fleet_vehicle", world.vehicles[0]))
    with pytest.raises(FleetTransactionError, match="not a Fleet transaction type"):
        transactions(world.store, world.tenant, "fleet_trip")
    typed = as_transaction(_record(TOLL_TRANSACTION_TYPE, "charge"))
    assert type(typed) is FleetTollTransaction and as_transaction(typed) is typed
    with pytest.raises(FleetTransactionError, match="is not recorded"):
        history_of(world.store, typed)


# --- recording ----------------------------------------------------------------------


def test_a_purchase_is_evidence_and_changes_nothing_else(world: World) -> None:
    others, before = world.others(), world.snapshot()
    world.clock.advance()
    record = record_fuel_transaction(world.engine, world.fuel())
    assert world.snapshot() == (before[0] + 1, before[1] + 1)
    assert world.others() == others                     # no vehicle, trip or tank change
    assert {e.entity_type for e in world.store.entities()} <= {
        "fleet_tenant", "fleet_fleet", "fleet_vehicle", "fleet_driver", "fleet_assignment",
        FUEL_TRANSACTION_TYPE}                          # no consumption record
    assert type(record) is FleetFuelTransaction and record.state == ""
    assert record.ingested_at == world.clock.now and record.reported_at == world.at(0)
    event = world.store.events()[-1]
    assert event.name == RECORDED_EVENTS[FUEL_TRANSACTION_TYPE]
    assert (event.entity_id, event.occurred_at, event.correlation_id) == (
        record.id, world.clock.now, record.id)
    assert event.payload == {"kind": "purchase", "source": "issuer-a", "external_id": "F-1",
                             "supersedes": None}


def test_a_redelivered_record_is_recorded_once(world: World) -> None:
    first = record_toll_transaction(world.engine, world.toll())
    world.clock.advance()
    before = world.snapshot()
    again = record_toll_transaction(world.engine, world.toll())
    assert again == first and world.snapshot() == before
    with pytest.raises(FleetTransactionError, match="a correction is a new record"):
        record_toll_transaction(world.engine, world.toll(amount_minor=900))
    assert world.snapshot() == before


def test_reversal_keeps_the_original_and_withdraws_its_amount(world: World) -> None:
    original = record_toll_transaction(world.engine, world.toll())
    world.clock.advance()
    reversal = record_toll_transaction(world.engine, world.toll(
        "T-2", kind="reversal", supersedes=original.id, occurred_at=world.at(1),
        posted_at=world.at(1)))
    assert world.store.entity(TOLL_TRANSACTION_TYPE, original.id).attributes == \
        original.attributes
    history = history_of(world.store, original)
    assert history.records == (original, reversal) and history_of(world.store, reversal) == history
    assert (history.status, history.effective) == ("reversed", None)
    assert reversal.signed_amount_minor == -850
    assert world.store.events()[-1].correlation_id == original.id
    with pytest.raises(FleetTransactionError, match="a reversal record cannot be superseded"):
        record_toll_transaction(world.engine, world.toll(
            "T-3", kind="correction", supersedes=reversal.id, posted_at=world.at(1)))


def test_corrections_form_one_chain(world: World) -> None:
    original = record_fuel_transaction(world.engine, world.fuel(vehicle_id=None))
    first = record_fuel_transaction(world.engine, world.fuel(
        "F-2", kind="correction", supersedes=original.id, amount_minor=21_000))
    history = history_of(world.store, original)
    assert (history.status, history.effective) == ("corrected", first)
    with pytest.raises(FleetTransactionError, match="already superseded by"):
        record_fuel_transaction(world.engine, world.fuel(
            "F-3", kind="correction", supersedes=original.id))
    # The issuer resolves the attribution with a correction of the latest record.
    second = record_fuel_transaction(world.engine, world.fuel(
        "F-3", kind="correction", supersedes=first.id, amount_minor=21_000))
    assert history_of(world.store, original).records == (original, first, second)
    assert unattributed(world.store, world.tenant, FUEL_TRANSACTION_TYPE) == (original,)
    assert [e.correlation_id for e in world.store.events()[-3:]] == [original.id] * 3


def test_a_declined_purchase_records_no_amount_and_is_final(world: World) -> None:
    declined = record_fuel_transaction(world.engine, world.fuel(
        kind="declined", amount_minor=None, volume_ml=None))
    history = history_of(world.store, declined)
    assert (history.status, history.effective) == ("declined", None)
    with pytest.raises(FleetTransactionError, match="a declined record cannot be superseded"):
        record_fuel_transaction(world.engine, world.fuel(
            "F-2", kind="reversal", supersedes=declined.id))


def test_duplicates_are_kept_and_resolved_by_a_reversal(world: World) -> None:
    first = record_toll_transaction(world.engine, world.toll("T-1"))
    second = record_toll_transaction(world.engine, world.toll("T-2"))
    record_toll_transaction(world.engine, world.toll("T-3", amount_minor=900))
    [group] = duplicates(world.store, world.tenant, TOLL_TRANSACTION_TYPE)
    assert {item.original.id for item in group} == {first.id, second.id}
    record_toll_transaction(world.engine, world.toll("T-4", kind="reversal",
                                                     supersedes=second.id))
    assert duplicates(world.store, world.tenant, TOLL_TRANSACTION_TYPE) == ()
    assert len(transactions(world.store, world.tenant, TOLL_TRANSACTION_TYPE)) == 4
    assert sorted(h.status for h in histories(world.store, world.tenant,
                                              TOLL_TRANSACTION_TYPE)) == [
        "recorded", "recorded", "reversed"]
    assert history_of(world.store, second).status == "reversed"


# --- unresolved and derived references ------------------------------------------------


def test_trip_correlation_is_derived_and_may_be_empty(world: World) -> None:
    trip = world.trip(interrupted=True)
    pause = trip.interruptions[0]
    middle = pause.start - (pause.start - trip.departed_at) / 2
    inside = record_toll_transaction(world.engine, world.toll("T-1", occurred_at=middle,
                                                              posted_at=middle))
    paused = record_toll_transaction(world.engine, world.toll("T-2", occurred_at=pause.start,
                                                              posted_at=pause.start))
    after = record_toll_transaction(world.engine, world.toll(
        "T-3", occurred_at=trip.arrived_at, posted_at=trip.arrived_at))
    loose = record_toll_transaction(world.engine, world.toll(
        "T-4", occurred_at=middle, posted_at=middle, vehicle_id=None))
    assert correlate_trip(world.store, inside).trip == trip and trip.moving_at(middle)
    found = correlate_trip(world.store, paused)
    assert found.status == "trip" and not found.trip.moving_at(pause.start)
    assert correlate_trip(world.store, after).status == "no_trip"       # half-open interval
    unresolved = correlate_trip(world.store, loose)
    assert (unresolved.status, unresolved.trip, unresolved.candidates) == (
        "unattributed", None, (trip,))                                 # never chosen
    assert "trip_id" not in inside.attributes


def test_the_driver_is_derived_from_the_assignment_in_force(world: World) -> None:
    world.clock.advance()
    mine = record_fuel_transaction(world.engine, world.fuel("F-1"))
    idle = record_fuel_transaction(world.engine, world.fuel("F-2", vehicle_id=world.vehicles[1]))
    loose = record_fuel_transaction(world.engine, world.fuel("F-3", vehicle_id=None))
    [fact] = correlate_assignment(world.store, mine)
    assert (fact.assignment_id, fact.driver_id) == (world.assignment.id, world.drivers[0])
    assert mine.driver_id is None                       # the derived driver is not stored
    assert correlate_assignment(world.store, idle) == ()
    assert correlate_assignment(world.store, loose) == ()
    assert transactions(world.store, world.tenant, FUEL_TRANSACTION_TYPE,
                        vehicle_id=world.vehicles[1]) == (idle,)


# --- refusals write nothing ----------------------------------------------------------


def test_refused_records_write_nothing(world: World) -> None:
    world.clock.advance()
    original = record_toll_transaction(world.engine, world.toll())
    dispatch_vehicle_event(world.engine, world.store.entity("fleet_vehicle", world.vehicles[1]),
                           "decommission")
    before = world.snapshot()
    other_currency = next(c for c in vocabulary.CURRENCIES if c != world.currency)
    refused = [
        (world.toll("X1", currency=other_currency), "not " + other_currency),
        (world.toll("X2", tenant_id="nobody"), "tenant nobody is not recorded"),
        (world.toll("X3", vehicle_id=world.other_vehicle), "FLEET-R1"),
        (world.fuel("X4", driver_id="ghost"), "FLEET-R1"),
        (world.toll("X5", occurred_at=world.at(-1), posted_at=world.at(0)), "did not exist"),
        (world.toll("X6", vehicle_id=world.vehicles[1], occurred_at=world.clock.now,
                    posted_at=world.clock.now), "was retired"),
        (world.toll("X7", posted_at=world.clock.now + HOUR), "ingested before"),
        (world.toll("X8", kind="reversal", supersedes="unknown"), "is not a"),
        (world.toll("X9", kind="reversal", supersedes=original.id, amount_minor=1),
         "withdraws the whole record"),
        (world.toll("X10", kind="reversal", supersedes=original.id, vehicle_id=None,
                    occurred_at=world.at(-0.5), posted_at=world.at(0)), "occurs before"),
    ]
    late = world.toll("X11", kind="correction", supersedes=original.id, vehicle_id=None,
                      occurred_at=world.at(-0.5), posted_at=world.at(-0.5))
    refused.append((late, "reported before the record it supersedes"))
    for report, message in refused:
        record = (record_fuel_transaction if isinstance(report, FuelReport)
                  else record_toll_transaction)
        with pytest.raises(FleetTransactionError, match=message):
            record(world.engine, report)
    assert world.snapshot() == before


def test_a_record_of_another_tenant_cannot_be_superseded(world: World) -> None:
    original = record_toll_transaction(world.engine, world.toll())
    foreign = world.toll("T-2", tenant_id=world.other_tenant, kind="reversal",
                         supersedes=original.id, vehicle_id=None,
                         currency=world.store.entity("fleet_tenant", world.other_tenant)
                         .attributes["currency"])
    with pytest.raises(FleetTransactionError, match="is not a fleet_toll_transaction of"):
        record_toll_transaction(world.engine, foreign)


# --- documentation -----------------------------------------------------------------


def test_the_document_lists_every_kind_and_attribute() -> None:
    text = DOC.read_text()
    for kind in {*FUEL_KINDS, *TOLL_KINDS}:
        assert f"| `{kind}` |" in text
    for cls in (FleetFuelTransaction, FleetTollTransaction):
        for name in cls.SCHEMA:
            assert re.search(rf"\| `{name}` \|", text), name
    for rule in ("TX-1", "TX-2", "TX-3", "TX-4", "TX-5", "TX-6"):
        assert f"**{rule} " in text
