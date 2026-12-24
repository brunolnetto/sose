"""#737: workload mode of the Storefront domain (ADR-0012, TRD-0007)."""
from __future__ import annotations

import os
from collections import Counter
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.storefront import workload as store_workload
from sose.examples.storefront.config import ORIGIN
from sose.examples.storefront.foundation import CART, CHECKOUT, ORDER, SESSION, session_id
from sose.examples.storefront.ground_truth import assess_storefront_job, expected_cart_add
from sose.examples.storefront.invariants import violations
from sose.examples.storefront.workload_chart import CASE_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import assess_job
from tests.support.storefront import COMPRESSED, WORKLOAD, data, job, of_type, run, transitions

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 36  # three hours of five-minute ticks


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    current = run(store, config=COMPRESSED, ticks=TICKS, workload=WORKLOAD)
    return store, current


def _visits(store):
    return sorted(of_type(store, CASE_TYPE), key=lambda e: e.attributes["workload_index"])


def test_the_domain_is_admitted_by_the_metric_catalog_only():
    assert "storefront" in metric_domain_catalog().names()
    assert "storefront" not in builtin_catalog().names()


def test_every_visit_starts_its_session_at_the_next_boundary_with_a_view(reference):
    store, _ = reference
    visits = _visits(store)
    assert len(visits) > 30
    for visit in visits:
        arrived = datetime.fromisoformat(visit.attributes["arrived_at"])
        assert transitions(store, visit.id)[0] == ("arrive", arrived)
        start = transitions(store, session_id(visit.id))[:2]
        assert [t for t, _ in start] == ["start", "view"]
        assert arrived <= start[0][1] < arrived + timedelta(minutes=5)
        assert (start[0][1] - ORIGIN) % timedelta(minutes=5) == timedelta(0)


def test_paths_vary_and_every_departed_visit_has_an_ended_session(reference):
    store, _ = reference
    triggers = Counter(t for v in _visits(store) for t, _ in transitions(store, v.id))
    assert {"view_product", "add_to_cart", "leave", "checkout", "submit_payment", "authorize",
            "keep_order", "remove_item", "abandon_cart"} <= set(triggers)
    for visit in _visits(store):
        if visit.state == "departed":
            assert store.entity(SESSION, session_id(visit.id)).state == "ended"
    assert {c.state for c in of_type(store, CHECKOUT)} >= {"completed", "abandoned"}
    assert {c.state for c in of_type(store, CART)} == {"converted", "abandoned"}
    assert "delivered" in {o.state for o in of_type(store, ORDER)}
    assert violations(store) == []


def test_the_limited_sku_binds_the_population():
    store = MemoryPersistence()
    skus = [{"key": "tee", "unit_price_minor": 2500, "allocation": 1000, "weight": 1.0},
            {"key": "poster", "unit_price_minor": 3000, "allocation": 2, "weight": 3.0}]
    run(store, config={**COMPRESSED, "skus": skus, "sessions": []}, ticks=TICKS, workload=WORKLOAD)
    assert sum(1 for c in of_type(store, CHECKOUT) if c.state == "completed"
               and any(sku == "poster" for sku, _q, _p in c.attributes["lines"])) <= 2
    assert violations(store) == []
    refused = [c for c in of_type(store, CHECKOUT) if c.state == "unavailable"]
    assert refused and {c.attributes["reason"] for c in refused} == {"out_of_stock"}
    assert all(any(sku == "poster" for sku, _q, _p in c.attributes["lines"]) for c in refused)


def test_a_run_is_reproducible_and_equal_when_restarted_at_every_trigger(reference):
    store, _ = reference
    again, restarted = MemoryPersistence(), MemoryPersistence()
    run(again, config=COMPRESSED, ticks=TICKS, workload=WORKLOAD)
    run(restarted, config=COMPRESSED, ticks=TICKS, workload=WORKLOAD, restart=True)
    assert data(again) == data(store)
    assert data(restarted) == data(store)


def test_a_crash_after_the_decisions_recovers_without_deciding_again(reference, monkeypatch):
    store, _ = reference
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(COMPRESSED, workload=WORKLOAD)
    original, crashed = store_workload._Visit.choose, []

    def crash_after_choosing(self, persistence, session, index):
        chosen = original(self, persistence, session, index)
        if index >= 1 and self.case_id not in crashed:
            crashed.append(self.case_id)
            raise RuntimeError("process died after the decisions")
        return chosen

    monkeypatch.setattr(store_workload._Visit, "choose", crash_after_choosing)
    for index in range(TICKS):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(recovered), True
    assert len(crashed) > 20
    assert data(recovered) == data(store)


def test_generic_invariants_and_decision_claims_hold(reference):
    _, current = reference
    results = assess_job(current)
    assert all(r.passed for r in results if r.claim.claim.claim_id.startswith("workload.invariant"))
    assert not [r for r in results if r.passed is False]


@pytest.fixture(scope="module")
def population():
    store = MemoryPersistence()
    workload = {"arrival": {"kind": "poisson", "rate": 90.0, "per": "PT1H"}, "horizon": {"until": "PT5H"}}
    current = run(store, config={**COMPRESSED, "tick_step": "PT10M", "step_interval": "PT10M"},
                  ticks=60, workload=workload)
    return store, current


