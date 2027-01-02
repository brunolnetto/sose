"""#1078: organizations, boundary contracts and domain references declared as data, and their admission."""

from __future__ import annotations

import json
import tomllib
from importlib import resources
from pathlib import Path

import pytest
from pydantic import ValidationError

from sose.cli import run_cli
from sose.examples.commerce_run import REFERENCES, CommerceRunConfig, load_config
from sose.examples.organization_run import (
    OrganizationDeclaration,
    admit,
    bundled_organizations,
    load_contract,
    load_domain,
    load_organization,
    load_run_config,
    organization_checks,
)
from sose.examples.organization_run.declaration import resolve
from tests.support.commerce_run import TINY
from tests.support.organization_run import CONFIG, DECLARATION

PACKAGE = Path(str(resources.files("sose.examples.organizations")))
MINIMAL = tomllib.loads(DECLARATION.read_text(encoding="utf-8"))


def _declare(**change) -> dict:
    return {**MINIMAL, **change}


def test_commerce_is_the_first_declared_organization_and_admits():
    assert "commerce" in bundled_organizations()
    organization = admit("commerce")
    assert organization.declaration is load_organization("commerce")
    assert [job.id for job in organization.declaration.job] == list(CommerceRunConfig.declaration.jobs)
    assert len(organization.definition.boundaries) == 7
    # The Warehouse Management <-> P2P loop advances one tick per trigger: admitted.
    assert ("warehouse_management", "p2p") in {(b.producer_id, b.consumer_id) for b in organization.definition.boundaries}
    # The 31 of #1029 and P2P's two requisition references (#1077), checked only when exported.
    assert organization.references == REFERENCES and len(set(REFERENCES)) == len(REFERENCES) == 33


@pytest.mark.parametrize("path", sorted(PACKAGE.glob("contracts/*.toml")), ids=lambda p: p.stem)
def test_every_declared_contract_loads_and_resolves(path):
    contract = load_contract(path.stem)
    assert callable(resolve(contract.publish))
    for target in (*contract.wire.values(), *(rule.check for rule in contract.rule)):
        assert callable(resolve(target))


@pytest.mark.parametrize("path", sorted(PACKAGE.glob("domains/*.toml")), ids=lambda p: p.stem)
def test_every_declared_domain_loads_and_resolves(path):
    declared = load_domain(path.stem)
    assert all(callable(resolve(rule.check)) for rule in declared.rule)


def test_a_domain_without_a_declaration_has_no_references():
    assert load_domain("telecom").checks_for() == ((), ())


def test_a_contract_check_applies_to_its_consumer_only():
    contract = load_contract("warehouse_fulfillment.shipment_shipped")
    carrier, network = contract.checks_for("logistics"), contract.checks_for("warehouse_management")
    assert {r.child for r in carrier[0]} == {"logistics_delivery"}
    assert {r.child for r in network[0]} == {"warehouse_stock_pick"}
    references, rules = organization_checks(OrganizationDeclaration.model_validate(MINIMAL))
    assert not any(r.child == "warehouse_stock_pick" for r in references)
    assert "check_network" not in {rule.__name__ for rule in rules}


@pytest.mark.parametrize(("change", "message"), [
    ({"clock": "nobody"}, "clock nobody is not a job"),
    ({"step": MINIMAL["step"][:-1]}, "ticks every job exactly once"),
    ({"step": [*MINIMAL["step"], {"publish": "releases"}]}, "publishes every boundary exactly once"),
    ({"step": [{"tick": "storefront", "publish": "releases"}]}, "either ticks a job or publishes"),
    ({"initialize": ["storefront"]}, "initialize must name every job once"),
    ({"boundary": [{**MINIMAL["boundary"][0], "consumer": "storefront"}]}, "must join two of its jobs"),
    ({"job": [*MINIMAL["job"], {"id": "root_seed", "domain": "p2p", "trigger": "x"}]}, "reserved"),
    ({"job": [*MINIMAL["job"], MINIMAL["job"][0]]}, "duplicate job storefront"),
    # A job section is a field of the run configuration model, which has an ``mro`` attribute.
    ({"job": [*MINIMAL["job"], {"id": "mro", "domain": "mro", "trigger": "mro"}]}, "reserved configuration section mro"),
    ({"boundary": [{**MINIMAL["boundary"][0], "publish": "x"}]}, "Extra inputs"),
])
def test_an_inconsistent_organization_declaration_is_refused(change, message):
    with pytest.raises(ValidationError, match=message):
        OrganizationDeclaration.model_validate(_declare(**change))


