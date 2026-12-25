"""#1028: the supplier population's configuration and contract choice."""
from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.examples.p2p.config import P2PConfig
from sose.examples.p2p.definition import definition
from sose.examples.p2p.population import choose_contract
from sose.examples.p2p.population_config import SupplierPopulation
from sose.examples.warehouse_management.network_config import WarehouseNetwork

T0 = datetime(2026, 1, 1, tzinfo=UTC)
SUPPLIERS = [{"supplier": "s1", "name": "One"}, {"supplier": "s2", "name": "Two"}]
TEE = {"supplier": "s1", "sku": "tee", "unit_price_minor": 100, "currency": "BRL", "lead_time": "PT2H"}
CONTRACTS = [TEE, {**TEE, "supplier": "s2", "unit_price_minor": 90},
             {**TEE, "sku": "mug", "valid_to": (T0 + timedelta(hours=2)).isoformat()},
             {**TEE, "sku": "mug", "supplier": "s2", "valid_from": (T0 + timedelta(hours=2)).isoformat()}]
POPULATION = {"suppliers": SUPPLIERS, "contracts": CONTRACTS}


def test_the_population_is_omitted_from_the_canonical_configuration():
    canonical = P2PConfig()
    assert "population" not in canonical.model_dump(mode="json")
    assert "population" not in canonical.model_dump_json()
    assert definition.describe_config()["defaults"]["population"] is None
    assert "purchasing" not in WarehouseNetwork().model_dump(mode="json")
    opted = P2PConfig(population={})
    dumped = opted.model_dump(mode="json")["population"]
    assert [s["supplier"] for s in dumped["suppliers"]] == ["acme", "globex", "initech"]
    assert P2PConfig.model_validate_json(opted.model_dump_json()) == opted
    assert WarehouseNetwork(purchasing="p2p").model_dump(mode="json")["purchasing"] == "p2p"


def test_the_default_population_has_a_sku_with_two_suppliers_at_once():
    population = SupplierPopulation()
    assert len(population.in_force("tee", T0)) == 2
    assert all(isinstance(c.unit_price_minor, int) for c in population.contracts)


@pytest.mark.parametrize("change", [
    {"suppliers": []},
    {"suppliers": [*SUPPLIERS, SUPPLIERS[0]]},
    {"suppliers": [{"supplier": "S1", "name": "x"}]},
    {"contracts": []},
    {"contracts": [{**TEE, "supplier": "zz"}]},
    {"contracts": [{**TEE, "valid_from": T0.isoformat(), "valid_to": T0.isoformat()}]},
    {"contracts": [{**TEE, "valid_from": "2026-01-01T00:00:00"}]},
    {"contracts": [TEE, {**TEE, "valid_from": T0.isoformat()}]},
    {"contracts": [{**TEE, "valid_to": (T0 + timedelta(hours=3)).isoformat()},
                   {**TEE, "valid_from": (T0 + timedelta(hours=2)).isoformat()}]},
    {"contracts": [{**TEE, "valid_from": T0.isoformat()}, {**TEE, "valid_to": (T0 + timedelta(hours=1)).isoformat()}]},
    {"contracts": [{**TEE, "currency": "brl"}]},
    {"contracts": [{**TEE, "unit_price_minor": 0}]},
    {"contracts": [{**TEE, "unit_price_minor": 1.5}]},
    {"contracts": [{**TEE, "lead_time": "PT0S"}]},
])
def test_inconsistent_populations_are_rejected(change):
    with pytest.raises(ValidationError):
        SupplierPopulation(**{**POPULATION, **change})


def test_contracts_of_one_supplier_and_sku_may_follow_each_other():
    switch = (T0 + timedelta(hours=2)).isoformat()
    population = SupplierPopulation(suppliers=SUPPLIERS, contracts=[
        {**TEE, "valid_to": switch}, {**TEE, "valid_from": switch, "unit_price_minor": 120}])
    assert [c.unit_price_minor for _, c in population.in_force("tee", T0 + timedelta(hours=2))] == [120]
    assert [c.unit_price_minor for _, c in population.in_force("tee", T0)] == [100]


@pytest.mark.parametrize("field, value", [("quantity", 5.0), ("receipt_outcome", "partial"),
                                          ("auto_consume_inventory", False)])
def test_happy_path_fields_are_refused_with_a_population(field, value):
    with pytest.raises(ValidationError, match=f"population ignores {field}"):
        P2PConfig(population={}, **{field: value})
    assert getattr(P2PConfig(**{field: value}), field) == value


@pytest.mark.parametrize("field", ["supplier_lead_time_min", "supplier_lead_time_max"])
def test_a_purchased_network_refuses_its_own_supplier_lead_time(field):
    with pytest.raises(ValidationError, match=f"purchasing='p2p' ignores {field}"):
        WarehouseNetwork(purchasing="p2p", **{field: "PT48H"})
    assert WarehouseNetwork(**{field: "PT48H"}).purchasing is None


def test_a_purchase_is_made_only_under_a_contract_in_force():
    population = SupplierPopulation(**POPULATION)
    switch = T0 + timedelta(hours=2)
    assert choose_contract(population, 1, "r", "mug", switch - timedelta(seconds=1)).supplier == "s1"
    assert choose_contract(population, 1, "r", "mug", switch).supplier == "s2"
    assert choose_contract(population, 1, "r", "hoodie", T0) is None
    drawn = Counter(choose_contract(population, 7, f"r{i}", "tee", T0).supplier for i in range(200))
    assert set(drawn) == {"s1", "s2"} and min(drawn.values()) > 60
    assert choose_contract(population, 7, "r3", "tee", T0) == choose_contract(population, 7, "r3", "tee", T0)
