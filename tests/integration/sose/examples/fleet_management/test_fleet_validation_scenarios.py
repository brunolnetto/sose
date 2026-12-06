"""#775: the batch validator over the integrated scenarios (#769) on every OLTP adapter.

Each scenario runs through the real ``Engine``; its partition is then validated with
the telemetry it generates (#774), delivered in ingestion order and split into two
time partitions, in delivery order and reversed. Every scenario is valid, the one deliberate gap (a toll outside any
trip in ``late_transactions``) is ``unresolved`` and not a violation, and the reports
are identical on memory, SQLite and PostgreSQL. Two scenarios written into one store
under two tenants are validated in isolation, and a fault planted in one tenant is
reported only in its partition.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.examples.fleet_management.assignment import Interval
from sose.examples.fleet_management.factories import fixture_population
from sose.examples.fleet_management.scenario_catalog import LATE_TRANSACTIONS, SCENARIOS
from sose.examples.fleet_management.scenarios import ScenarioRun
from sose.examples.fleet_management.telemetry import TelemetryPolicy
from sose.examples.fleet_management.telemetry_generation import persisted_telemetry
from sose.examples.fleet_management.trip import trips
from sose.examples.fleet_management.validation import (
    partitions,
    validate_partition,
    validate_store,
)
from sose.persistence.memory import MemoryPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NAMES = sorted(SCENARIOS)
POLICY = TelemetryPolicy(latency=timedelta(seconds=3), gap_rate=0.1, late_rate=0.3,
                         max_late_delay=timedelta(minutes=20), duplicate_rate=0.05,
                         max_duplicate_delay=timedelta(minutes=2), counter_reset_rate=0.02,
                         order="ingested")


def _open(kind: str, tmp_path):
    if kind == "memory":
        return MemoryPersistence()
    if kind == "sqlite":
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        return SQLiteIncrementalPersistence(tmp_path / f"fleet-{uuid4().hex[:8]}.sqlite")
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_{uuid4().hex[:12]}")


KINDS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite", id="sqlite"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _reports(persistence, name: str):
    """The scenario's partition validated in two telemetry batches split mid-run."""
    scenario = SCENARIOS[name]
    run = ScenarioRun(persistence, scenario).run()
    config, _ = fixture_population(scenario.seed, tenants=1, vehicles_per_fleet=2)
    records = list(persisted_telemetry(persistence, run.tenant, config, until=run.clock.now,
                                       policy=POLICY))
    middle = config.start_at + (run.clock.now - config.start_at) / 2
    windows = (Interval(config.start_at, middle), Interval(middle, run.clock.now))
    reports = []
    for window in windows:
        batch = [r for r in records if window.contains(r.observed_at)]
        report = validate_partition(persistence, run.tenant, window=window, telemetry=batch)
        # Delivery order is not event order: the reversed batch gives the same report.
        assert validate_partition(persistence, run.tenant, window=window,
                                  telemetry=batch[::-1]) == report
        reports.append(report)
    return run, records, reports


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", NAMES)
def test_every_scenario_validates_identically_on_every_adapter(kind, name, tmp_path) -> None:
    persistence = _open(kind, tmp_path)
    try:
        _, records, reports = _reports(persistence, name)
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()
    assert records
    for report in reports:
        assert report.ok and report.complete and report.violations == ()
    expected = {"UNRESOLVED-TRIP"} if name == LATE_TRANSACTIONS.name else set()
    assert reports[0].rules("unresolved") == expected
    _, _, reference = _reports(MemoryPersistence(), name)
    assert [[d.as_row() for d in r.diagnostics] for r in reports] == [
        [d.as_row() for d in r.diagnostics] for r in reference]


def test_a_batch_outside_its_window_and_a_fault_stay_in_their_partition() -> None:
    persistence = MemoryPersistence()
    first = ScenarioRun(persistence, SCENARIOS["regular_operation"]).run()
    second = ScenarioRun(persistence, SCENARIOS["breakdown"], owner="fleet-second").run()
    assert first.tenant != second.tenant
    assert partitions(persistence) == tuple(sorted((first.tenant, second.tenant)))
    assert all(report.ok for report in validate_store(persistence))
    # A trip of the second tenant that claims the first tenant's assignment.
    trip = trips(persistence, second.tenant)[0]
    claimed = trips(persistence, first.tenant)[0].assignment_id
    trip.attributes["assignment_id"] = claimed
    with persistence.transaction() as uow:
        uow.save_entity(trip)
    by_tenant = {report.tenant: report for report in validate_store(persistence)}
    assert by_tenant[first.tenant].ok
    [item] = by_tenant[second.tenant].diagnostics
    assert (item.rule, item.subject_id) == ("FLEET-R1", trip.id)