@pytest.mark.parametrize(("boundary", "message"), [
    ({"contract": "storefront.order_released", "producer": "warehouse_fulfillment", "consumer": "logistics"},
     "produced by storefront, not warehouse_fulfillment"),
    ({"contract": "p2p.goods_received", "producer": "storefront", "consumer": "logistics"}, "produced by p2p"),
    ({"contract": "warehouse_fulfillment.shipment_shipped", "producer": "warehouse_fulfillment",
      "consumer": "storefront"}, "is not consumed by storefront"),
    ({"contract": "storefront.order_vanished", "producer": "storefront", "consumer": "logistics"},
     "no declared boundary contract"),
])
def test_a_boundary_its_contract_does_not_allow_is_refused(boundary, message):
    declared = _declare(boundary=[{**MINIMAL["boundary"][0], **boundary}, MINIMAL["boundary"][1]])
    with pytest.raises(ValueError, match=message):
        admit(OrganizationDeclaration.model_validate(declared))


def test_a_contract_whose_checks_name_another_domain_is_refused():
    declared = tomllib.loads((PACKAGE / "contracts" / "p2p.goods_received.toml").read_text(encoding="utf-8"))
    from sose.examples.organization_run import ContractDeclaration

    with pytest.raises(ValidationError, match="not a consumer: logistics"):
        ContractDeclaration.model_validate({**declared, "intake": {"logistics": "x"}})
    with pytest.raises(ValidationError, match="one consumer"):
        ContractDeclaration.model_validate({**declared, "destination_argument": False,
                                            "consumers": ["warehouse_management", "logistics"]})
    with pytest.raises(ValidationError, match="String should match pattern"):
        ContractDeclaration.model_validate({**declared, "publish": "os:system"})
    with pytest.raises(ValidationError, match=r"names the key it reads in \[consume\]: warehouse_management"):
        ContractDeclaration.model_validate({**declared, "consume": {}})
    with pytest.raises(ValidationError, match="consume names a domain that is not a consumer: logistics"):
        ContractDeclaration.model_validate({**declared, "consume": {**declared["consume"],
                                                                    "logistics": declared["consume"]["warehouse_management"]}})


POSTABLE = "ledger.postable_fact"


@pytest.mark.parametrize(("change", "message"), [
    ({"version": 2}, "publish_postable_facts publishes ledger.postable_fact v1, not ledger.postable_fact v2"),
    ({"publish": "sose.examples.cards_payments.payment_contract:publish_payment_requests"},
     "publish_payment_requests publishes billing.payment_requested v1, not ledger.postable_fact v1"),
    ({"name": "ledger.posted_fact"}, "publishes ledger.postable_fact v1, not ledger.posted_fact v1"),
    ({"publish": "sose.examples.organizations.checks.finance:postable_facts"}, "publishes no contract"),
    ({"consume": {"record_to_report": "sose.examples.cards_payments.payment_intake:CONTRACT"}},
     r"payment_intake:CONTRACT reads \('billing.payment_requested', 1\), not ledger.postable_fact v1"),
], ids=["version", "publish", "name", "no-contract", "consume"])
def test_a_contract_its_publisher_or_consumer_does_not_declare_is_refused(monkeypatch, change, message):
    # Neither reaches the BoundaryBinding nor the static fingerprint: admission refuses first.
    from sose.examples.organization_run import ContractDeclaration, admission

    declared = tomllib.loads((PACKAGE / "contracts" / f"{POSTABLE}.toml").read_text(encoding="utf-8"))
    wrong = ContractDeclaration.model_validate({**declared, **change})
    monkeypatch.setattr(admission, "load_contract", lambda name: wrong if name == POSTABLE else load_contract(name))
    with pytest.raises(ValueError, match=message):
        admit(str(PACKAGE / "static" / "trading_company.toml"))


