"""#1076: the committed organization inventory is the inventory the code produces today.

``tests/support/organization_inventory.py`` derives every domain's entity types, the
boundary contracts with their producers and consumers, and the state of every
organization of the matrix. These tests check that the committed JSON equals a fresh
inventory byte for byte, that its Markdown is its rendering, and that no entity type or
contract of ``sose.examples`` escapes it. Regenerate both with::

    python -c "from tests.support.organization_inventory import write; write()"
"""

from __future__ import annotations

import ast
import copy
import gc
import importlib.util
import types
from pathlib import Path

import pytest

from sose.domain.registry import EntityType
from tests.support import organization_inventory as inventory


@pytest.fixture(scope="module")
def generated() -> dict:
    return inventory.collect()


@pytest.fixture(scope="module")
def modules() -> list:
    return inventory.example_modules()


def test_committed_inventory_is_regenerated_byte_for_byte(generated):
    committed = inventory.INVENTORY_JSON.read_text(encoding="utf-8")
    assert committed == inventory.dumps(generated), inventory.stale_message(inventory.load(), generated)


def test_markdown_block_is_the_rendering_of_the_json():
    markdown = inventory.INVENTORY_MD.read_text(encoding="utf-8")
    assert inventory.generated_block(markdown) == inventory.render(inventory.load())


def _source(module) -> str:
    """The module's file, read directly: ``inspect.getsource`` fails on empty modules on 3.12."""
    origin = importlib.util.find_spec(module.__name__).origin
    return Path(origin).read_text(encoding="utf-8")


