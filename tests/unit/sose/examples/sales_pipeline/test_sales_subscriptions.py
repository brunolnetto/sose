"""The opt-in subscription lifecycle of the sales accounts (#963).

The lifecycle is a pure function of the signed contracts, the logical ``now`` and
seeded draws: these tests pin each rule with stub draws, then run the domain and
check that a canonical run records nothing and a configured one records durable,
replay-safe events with owner and provenance.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest
from pydantic import ValidationError

from sose.backends.simpy import SimPyBackend
from sose.domain.entity import Entity
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import (
    DEFAULT_CASES,
    SalesPipelineConfig,
    SubscriptionLifecycle,
)
from sose.examples.sales_pipeline.entities import SalesEntityError, validate_entity
from sose.examples.sales_pipeline.invariants import check_invariants
from sose.examples.sales_pipeline.reconcile import reconcile
from sose.examples.sales_pipeline.subscriptions import (
    MONTH,
    STREAM,
    SignedContract,
    SubscriptionRecordError,
    missing_events,
    timeline,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

T = datetime(2026, 1, 1, tzinfo=UTC)
LIFECYCLE = SubscriptionLifecycle(owner="org-1", churn_probability=0.2,
                                  contraction_probability=0.3, contraction_bp=2_500)


def _exact(at: datetime) -> datetime:
    return at


def _draws(*values: float):
    return lambda index: values[index]


def _contract(cid: str, at: datetime, amount: int = 12_000, term: int = 1) -> SignedContract:
    return SignedContract(cid, at, amount, term)


def _kinds(steps) -> list[tuple[str, datetime, int, tuple[str, ...]]]:
    return [(step.kind, step.at, step.mrr_minor, step.contract_ids) for step in steps]


def test_the_lifecycle_is_omitted_when_unset() -> None:
    assert SalesPipelineConfig().subscriptions is None
    assert "subscriptions" not in SalesPipelineConfig().model_dump(mode="json")
    configured = SalesPipelineConfig(subscriptions={"owner": "org-1"})
    assert configured.model_dump(mode="json")["subscriptions"]["owner"] == "org-1"


@pytest.mark.parametrize(("fields", "message"), [
    ({"owner": ""}, "at least 1 character"),
    ({"owner": "o", "churn_probability": 0.6, "contraction_probability": 0.5}, "exceeds 1"),
    ({"owner": "o", "contraction_bp": 10_000}, "less than 10000"),
])
def test_the_lifecycle_configuration_is_validated(fields, message) -> None:
    with pytest.raises(ValidationError, match=message):
        SubscriptionLifecycle(**fields)


def test_start_expansion_and_each_term_decision() -> None:
    # MRR = 12 000 / 12 = 1 000 (start), + 7 / 2 = 3.5 (expansion, exact).
    contracts = [_contract("c1", T, 12_000, 12), _contract("c2", T + MONTH, 7, 2)]
    year = 12 * MONTH
    draws = _draws(0.9, 0.3, 0.1)  # renewal, contraction (0.2 <= u < 0.5), churn
    steps = timeline(contracts, T + 3 * year, LIFECYCLE, draws, _exact)
    assert _kinds(steps) == [
        ("start", T, 1_000, ("c1",)),
        ("expansion", T + MONTH, Fraction(2_007, 2), ("c2",)),
        ("renewal", T + year, Fraction(2_007, 2), ()),
        ("contraction", T + 2 * year, Fraction(2_007, 2) * Fraction(3, 4), ()),
        ("churn", T + 3 * year, 0, ()),
    ]


def test_nothing_after_now_and_a_restart_after_churn() -> None:
    contracts = [_contract("c1", T), _contract("c2", T + 3 * MONTH, 6_000, 2)]
    assert timeline(contracts, T - timedelta(seconds=1), LIFECYCLE, _draws(), _exact) == ()
    steps = timeline(contracts, T + 3 * MONTH, LIFECYCLE, _draws(0.0), _exact)
    assert _kinds(steps) == [("start", T, 12_000, ("c1",)), ("churn", T + MONTH, 0, ()),
                             ("start", T + 3 * MONTH, 3_000, ("c2",))]


def test_contracts_signed_at_one_instant_are_one_event() -> None:
    contracts = [_contract("c1", T), _contract("c2", T, 1_000)]
    steps = timeline(contracts, T, LIFECYCLE, _draws(), _exact)
    assert _kinds(steps) == [("start", T, 13_000, ("c1", "c2"))]


def test_a_contract_signed_at_a_term_decision_renews_without_a_draw() -> None:
    contracts = [_contract("c1", T), _contract("c2", T + MONTH, 1_000)]
    steps = timeline(contracts, T + 2 * MONTH, LIFECYCLE, _draws(0.95), _exact)
    assert _kinds(steps) == [("start", T, 12_000, ("c1",)),
                             ("expansion", T + MONTH, 13_000, ("c2",)),
                             ("renewal", T + 2 * MONTH, 13_000, ())]


def test_an_uneven_contract_accrues_exactly_its_amount_over_its_term() -> None:
    # 100 001 over 12 months: rounding the MRR up would accrue 8 334 x 12 = 100 008.
    steps = timeline([_contract("c1", T, 100_001, 12)], T, LIFECYCLE, _draws(), _exact)
    assert steps[0].mrr_minor == Fraction(100_001, 12)
    assert steps[0].mrr_minor * 12 == 100_001
    lowered = timeline([_contract("c1", T, 1)], T + MONTH, LIFECYCLE, _draws(0.3), _exact)
    assert [(step.kind, step.mrr_minor) for step in lowered] == [
        ("start", 1), ("contraction", Fraction(3, 4))]


def test_a_term_decision_waits_for_the_next_tick_without_drifting() -> None:
    day = timedelta(days=1)

    def tick(at: datetime) -> datetime:
        return T + -(-(at - T) // day) * day

    steps = timeline([_contract("c1", T)], T + 2 * MONTH + day, LIFECYCLE,
                     _draws(0.9, 0.9), tick)
    assert [step.at for step in steps] == [T, tick(T + MONTH), tick(T + 2 * MONTH)]
    assert steps[1].at > T + MONTH


def test_a_recorded_event_is_never_rewritten() -> None:
    def event(mrr: int) -> Entity:
        return Entity(id="e", entity_type=v.SUBSCRIPTION_EVENT, state="pending", created_at=T,
                      updated_at=T, attributes={"account_id": "a", "sequence": 0,
                                                "kind": "start", "mrr_minor_numerator": mrr,
                                                "mrr_minor_denominator": 1,
                                                "contract_ids": ["c1"]})

    assert missing_events({}, [event(5)])[0].id == "e"
    assert missing_events({"e": event(5)}, [event(5)]) == []
    with pytest.raises(SubscriptionRecordError, match="recorded otherwise"):
        missing_events({"e": event(5)}, [event(6)])


def test_a_subscription_event_is_validated() -> None:
    attributes = {"pipeline_id": "p", "account_id": "a", "sequence": 0, "kind": "start",
                  "mrr_minor_numerator": 5, "mrr_minor_denominator": 1, "currency": "USD", "contract_ids": ["c"], "owner": "o",
                  "provenance": "x"}
    entity = Entity(id="e", entity_type=v.SUBSCRIPTION_EVENT, state="pending", created_at=T,
                    updated_at=T, attributes=attributes)
    assert validate_entity(entity) is entity
    entity.attributes = {**attributes, "contract_ids": [""], "kind": "pause",
                         "mrr_minor_denominator": 0}
    with pytest.raises(SalesEntityError,
                       match=r"\['contract_ids', 'kind', 'mrr_minor_denominator'\]"):
        validate_entity(entity)


# --- the domain run -------------------------------------------------------------------------

JOB = "ue-sales"  # its account ids draw every kind of event within TICKS
TICKS = 80
CONFIG = {
    "start_at": T.isoformat(),
    "cases": [{**case.model_dump(mode="json"), "term_months": 1} for case in DEFAULT_CASES],
    "subscriptions": {"owner": "org-1", "provenance": "billing system of record",
                      "churn_probability": 0.2, "contraction_probability": 0.45},
}


def _run(store, config: dict, ticks: int = TICKS) -> SimulationJob:
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config)
    for index in range(ticks):
        job.run_tick(trigger_id=f"subs-{index}")
    return job


def _events(store) -> list[Entity]:
    return sorted((entity for entity in store.entities()
                   if entity.entity_type == v.SUBSCRIPTION_EVENT),
                  key=lambda entity: (entity.attributes["account_id"],
                                      entity.attributes["sequence"]))


@pytest.fixture(scope="module")
def configured():
    store = MemoryPersistence()
    return store, _run(store, CONFIG)


def test_a_canonical_run_records_no_subscription() -> None:
    store = MemoryPersistence()
    _run(store, {}, ticks=30)
    assert _events(store) == []


def test_a_configured_run_records_each_accounts_lifecycle(configured) -> None:
    store, _ = configured
    account_a = identity.account_id(JOB, "account-a")
    by_account: dict[str, list[tuple[str, int]]] = {}
    for entity in _events(store):
        attributes = entity.attributes
        assert (attributes["owner"], attributes["provenance"]) == (
            "org-1", "billing system of record")
        assert attributes["pipeline_id"] == JOB and attributes["currency"] == "USD"
        by_account.setdefault(attributes["account_id"], []).append(
            (attributes["kind"], Fraction(attributes["mrr_minor_numerator"],
                                          attributes["mrr_minor_denominator"])))
    # account-a signs 4 050 000 (start), then its expansion 1 500 000 (both 1-month terms).
    assert by_account[account_a][:2] == [("start", 4_050_000), ("expansion", 5_550_000)]
    assert {kind for events in by_account.values() for kind, _ in events} == set(
        v.SUBSCRIPTION_KINDS)
    assert len(by_account) == 2  # the two won accounts; lost and disqualified never subscribe
    assert check_invariants(store, JOB) == ()


def test_a_replayed_reconciliation_records_nothing_new(configured) -> None:
    store, job = configured
    before = [(entity.id, entity.version) for entity in _events(store)]
    position = store.simulation_position(owner_id=JOB)
    definition = metric_domain_catalog().get(v.DOMAIN_NAME)
    config = SalesPipelineConfig.model_validate(CONFIG)
    _, engine = definition.build_runtime(store, config, position.logical_time,
                                         position.logical_tick, owner_id=JOB)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    reconcile(store, engine, backend, config, job.state().bootstrap_state)
    assert [(entity.id, entity.version) for entity in _events(store)] == before


def test_the_draws_are_counter_draws_of_their_own_stream(configured) -> None:
    from sose.core.randomness import CounterRandomSource

    store, _ = configured
    account_c = identity.account_id(JOB, "account-c")
    decisions = [entity for entity in _events(store)
                 if entity.attributes["account_id"] == account_c
                 and not entity.attributes["contract_ids"]]
    source = CounterRandomSource(root_seed=SalesPipelineConfig().random_seed)
    first = source.uniform(stream=STREAM, entity_id=account_c, mechanism="term_decision")
    expected = "churn" if first < 0.2 else "contraction" if first < 0.65 else "renewal"
    assert decisions[0].attributes["kind"] == expected


def test_the_events_are_durable_across_a_restart(configured, tmp_path) -> None:
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    def snapshot(store) -> list[tuple]:
        return [(entity.id, entity.created_at, entity.attributes) for entity in _events(store)]

    path = tmp_path / "subscriptions.sqlite"
    first = SQLiteIncrementalPersistence(path)
    _run(first, CONFIG, ticks=40)
    first.close()
    restarted = SQLiteIncrementalPersistence(path)
    try:
        job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                            persistence=restarted,
                            backend_factory=lambda at: SimPyBackend(origin=at))
        for index in range(40, TICKS):
            job.run_tick(trigger_id=f"subs-{index}")
        assert snapshot(restarted) == snapshot(configured[0])
    finally:
        restarted.close()