def test_every_declared_consumer_key_is_its_contract():
    for path in sorted(PACKAGE.glob("contracts/*.toml")):
        contract = load_contract(path.stem)
        assert {resolve(t, function=False) for t in contract.consume.values()} <= {(contract.name, contract.version)}


def test_an_unknown_organization_or_profile_is_refused():
    with pytest.raises(ValueError, match="no declared organization 'nowhere'"):
        load_organization("nowhere")
    with pytest.raises(ValueError, match="has no profile 'huge'.*small"):
        load_organization("commerce").profile("huge")


def test_the_run_configuration_is_derived_from_the_declaration():
    model = admit(str(DECLARATION)).config_model
    config = load_run_config(model, CONFIG)
    assert set(model.model_fields) == {"organization_id", "root_seed", "cutoff", "storefront", "workload",
                                       "warehouse_fulfillment", "logistics"}
    with pytest.raises(ValidationError, match="Extra inputs"):
        model.model_validate({**CONFIG, "p2p": {}})
    with pytest.raises(ValidationError, match="logistics takes the storefront's tick grid"):
        model.model_validate({**CONFIG, "logistics": {"tick_step": "PT1H"}})
    with pytest.raises(ValueError, match="a storefront_delivery run configuration is a .toml or .json"):
        load_run_config(model, "config.yaml")
    # A commerce configuration is the commerce organization's, whichever model validated it.
    commerce = admit("commerce").config_model
    tiny = load_config(TINY)
    assert load_run_config(commerce, tiny) is tiny is load_config(tiny)
    assert load_run_config(commerce, TINY).canonical_json() == load_config(TINY).canonical_json()
    assert load_config(load_run_config(commerce, TINY)) == load_config(TINY)
    assert load_run_config(model, config) is config


