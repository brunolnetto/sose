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
    assert organization.references == REFERENCES and len(set(REFERENCES)) == len(REFERENCES) == 31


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