def test_mechanistic_claims_are_eligible_and_pass(population):
    store, current = population
    claims = {r.claim.claim.target_name: r for r in assess_storefront_job(current)}
    eligible = {name for name, r in claims.items() if r.eligible}
    assert eligible == {"ecommerce.cart_add_rate", "ecommerce.return_rate",
                        "storefront.payment_authorization_rate"}
    assert all(claims[name].passed for name in eligible)
    assert claims["ecommerce.cart_add_rate"].claim.claim.expected == pytest.approx(
        0.25 / 0.45 * (1 - 0.55 ** 29))
    assert claims["ecommerce.return_rate"].claim.claim.expected == pytest.approx(0.12 / 0.94)
    cancellation = claims["storefront.order_cancellation_rate"]
    assert cancellation.claim.claim.expected == pytest.approx(0.06) and "below the minimum" in cancellation.detail
    assert claims["ecommerce.purchasers"].detail == "derived downstream from the export (ADR-0023), not by SOSE"
    assert claims["ecommerce.refund_rate"].detail == "not derivable by this domain"
    assert violations(store) == []


def test_a_biased_measurement_fails_its_claim(population, monkeypatch):
    from sose.examples.storefront import ground_truth

    _, current = population
    original = ground_truth.compute

    def biased(records, **kwargs):
        results = original(records, **kwargs)
        rate = results["storefront.payment_authorization_rate"]
        results["storefront.payment_authorization_rate"] = type(rate)(rate.metric_id, "value", 0.5,
                                                                      rate.sample_size)
        return results

    monkeypatch.setattr(ground_truth, "compute", biased)
    claim = next(r for r in assess_storefront_job(current)
                 if r.claim.claim.target_name == "storefront.payment_authorization_rate")
    assert claim.passed is False and "observed 0.5000" in claim.detail


def test_an_open_session_makes_the_cart_add_claim_ineligible():
    store = MemoryPersistence()
    current = run(store, config=COMPRESSED, ticks=12, workload=WORKLOAD)
    assert any(s.state == "browsing" for s in of_type(store, SESSION))
    claim = next(r for r in assess_storefront_job(current) if r.claim.claim.target_name == "ecommerce.cart_add_rate")
    assert claim.passed is None and "still open" in claim.detail


def test_without_leave_or_add_a_session_times_out_after_its_last_step():
    store = MemoryPersistence()
    forced = {**WORKLOAD, "horizon": {"until": "PT20M"},
              "decisions": {"browse": {"view_product": 1.0, "add_to_cart": 0.0, "leave": 0.0}}}
    run(store, config={**COMPRESSED, "session_timeout_steps": 4, "sessions": []}, ticks=12, workload=forced)
    for session in of_type(store, SESSION):
        steps = transitions(store, session.id)
        assert [t for t, _ in steps] == ["start", "view", "view", "view", "view", "end"]
        assert steps[-1][1] - steps[0][1] == timedelta(minutes=20)
    assert expected_cart_add({"add_to_cart": 0.0, "leave": 0.0, "view_product": 1.0}, 4) == 0.0


def test_weight_overrides_force_a_buying_path():
    store = MemoryPersistence()
    forced = {**WORKLOAD, "horizon": {"until": "PT30M"}, "decisions": {
        "browse": {"view_product": 0.0, "add_to_cart": 1.0, "leave": 0.0},
        "cart": {"keep_browsing": 0, "add_viewed": 0, "remove_item": 0, "checkout": 1.0, "abandon_cart": 0},
        "pay": {"submit_payment": 1.0, "abandon_checkout": 0.0},
        "authorization": {"authorize": 1.0, "decline": 0.0},
        "after_purchase": {"keep_order": 1.0, "cancel_order": 0.0, "return_order": 0.0}}}
    skus = [{"key": "tee", "unit_price_minor": 2500, "allocation": 1000}]
    run(store, config={**COMPRESSED, "skus": skus, "sessions": []}, ticks=14, workload=forced)
    sessions = of_type(store, SESSION)
    assert sessions and all(s.state == "ended" for s in sessions)
    for session in sessions:
        assert [t for t, _ in transitions(store, session.id)] == ["start", "view", "end"]
    assert len(of_type(store, ORDER)) == len(sessions)


def test_the_canonical_charts_are_untouched_and_visits_use_their_own_type(reference):
    store, _ = reference
    assert not [s for s in of_type(store, SESSION) if "case_id" not in s.attributes]
    canonical = MemoryPersistence()
    run(canonical, ticks=4)
    assert CASE_TYPE not in {e.entity_type for e in canonical.entities()}


def test_an_undeclared_attribute_is_refused():
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        job(MemoryPersistence()).initialize(COMPRESSED, workload={**WORKLOAD, "attributes": {
            "basket_size": {"kind": "constant", "value": 3}}})


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "storefront_workload.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sfw_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_population_as_memory(tmp_path, factory):
    # A smaller population: a PostgreSQL transaction reloads the whole namespace.
    workload, ticks = {**WORKLOAD, "horizon": {"until": "PT1H"}}, 24
    store = MemoryPersistence()
    run(store, config=COMPRESSED, ticks=ticks, workload=workload)
    durable = factory(tmp_path)
    try:
        run(durable, config=COMPRESSED, ticks=ticks, workload=workload, restart=True)
        assert len(of_type(durable, CASE_TYPE)) > 10
        assert data(durable) == data(store)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()


def test_a_claim_without_an_expectation_says_why():
    store = MemoryPersistence()
    only_cancel = {**WORKLOAD, "horizon": {"until": "PT20M"},
                   "decisions": {"after_purchase": {"keep_order": 0.0, "cancel_order": 1.0, "return_order": 0.0}}}
    current = run(store, config=COMPRESSED, ticks=8, workload=only_cancel)
    claim = next(r for r in assess_storefront_job(current) if r.claim.claim.target_name == "ecommerce.return_rate")
    assert claim.passed is None and "all zero" in claim.detail