def test_the_command_refuses_an_unknown_profile_before_running(tmp_path, capsys):
    argv = ["organization-export", "--organization", "commerce", "--profile", "huge", "--output", str(tmp_path)]
    assert run_cli(argv) == 2
    assert "no profile 'huge'" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())
    argv = ["organization-export", "--organization", "commerce", "--profile", "small", "--output",
            str(tmp_path / "out"), "--max-triggers", "0"]
    assert run_cli(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    assert (printed["organization"], printed["complete"], printed["next_tick"]) == ("commerce", False, 0)
    assert (tmp_path / "out" / "commerce-run.json").is_file()


def test_a_declaration_loads_from_json_and_names_only_functions(tmp_path):
    path = tmp_path / "org.json"
    path.write_text(json.dumps(MINIMAL))
    assert load_organization(path) == load_organization(str(DECLARATION)) == load_organization(path.as_posix())
    with pytest.raises(ValueError, match="is a .toml or .json file"):
        load_organization(tmp_path / "org.yaml")
    with pytest.raises(ValueError, match="is not a function"):
        resolve("sose.examples.organization_run.declaration:__doc__")


def test_statechart_types_come_from_the_definition_or_else_the_domain_declaration(monkeypatch):
    from sose.examples.organization_run import admission
    from sose.examples.organization_run.declaration import DomainDeclaration

    assert "DeliveryChart" in admission._statecharts("logistics")
    assert "StorefrontOrderChart" in admission._statecharts("storefront")
    monkeypatch.setattr(admission, "load_domain", lambda domain: DomainDeclaration(domain=domain))
    with pytest.raises(ValueError, match="registers no StateChart types"):
        admission._statecharts("logistics")
    monkeypatch.setattr(admission, "load_domain",
                        lambda domain: DomainDeclaration(domain=domain, statecharts=("X",)))
    with pytest.raises(ValueError, match="may not name them"):
        admission._statecharts("storefront")


ANY_PRODUCER = {"name": "warehouse_fulfillment.shipment_shipped", "version": 1, "producers": ["*"], "consumers": ["logistics"],
                "publish": "sose.examples.warehouse_fulfillment.shipment_handoff:publish_shipments",
                "source": {"storefront": "sose.examples.storefront.foundation:DOMAIN"},
                "reference": [{"child": "a", "column": "b_id", "type_column": "b_type", "producer": "storefront"}]}


def test_a_producer_independent_contract_takes_each_producer_source(monkeypatch):
    from sose.examples.organization_run import ContractDeclaration, admission
    from sose.examples.organization_run.admission import Publication

    contract = ContractDeclaration.model_validate(ANY_PRODUCER)
    assert contract.produced_by("storefront") and contract.produced_by("mro") and contract.consumed_by("logistics")
    assert [r.type_column for r in contract.checks_for("logistics", "storefront")[0]] == ["b_type"]
    assert contract.checks_for("logistics", "mro") == ((), ())
    with pytest.raises(ValidationError, match="either producer or producers"):
        ContractDeclaration.model_validate({**ANY_PRODUCER, "producer": "storefront"})
    with pytest.raises(ValidationError, match=r"a contract of producers declares each one's \[source\]"):
        ContractDeclaration.model_validate({**ANY_PRODUCER, "source": {}, "reference": []})
    with pytest.raises(ValidationError, match="source names a domain that is not a producer: mro"):
        ContractDeclaration.model_validate({**ANY_PRODUCER, "producers": ["storefront"],
                                            "source": {"mro": ANY_PRODUCER["source"]["storefront"]}})
    # Each producer needs its source; the publisher gets it positionally, once per source.
    declared = _declare(boundary=[MINIMAL["boundary"][0], {**MINIMAL["boundary"][1], "contract": contract.name,
                                                           "producer": "storefront"}])
    monkeypatch.setattr(admission, "load_contract",
                        lambda name: contract if name == contract.name else load_contract(name))
    organization = admit(OrganizationDeclaration.model_validate(declared))
    publication = organization.publications["shipments"]
    assert publication.source == "storefront"
    calls = []
    fake = Publication("x", "storefront", "logistics", lambda *args, **kwargs: calls.append((args, kwargs)),
                       True, source=lambda job: ("s1", "s2"))
    fake("store", until="t", producer="job")
    assert calls == [(("store", "s1"), {"owner_id": "storefront", "until": "t", "destination": "logistics"}),
                     (("store", "s2"), {"owner_id": "storefront", "until": "t", "destination": "logistics"})]
    sourceless = ContractDeclaration.model_validate({**ANY_PRODUCER, "source": {"logistics": "sose.examples.storefront:x"}})
    monkeypatch.setattr(admission, "load_contract",
                        lambda name: sourceless if name == contract.name else load_contract(name))
    with pytest.raises(ValueError, match="declares no source for producer storefront"):
        admit(OrganizationDeclaration.model_validate(declared))


def test_a_reply_contract_may_go_to_any_consumer():
    from sose.examples.organization_run import ContractDeclaration

    reply = ContractDeclaration.model_validate({**ANY_PRODUCER, "producers": [], "producer": "logistics",
                                                "source": {}, "reference": [], "consumers": ["*"],
                                                "destination_argument": False})
    assert reply.consumed_by("storefront") and not reply.produced_by("storefront")


def test_a_typed_reference_names_its_parent_by_a_column_of_the_row():
    from sose.examples.organization_run import Reference, check_references

    typed = Reference("p2p_requisition", "demand_id", None, type_column="demand_type")
    keyed = Reference("journal_entry", "posting_entry_id", "posting_entry", parent_column="entry_id")
    rows = {"production_order": [{"entity_id": "o1"}], "mro_request": [{"entity_id": "m1"}],
            "posting_entry": [{"entity_id": "e1", "entry_id": "k1"}],
            "journal_entry": [{"entity_id": "j1", "posting_entry_id": "k1"}],
            "p2p_requisition": [{"entity_id": "r1", "demand_id": "o1", "demand_type": "production_order"},
                                {"entity_id": "r2", "demand_id": "m1", "demand_type": "mro_request"},
                                {"entity_id": "r3", "demand_id": "o1", "demand_type": "mro_request"}]}
    report = check_references(rows, references=(typed, keyed), strict=False)
    assert report["rules"]["p2p_requisition.demand_id"] == {"checked": 3, "dangling": ["r3"]}
    assert report["rules"]["journal_entry.posting_entry_id"] == {"checked": 1, "dangling": []}
    with pytest.raises(ValueError, match="either a parent or a type column"):
        Reference("a", "b", "c", type_column="d")
    with pytest.raises(ValidationError, match="either a parent or a type_column"):
        from sose.examples.organization_run.declaration import ReferenceDeclaration

        ReferenceDeclaration(child="a", column="b")


def test_an_unknown_domain_and_a_target_outside_the_examples_are_refused():
    from sose.examples.organization_run.config import domain_definition

    with pytest.raises(ValueError, match="unknown domain nowhere"):
        domain_definition("nowhere")
    declared = _declare(job=[*MINIMAL["job"][:2], {**MINIMAL["job"][2], "domain": "nowhere"}])
    with pytest.raises(ValueError, match="unknown domain nowhere"):
        admit(OrganizationDeclaration.model_validate(declared))
    with pytest.raises(ValueError, match="not under sose.examples"):
        resolve("os:system")
    with pytest.raises(ValueError, match="not under sose.examples"):
        resolve("sose.examplesx:run")


STATIC = {"industrial_manufacturer": 6, "airport_ecosystem": 2, "trading_company": 8,
          "digital_service_provider": 4}


@pytest.mark.parametrize("organization_id", sorted(STATIC))
def test_the_inventory_organizations_with_declared_contracts_admit_statically(organization_id):
    # Every boundary of the inventory with an ADR-0006 contract (#1077) is declared; none runs.
    organization = admit(str(PACKAGE / "static" / f"{organization_id}.toml"))
    assert len(organization.definition.boundaries) == STATIC[organization_id]
    assert organization_id not in bundled_organizations() and not organization.declaration.profiles


def test_the_digital_chain_wires_each_intake_to_its_producer_job():
    # #1079: every digital-chain intake reads only its producing job's messages (source_job_id).
    organization = admit(str(PACKAGE / "static" / "digital_service_provider.toml"))
    jobs = organization.declaration.jobs
    for boundary in organization.declaration.boundary:
        contract = organization.contracts[boundary.id]
        consumer_domain = jobs[boundary.consumer].domain
        consumer = {contract.intake[consumer_domain]: {"usage_days": 3}}
        resolve(contract.wire[consumer_domain])({}, consumer, producer_id=boundary.producer,
                                                consumer_id=boundary.consumer)
        assert consumer == {contract.intake[consumer_domain]: {"usage_days": 3, "source_job_id": boundary.producer}}


def test_the_shared_contracts_take_each_producer_source():
    contracts = {name: load_contract(name) for name in ("p2p.material_requested", "mro.maintenance_requested",
                                                         "ledger.postable_fact", "billing.payment_requested")}
    assert contracts["p2p.material_requested"].producer_domains == ("manufacturing", "construction")
    assert all(contract.produced_by("transit") for name, contract in contracts.items()
               if name != "p2p.material_requested")
    organization = admit(str(PACKAGE / "static" / "trading_company.toml"))
    assert {b: callable(p.source) for b, p in organization.publications.items() if p.source is not None} == {
        "payment_requests": True, "postable_facts": True}
    # A declared producer without its source is refused at admission.
    declared = tomllib.loads((PACKAGE / "static" / "industrial_manufacturer.toml").read_text(encoding="utf-8"))
    declared["job"] = [{**job, "domain": "construction"} if job["id"] == "manufacturing" else job
                       for job in declared["job"]]
    with pytest.raises(ValueError, match="declares no source for producer construction"):
        admit(OrganizationDeclaration.model_validate(declared))
