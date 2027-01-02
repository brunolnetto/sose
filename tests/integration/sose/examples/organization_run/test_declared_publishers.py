"""#1078: a declared publisher emits the contract its declaration names.

Static admission compares a contract's name and version with the ones its
publisher's module declares. That proves the contract of a module that declares
one, not which of two a module's publishers emits: P2P's goods receipts and
purchase declines (``p2p.receipt_handoff``), its material receipts and declines
(``p2p.requisition_handoff``), and Subscription / SaaS's activations and churns
(``subscription_saas.subscription_handoff``, #1079). Each declared publisher of such a module runs here
once on a small run, of the Warehouse Management and P2P pair (#1028) or of the
procured plant (#1077) or of the short digital chain, and every message it returns must be of its declaration's
contract.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from importlib import import_module, resources
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples import procured_manufacturing
from sose.examples.organization_run import load_contract
from sose.examples.organization_run.admission import _published
from sose.examples.organization_run.declaration import resolve
from sose.examples.p2p.definition import definition as p2p_definition
from sose.examples.warehouse_management.definition import definition as management_definition
from sose.examples.warehouse_management.replenishment_handoff import publish_replenishments
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.support import digital_service as digital_run
from tests.support import procured_manufacturing as plant_run

CONTRACTS = Path(str(resources.files("sose.examples.organizations"))) / "contracts"
# The contracts whose publisher's module declares more than one: admission cannot tell them apart.
SHARED = sorted(path.stem for path in CONTRACTS.glob("*.toml")
                if len(_published(import_module(load_contract(path.stem).publish.partition(":")[0]))) > 1)

T0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
# Two empty positions reorder at once: the tee is bought and received; the hoodie, under
# contract only from the third hour, is declined first.
NETWORK = {"warehouses": [{"name": "a", "country": "BR"}], "routes": [], "adjustment_probability": 0.0,
           "purchasing": "p2p",
           "stock": [{"warehouse": "a", "sku": sku, "opening": 0, "reorder_point": 0, "reorder_quantity": 2}
                     for sku in ("tee", "hoodie")]}
TEE = {"supplier": "s1", "sku": "tee", "unit_price_minor": 105, "currency": "BRL", "lead_time": "PT1H30M"}
POPULATION = {"suppliers": [{"supplier": "s1", "name": "One"}],
              "contracts": [TEE, {**TEE, "sku": "hoodie", "valid_from": (T0 + timedelta(hours=3)).isoformat()}]}


def _pair(publishers: dict[str, object]) -> None:
    """The network and the supplier population of #1028, its receipts and declines by their declared publishers."""
    store = MemoryPersistence()
    network, p2p = (SimulationJob(job_id=job_id, definition=definition, persistence=store,
                                  backend_factory=lambda at: SimPyBackend(origin=at))
                    for job_id, definition in (("wm", management_definition), ("p2p", p2p_definition)))
    p2p.initialize({"start_at": T0.isoformat(), "population": POPULATION})
    network.initialize({"network": NETWORK})
    for index in range(5):
        publish_replenishments(store, owner_id="wm", until=network.state().logical_time)
        p2p.run_trigger(trigger_id=f"t{index}:p2p")
        for contract in ("p2p.goods_received", "p2p.purchase_declined"):
            publishers[contract](store, owner_id="p2p", until=p2p.state().logical_time)
        network.run_trigger(trigger_id=f"t{index}")


def _plant(publishers: dict[str, object]) -> None:
    """The procured plant, received and then declined, its outcomes by their declared publishers."""
    later = (T0 + timedelta(days=90)).isoformat()
    declined = {**plant_run.POPULATION, "contracts": [{**plant_run.POPULATION["contracts"][0], "valid_from": later}]}
    for population, triggers in ((plant_run.POPULATION, plant_run.TRIGGERS), (declined, 4)):
        with pytest.MonkeyPatch.context() as patch:
            for name, contract in (("publish_material_receipts", "p2p.material_received"),
                                   ("publish_material_declines", "p2p.material_declined")):
                patch.setattr(procured_manufacturing, name, publishers[contract])
            plant_run.run(MemoryPersistence(), population=population, triggers=triggers)


def _digital(publishers: dict[str, object]) -> None:
    """The short digital chain (#1079), its activations and churns by their declared publishers."""
    from sose.examples.digital_service import organization

    with pytest.MonkeyPatch.context() as patch:
        for name, contract in (("publish_activations", "subscription_saas.subscription_activated"),
                               ("publish_churns", "subscription_saas.subscription_churned")):
            patch.setattr(organization, name, publishers[contract])
        digital_run.run(MemoryPersistence(), triggers=digital_run.SHORT_TRIGGERS, profile=digital_run.SHORT)


@pytest.fixture(scope="module")
def emitted():
    """Contract -> the ``(name, version)`` of every message its declared publisher returned in the runs."""
    found: dict[str, set] = {name: set() for name in SHARED}

    def recording(name):
        function = resolve(load_contract(name).publish)

        def publish(*args, **kwargs):
            messages = function(*args, **kwargs)
            found[name].update((m.contract_name, m.contract_version) for m in messages)
            return messages
        return publish

    publishers = {name: recording(name) for name in SHARED}
    _pair(publishers)
    _plant(publishers)
    _digital(publishers)
    return found


def test_the_contracts_admission_cannot_tell_apart_are_p2ps_receipts_and_declines():
    assert SHARED == ["p2p.goods_received", "p2p.material_declined", "p2p.material_received",
                      "p2p.purchase_declined", "subscription_saas.subscription_activated",
                      "subscription_saas.subscription_churned"]


@pytest.mark.parametrize("name", SHARED)
def test_a_declared_publisher_emits_its_declared_contract(emitted, name):
    contract = load_contract(name)
    assert emitted[name] == {(contract.name, contract.version)}