def _resolve(node: ast.AST, namespace: dict) -> object:
    """A constant, a module-global name or an attribute chain on one; never compiles code."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in namespace:
            raise NameError(node.id)
        return namespace[node.id]
    if isinstance(node, ast.Attribute):
        return getattr(_resolve(node.value, namespace), node.attr)
    raise NameError(ast.dump(node))


def _entity_type_names(modules: list) -> tuple[set[str], list[str]]:
    """Names of every ``EntityType(...)`` call whose name resolves from module globals."""
    names, unresolved = set(), []
    for module in modules:
        for node in ast.walk(ast.parse(_source(module))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None))
                    == "EntityType"):
                continue
            argument = node.args[0] if node.args else next(k.value for k in node.keywords if k.arg == "name")
            try:
                names.add(_resolve(argument, vars(module)))
            except (NameError, AttributeError):
                unresolved.append(module.__name__)
    return names, unresolved


def test_every_entity_type_of_the_examples_is_in_the_inventory(generated, modules):
    recorded = inventory.entity_types(generated)
    declared, unresolved = _entity_type_names(modules)
    alive = {item for item in gc.get_objects() if isinstance(item, EntityType)
             and item.chart_factory.__module__.startswith("sose.examples.")}
    # A name built in a comprehension is checked through the module-level instances it creates.
    holders = {module.__name__ for module in modules
               if any(isinstance(item, EntityType) for value in vars(module).values()
                      for item in (value if isinstance(value, tuple) else (value,)))}
    assert set(unresolved) <= holders, f"unresolvable EntityType names in {sorted(set(unresolved) - holders)}"
    missing = (declared | {item.name for item in alive}) - recorded
    assert not missing, f"entity types missing from the inventory: {sorted(missing)}; regenerate it"


def test_every_boundary_producer_declares_its_contract(modules):
    producers = {module.__name__ for module in modules
                 if "BoundaryMessage.create" in _source(module)}
    declared = {module.__name__ for module in modules if inventory._contract_names(module)}
    assert producers <= declared, f"boundary producers without CONTRACT_NAME: {sorted(producers - declared)}"


def test_every_contract_names_a_cataloged_producer_and_consumer(generated):
    domains = {domain["id"] for domain in generated["domains"]}
    for row in generated["contracts"]:
        assert row["producer"] in domains, row["contract"]
        assert row["default_destination"] in domains, row["contract"]
        assert all(consumer["domain"] in domains for consumer in row["consumers"]), row["contract"]


def test_every_intake_module_is_detected_as_a_consumer(generated, modules):
    detected = {consumer["module"] for row in generated["contracts"] for consumer in row["consumers"]}
    undetected = set(inventory.intake_modules(modules)) - detected
    assert not undetected, (
        f"modules read boundary deliveries but hold no module-level (name, version) contract tuple, so the "
        f"inventory would mark their contract published_only: {sorted(undetected)}")


def test_a_new_contract_module_makes_the_committed_inventory_stale(generated, modules):
    """The real discovery path: a producer and an intake module that the inventory does not list."""
    producer = types.ModuleType("sose.examples.storefront.fake_handoff")
    producer.CONTRACT_NAME, producer.CONTRACT_VERSION = "storefront.fake_fact", 1
    producer.SOURCE_DOMAIN, producer.DESTINATION = "storefront", "logistics"
    intake = types.ModuleType("sose.examples.logistics.fake_intake")
    intake.CONTRACT = ("storefront.fake_fact", 1)
    packages = {"storefront": "storefront", "logistics": "logistics"}
    rows = inventory.contracts([*modules, producer, intake], packages)
    changed = {**generated, "contracts": rows}
    assert inventory.dumps(changed) != inventory.INVENTORY_JSON.read_text(encoding="utf-8")
    assert "storefront.fake_fact.v1" in inventory.stale_message(inventory.load(), changed)
    fake = next(row for row in rows if row["name"] == "storefront.fake_fact")
    assert fake["consumers"] == [{"domain": "logistics", "module": "sose.examples.logistics.fake_intake"}]


def test_the_inventory_covers_both_catalogs_and_every_organization(generated):
    from sose.examples.catalog import builtin_catalog, metric_domain_catalog

    ids = {domain["id"] for domain in generated["domains"]}
    assert set(builtin_catalog().names()) | set(metric_domain_catalog().names()) <= ids
    matrix = inventory.json.loads(inventory.MATRIX_JSON.read_text(encoding="utf-8"))
    expected = [org["id"] for org in matrix["organizations"] + matrix["integrated_organizations"]]
    assert [org["id"] for org in generated["organizations"]] == expected
    assert generated["matrix_version"] == matrix["matrix_version"]


def test_a_missing_boundary_is_named_and_a_consumed_edge_satisfies_it(generated):
    commerce = next(org for org in generated["organizations"] if org["id"] == "commerce_organization")
    assert commerce["executable"] == "end_to_end"
    # Contracts among their components exist, but no runner composes the templates.
    for org in generated["organizations"]:
        if org["source"] == "organizations":
            assert org["executable"] == "none", org["id"]
    assert {(m["producer"], m["consumer"]) for m in commerce["missing_boundaries"]} == {
        ("logistics", "storefront"), ("warehouse_fulfillment", "storefront")}
    # The delivery notice is published, but no storefront intake reads it.
    assert any(edge["via"] == "published_only" and edge["consumer"] == "storefront"
               for edge in commerce["existing_boundaries"])
    for org in generated["organizations"]:
        assert all(m["business_fact"] for m in org["missing_boundaries"])


def test_the_digital_service_chain_runs_end_to_end_with_every_boundary_consumed(generated):
    # #1079: the lead -> subscription -> product usage chain; the template stays without boundaries.
    by_id = {org["id"]: org for org in generated["organizations"]}
    chain = by_id["digital_service_chain"]
    assert (chain["boundary_coverage"], chain["executable"], chain["missing_boundaries"]) == (
        "complete", "end_to_end", [])
    assert {edge["contract"] for edge in chain["existing_boundaries"]} == {
        "marketing_funnel.lead_accepted.v1", "sales_pipeline.contract_won.v1",
        "subscription_saas.subscription_activated.v1", "subscription_saas.subscription_churned.v1"}
    assert by_id["digital_service_provider"]["boundary_coverage"] == "none"


def test_executable_falls_to_none_when_the_runner_is_gone(generated):
    matrix = inventory.json.loads(inventory.MATRIX_JSON.read_text(encoding="utf-8"))
    organization = copy.deepcopy(matrix["integrated_organizations"][0])
    organization["runner"] = "NoSuchRunner"
    assert "NoSuchRunner" in inventory.runner_status(organization)
    edges = inventory.contract_edges(generated["contracts"])
    assert inventory.organization_record(matrix, organization, edges, integrated=True)[
        "executable"] == "none"
    organization = copy.deepcopy(matrix["integrated_organizations"][0])
    organization["process_components"] = organization["process_components"][:-1]
    assert "differs" in inventory.runner_status(organization)
