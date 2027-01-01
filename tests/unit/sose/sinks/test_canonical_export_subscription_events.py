"""#1034: the opt-in subscription events of a sales_pipeline run, exported.

The events are the generic ``entity.sales_subscription_event`` dataset, typed by
the domain's ``when_observed`` declarations. A consumer that reads only the
exported files (JSON, ``Fraction``, ``datetime``: no SOSE import) reproduces the
exact accrued revenue that ``sose.unit_economics`` computes from the store, and a
run without the feature exports byte for byte what it exported before.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline.config import DEFAULT_CASES
from sose.examples.sales_pipeline.definition import SUBSCRIPTION_EXPORT_ATTRIBUTES
from sose.examples.sales_pipeline.vocabulary import SUBSCRIPTION_EVENT
from sose.export.attributes import WHEN_OBSERVED
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_run
from sose.sinks.canonical_export.bindings import (
    check_published_bindings,
    partition_bindings,
    write_bindings,
)
from sose.sinks.canonical_export.contracts import check_published_contracts, write_contracts
from sose.sinks.canonical_export.producer import export_job
from sose.unit_economics import Window
from sose.unit_economics.sources import sales_subscriptions
from sose.unit_economics.subscriptions import accrued_minor

JOB = "ue-sales"  # the account ids of this job draw every kind of event (#963 feed test)
START = datetime(2026, 1, 1, tzinfo=UTC)
TICKS = 90  # daily ticks, observed through 1 April: every kind of event occurs
CONFIG = {
    "start_at": START.isoformat(),
    # 1-month terms, but account-a's expansion contract spreads over 7 months, so its MRR
    # from the expansion on is a fraction of a minor unit (denominator 7).
    "cases": [{**case.model_dump(mode="json"), "term_months": 7 if index == 5 else 1}
              for index, case in enumerate(DEFAULT_CASES)],
    "subscriptions": {"owner": "org-1", "churn_probability": 0.2,
                      "contraction_probability": 0.45},
}
DATASET = f"entity.{SUBSCRIPTION_EVENT}"
WINDOWS = (Window(START, datetime(2026, 4, 1, tzinfo=UTC)), Window.month("2026-01"),
           Window.month("2026-02"), Window.month("2026-03"),
           Window(datetime(2026, 1, 20, 7, tzinfo=UTC), datetime(2026, 3, 3, 13, tzinfo=UTC)))


def _run(config: dict, ticks: int) -> SimulationJob:
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get("sales_pipeline"),
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config)
    for index in range(ticks):
        job.run_tick(trigger_id=f"export-subs-{index}")
    return job


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    job = _run(CONFIG, TICKS)
    root = tmp_path_factory.mktemp("subscriptions")
    return job, export_job(job, root / "export").path, root


# -- The consumer: exported files only ------------------------------------------------

MONTH_SECONDS = 2_629_746  # the month of an MRR: a twelfth of 365.2425 days (docs)


def _rows(partition: Path) -> list[dict]:
    manifest = json.loads((partition / "manifest.json").read_text("utf-8"))
    entry = next(item for item in manifest["datasets"] if item["name"] == DATASET)
    lines = (partition / entry["path"]).read_text("utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _seconds(delta: timedelta) -> Fraction:
    return Fraction(delta // timedelta(microseconds=1), 1_000_000)


def _consumer_accrued(rows: list[dict], account: str, start: datetime, end: datetime) -> Fraction:
    """MRR x time at that rate inside [start, end), in months, from the exported rows."""
    events = sorted((row for row in rows if row["account_id"] == account),
                    key=lambda row: row["sequence"])
    times = [datetime.fromisoformat(row["created_at"]) for row in events]
    total = Fraction(0)
    for row, at, until in zip(events, times, [*times[1:], None], strict=True):
        low, high = max(at, start), end if until is None else min(until, end)
        if high > low:
            mrr = Fraction(row["mrr_minor_numerator"], row["mrr_minor_denominator"])
            total += mrr * _seconds(high - low)
    return total / MONTH_SECONDS


# -- Tests ------------------------------------------------------------------------------


def test_the_mrr_is_exported_as_two_exact_integers(exported) -> None:
    _, partition, _ = exported
    rows = _rows(partition)
    assert {row["kind"] for row in rows} == {"start", "renewal", "expansion", "contraction",
                                             "churn"}
    for row in rows:
        assert type(row["mrr_minor_numerator"]) is int
        assert type(row["mrr_minor_denominator"]) is int and row["mrr_minor_denominator"] > 0
        assert (row["mrr_minor_numerator"] == 0) == (row["kind"] == "churn")
    assert any(row["mrr_minor_denominator"] > 1 for row in rows)  # a fractional minor unit


def test_a_consumer_reproduces_the_exact_accrued_revenue(exported) -> None:
    job, partition, _ = exported
    rows = _rows(partition)
    facts = sales_subscriptions(job.persistence, JOB)
    assert {row["account_id"] for row in rows} == set(facts.accounts)
    for window in WINDOWS:
        for account in facts.accounts:
            expected = accrued_minor(facts.timeline(account), window)
            found = _consumer_accrued(rows, account, window.start, window.end)
            assert isinstance(found, Fraction) and found == expected, (window, account)
    horizon = WINDOWS[0]
    assert sum((_consumer_accrued(rows, account, horizon.start, horizon.end)
                for account in facts.accounts), Fraction(0)).denominator > 1  # not rounded


def test_the_columns_are_typed_bound_and_contracted(exported) -> None:
    job, partition, root = exported
    declared = job.definition.export_attributes
    assert all(column.emit == WHEN_OBSERVED for column in declared)
    manifest = json.loads((partition / "manifest.json").read_text("utf-8"))
    entry = next(item for item in manifest["datasets"] if item["name"] == DATASET)
    schema = {column["name"]: column for column in entry["columns"]}
    for column in SUBSCRIPTION_EXPORT_ATTRIBUTES:
        assert schema[column.name]["type"] == column.type, column.name
    bindings, contracts = root / "bindings.json", root / "contracts"
    document = write_bindings(partition, bindings, declared)
    write_contracts(partition, contracts, bindings)
    check_published_bindings(bindings, partition)
    check_published_contracts(contracts, bindings, partition)
    dataset = next(item for item in document["datasets"] if item["name"] == DATASET)
    bound = {item["column"]: item for item in dataset["bindings"]}
    for column in SUBSCRIPTION_EXPORT_ATTRIBUTES:
        assert bound[column.name]["value_kind"] == column.value_kind, column.name
        assert bound[column.name]["meaning"] == column.meaning, column.name
    assert (contracts / f"{DATASET}.odcs.yaml").is_file()


def _tree(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file()}


def test_a_run_without_subscriptions_exports_as_before(tmp_path) -> None:
    job = _run({"start_at": START.isoformat()}, 20)
    declared = export_job(job, tmp_path / "declared")
    before = export_run(job.persistence, job.domain_persistence, job_id=JOB,
                        root=tmp_path / "before")
    assert DATASET not in declared.manifest.schemas()
    assert _tree(tmp_path / "declared") == _tree(tmp_path / "before")
    assert partition_bindings(declared.path, job.definition.export_attributes) == (
        partition_bindings(before.path, ()))


def _crashed_run(monkeypatch) -> SimulationJob:
    """The configured run, but the first tick that saves events crashes before ``record``."""
    from sose.examples.sales_pipeline import subscriptions

    record = subscriptions.record_pending

    def crash(engine, expected) -> None:
        if any(engine.persistence.entity(SUBSCRIPTION_EVENT, item.id).state == "pending"
               for item in expected):
            raise RuntimeError("crash after the events were saved")
        record(engine, expected)

    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get("sales_pipeline"),
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(CONFIG)
    monkeypatch.setattr(subscriptions, "record_pending", crash)
    index = 0
    while True:
        try:
            job.run_tick(trigger_id=f"export-subs-{index}")
        except RuntimeError:
            break
        index += 1
    monkeypatch.undo()
    pending = [item for item in job.persistence.entities()
               if item.entity_type == SUBSCRIPTION_EVENT]
    assert pending and {item.state for item in pending} == {"pending"}
    job.run_tick(trigger_id=f"export-subs-{index}", recover=True)
    for later in range(index + 1, TICKS):
        job.run_tick(trigger_id=f"export-subs-{later}")
    return job


def test_a_crash_before_record_exports_as_the_uncrashed_run(exported, monkeypatch,
                                                              tmp_path) -> None:
    _, partition, _ = exported
    crashed = export_job(_crashed_run(monkeypatch), tmp_path).path
    assert _tree(partition) and _tree(crashed) == _tree(partition)


def test_the_recorded_events_survive_a_sqlite_restart(exported, tmp_path) -> None:
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    _, partition, _ = exported
    path = tmp_path / "subscriptions.sqlite"

    def job_on(store) -> SimulationJob:
        return SimulationJob(job_id=JOB, definition=metric_domain_catalog().get("sales_pipeline"),
                             persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))

    first = SQLiteIncrementalPersistence(path)
    job = job_on(first)
    job.initialize(CONFIG)
    for index in range(40):
        job.run_tick(trigger_id=f"export-subs-{index}")
    first.close()
    restarted = SQLiteIncrementalPersistence(path)
    try:
        job = job_on(restarted)
        for index in range(40, TICKS):
            job.run_tick(trigger_id=f"export-subs-{index}")
        assert _rows(export_job(job, tmp_path / "export").path) == _rows(partition)
    finally:
        restarted.close()
