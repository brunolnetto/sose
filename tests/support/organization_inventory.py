"""Generated organization inventory: domains, entity types and boundaries (#1076).

The inventory is derived from code, never maintained by hand, in the way of
``tests/support/seed_map.py``. ``docs/architecture/organization-inventory.v1.json``
is the committed result and the generated block of
``docs/architecture/organization-inventory.md`` its rendering. Regenerate both
after adding an entity type, an opt-in, a boundary contract, an intake or an
organization with::

    python -c "from tests.support.organization_inventory import write; write()"

Sources, one method each:

- **Definitions.** Every ``DomainDefinition`` of ``builtin_catalog`` and
  ``metric_domain_catalog``, plus any module-level ``DomainDefinition`` under
  ``sose.examples`` that no catalog registers (``catalog: none``).
- **Base entity types.** Each definition's ``build_runtime`` is called once on an
  empty ``MemoryPersistence`` with its default configuration; the types are the
  ones its ``DomainRegistry`` then holds. ``registered_entity_types`` is not used:
  most domains leave it empty.
- **Workload entity type.** ``definition.workload.case_entity_type``, registered only
  by workload jobs.
- **Opt-in entity types.** For every configuration field whose default is ``None``
  (an opt-in block), the runtime is built again with the field set: to
  ``Model.model_construct()`` when the field is a model (no validation, defaults
  only), else to a bare sentinel. The types that appear are attributed to that
  option. Nested opt-ins of a model are probed the same way (``network.count_calendars``).
- **Boundary contracts.** Every module under ``sose.examples`` that declares a
  ``*CONTRACT_NAME`` with ``CONTRACT_VERSION``; its ``SOURCE_DOMAIN`` (else ``DOMAIN``) is
  the producer and ``DESTINATION`` the default destination. A consumer is a module of
  another domain package holding a module-level ``(name, version)`` tuple of that
  contract (the intakes read deliveries with it). A destination without such a
  module is recorded as ``published_only``.
- **Organizations.** Components and boundary requirements come from the matrix
  (``organizations`` and ``integrated_organizations``). Existing boundaries are the
  contract edges between two components, plus the registrations of the matrix's
  composed flows of that organization. A requirement is missing when no consumed edge
  joins its producer and consumer. Two separate facts per organization:
  ``boundary_coverage`` is ``complete`` when every required boundary has a consumed edge,
  ``none`` when none has, ``partial`` otherwise: the typed boundaries exist in code, which
  does not mean anything composes them. ``executable`` is ``end_to_end`` only when the
  matrix names a runner class that exists and whose components are the organization's,
  else ``none``.
"""

from __future__ import annotations

import difflib
import importlib
import json
import pkgutil
import typing
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
INVENTORY_JSON = ROOT / "docs/architecture/organization-inventory.v1.json"
INVENTORY_MD = ROOT / "docs/architecture/organization-inventory.md"
BEGIN = "<!-- BEGIN GENERATED from organization-inventory.v1.json -->"
END = "<!-- END GENERATED -->"
REGENERATE = 'python -c "from tests.support.organization_inventory import write; write()"'
SCHEMA_VERSION = 1
OWNER = "organization-inventory"


# --------------------------------------------------------------- code scanning


def example_modules() -> list:
    """Every module under ``sose.examples``, imported, in name order."""
    from sose import examples

    names = sorted(info.name for info in pkgutil.walk_packages(examples.__path__, "sose.examples."))
    return [importlib.import_module(name) for name in names]


def _package(module_name: str) -> str | None:
    """The domain package of a module (``sose.examples.<package>.x``), else ``None``."""
    parts = module_name.split(".")
    return parts[2] if len(parts) > 3 else None


def definitions(modules: list) -> list[tuple[str, object]]:
    """(catalog, definition) of every catalog definition and every uncatalogued one."""
    from sose.domain.config import DomainDefinition
    from sose.examples.catalog import builtin_catalog, metric_domain_catalog

    found = [("builtin", builtin_catalog()), ("metric", metric_domain_catalog())]
    rows = [(label, catalog.get(name)) for label, catalog in found for name in catalog.names()]
    known = {definition.name for _, definition in rows}
    for module in modules:
        for value in vars(module).values():
            if isinstance(value, DomainDefinition) and value.name not in known:
                known.add(value.name)
                rows.append(("none", value))
    return sorted(rows, key=lambda row: row[1].name)


def runtime_types(definition, config) -> frozenset[str]:
    """The entity types the definition's runtime registers for ``config``."""
    from sose.persistence.memory import MemoryPersistence

    _context, engine = definition.build_runtime(MemoryPersistence(), config, config.start_at, 0, owner_id=OWNER)
    return frozenset(engine.registry._types)


def _model(annotation) -> type[BaseModel] | None:
    for candidate in typing.get_args(annotation) or (annotation,):
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return candidate
    return None


def _opt_in_fields(model: type[BaseModel]) -> list[str]:
    return [name for name, spec in model.model_fields.items() if not spec.is_required() and spec.default is None]


def _switched_on(annotation, **nested):
    model = _model(annotation)
    return object() if model is None else model.model_construct(**nested)


def opt_in_types(definition, config, base: frozenset[str]) -> list[dict]:
    """The entity types each opt-in block adds, nested blocks included."""
    found = []
    for name in _opt_in_fields(definition.config_model):
        annotation = definition.config_model.model_fields[name].annotation
        enabled = runtime_types(definition, config.model_copy(update={name: _switched_on(annotation)}))
        if enabled - base:
            found.append({"option": name, "entity_types": sorted(enabled - base)})
        model = _model(annotation)
        for inner in _opt_in_fields(model) if model is not None else ():
            value = model.model_construct(**{inner: _switched_on(model.model_fields[inner].annotation)})
            nested = runtime_types(definition, config.model_copy(update={name: value}))
            if nested - enabled:
                found.append({"option": f"{name}.{inner}", "entity_types": sorted(nested - enabled)})
    return found


def domain_record(catalog: str, definition) -> dict:
    config = definition.default_config()
    base = runtime_types(definition, config)
    workload = definition.workload
    return {
        "id": definition.name,
        "kind": definition.kind,
        "catalog": catalog,
        "base_entity_types": sorted(base),
        "workload_entity_type": None if workload is None else workload.case_entity_type.name,
        "opt_in_entity_types": opt_in_types(definition, config, base),
    }


def _contract_names(module) -> list[str]:
    return sorted(value for key, value in vars(module).items()
                  if key.endswith("CONTRACT_NAME") and isinstance(value, str))


def _is_contract_key(value) -> bool:
    return (isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str)
            and type(value[1]) is int)


def contracts(modules: list, packages: dict[str, str]) -> list[dict]:
    """Every boundary contract declared under ``sose.examples``, with its consumers."""
    produced = []
    for module in modules:
        names = _contract_names(module)
        if not names or not isinstance(getattr(module, "CONTRACT_VERSION", None), int):
            continue
        producer = getattr(module, "SOURCE_DOMAIN", None) or getattr(module, "DOMAIN", None)
        produced += [{"contract": f"{name}.v{module.CONTRACT_VERSION}", "name": name,
                      "version": module.CONTRACT_VERSION, "producer": producer,
                      "module": module.__name__, "default_destination": getattr(module, "DESTINATION", None),
                      "consumers": []} for name in names]
    by_key = {(row["name"], row["version"]): row for row in produced}
    for module in modules:
        consumer = packages.get(_package(module.__name__))
        keys = {value for value in vars(module).values()
                if _is_contract_key(value) and value in by_key}
        for key in sorted(keys):
            row = by_key[key]
            if consumer is not None and consumer != row["producer"]:
                row["consumers"].append({"domain": consumer, "module": module.__name__})
    return sorted(produced, key=lambda row: row["contract"])


def intake_modules(modules: list) -> list[str]:
    """Modules that read boundary deliveries: they import the shared intake functions."""
    from sose.examples import boundary_handoff

    intake = (boundary_handoff.due_deliveries, boundary_handoff.lease_delivery)
    return sorted(module.__name__ for module in modules if module is not boundary_handoff
                  and any(value is function for value in vars(module).values() for function in intake))


def contract_edges(rows: list[dict]) -> list[dict]:
    """One edge per consumer of each contract, and a ``published_only`` edge per unread destination."""
    edges = []
    for row in rows:
        consumers = {consumer["domain"] for consumer in row["consumers"]}
        edges += [{"producer": row["producer"], "consumer": consumer["domain"], "contract": row["contract"],
                   "via": f"intake:{consumer['module']}"} for consumer in row["consumers"]]
        destination = row["default_destination"]
        if destination is not None and destination not in consumers:
            edges.append({"producer": row["producer"], "consumer": destination, "contract": row["contract"],
                          "via": "published_only"})
    return edges


# ---------------------------------------------------------------- organizations


def _flow_edges(matrix: dict, organization_id: str) -> list[dict]:
    return [{"producer": edge["producer"], "consumer": edge["consumer"],
             "contract": f"{edge['contract_name']}.v{edge['contract_version']}",
             "via": f"composed_flow:{flow['id']}"}
            for flow in matrix["composed_flows"] if flow["organization_id"] == organization_id
            for edge in flow["boundary_registrations"]]


def runner_status(organization: dict) -> str | None:
    """The runner check of an integrated organization: ``None`` when it holds."""
    module_path = organization["implementation_path"].removesuffix(".py").removeprefix("src/").replace("/", ".")
    runner = getattr(importlib.import_module(module_path), organization["runner"], None)
    if runner is None:
        return f"runner {organization['runner']} is not in {module_path}"
    source, attribute = organization["components_source"].split("::")
    module = importlib.import_module(source.removesuffix(".py").removeprefix("src/").replace("/", "."))
    declared = [component["domain"] for component in organization["process_components"]]
    if list(getattr(module, attribute)) != declared:
        return f"{organization['components_source']} differs from the declared components"
    return None


def organization_record(matrix: dict, organization: dict, edges: list[dict], *, integrated: bool) -> dict:
    components = [component["domain"] for component in organization["process_components"]]
    inside = [edge for edge in edges if edge["producer"] in components and edge["consumer"] in components]
    existing = sorted(inside + _flow_edges(matrix, organization["id"]),
                      key=lambda edge: (edge["producer"], edge["consumer"], edge["contract"], edge["via"]))
    consumed = {(edge["producer"], edge["consumer"]) for edge in existing if edge["via"] != "published_only"}
    missing = [requirement for requirement in organization["boundary_requirements"]
               if (requirement["producer"], requirement["consumer"]) not in consumed]
    required = organization["boundary_requirements"]
    coverage = "complete" if not missing else ("none" if len(missing) == len(required) else "partial")
    executable = "end_to_end" if integrated and runner_status(organization) is None else "none"
    return {"id": organization["id"], "source": "integrated_organizations" if integrated else "organizations",
            "components": components, "boundary_coverage": coverage, "executable": executable,
            "existing_boundaries": existing, "missing_boundaries": missing}


def organizations(matrix: dict, edges: list[dict]) -> list[dict]:
    return ([organization_record(matrix, org, edges, integrated=False) for org in matrix["organizations"]]
            + [organization_record(matrix, org, edges, integrated=True)
               for org in matrix["integrated_organizations"]])


# ----------------------------------------------------------------- the document


def _flows_by_domain(rows: list[dict], domains: list[dict]) -> None:
    for domain in domains:
        domain["produces"] = [row["contract"] for row in rows if row["producer"] == domain["id"]]
        domain["consumes"] = sorted(row["contract"] for row in rows
                                    if any(c["domain"] == domain["id"] for c in row["consumers"]))


def counts(domains: list[dict], rows: list[dict], orgs: list[dict]) -> dict:
    types = {name for domain in domains for name in domain["base_entity_types"]}
    types |= {domain["workload_entity_type"] for domain in domains if domain["workload_entity_type"]}
    types |= {name for domain in domains for entry in domain["opt_in_entity_types"] for name in entry["entity_types"]}
    coverage = {name: sum(org["boundary_coverage"] == name for org in orgs)
                for name in ("none", "partial", "complete")}
    executable = {name: sum(org["executable"] == name for org in orgs) for name in ("none", "end_to_end")}
    return {"definitions": len(domains), "entity_types": len(types), "contracts": len(rows),
            "organizations": len(orgs), "organizations_by_boundary_coverage": coverage,
            "organizations_by_executable": executable}


def collect() -> dict:
    """The inventory as the code and the matrix state it today."""
    from sose.domain.config import DomainDefinition

    matrix = json.loads(MATRIX_JSON.read_text(encoding="utf-8"))
    modules = example_modules()
    domains = [domain_record(catalog, definition) for catalog, definition in definitions(modules)]
    packages = {_package(module.__name__): value.name for module in modules
                if module.__name__.endswith(".definition")
                for value in vars(module).values() if isinstance(value, DomainDefinition)}
    rows = contracts(modules, packages)
    _flows_by_domain(rows, domains)
    orgs = organizations(matrix, contract_edges(rows))
    return {"schema_version": SCHEMA_VERSION, "matrix_version": matrix["matrix_version"],
            "counts": counts(domains, rows, orgs), "domains": domains, "contracts": rows,
            "organizations": orgs}


def entity_types(document: dict) -> set[str]:
    """Every entity type the inventory records."""
    found = set()
    for domain in document["domains"]:
        found |= set(domain["base_entity_types"])
        found |= {entry_type for entry in domain["opt_in_entity_types"] for entry_type in entry["entity_types"]}
        if domain["workload_entity_type"]:
            found.add(domain["workload_entity_type"])
    return found


# ------------------------------------------------------------- files and drift


def load() -> dict:
    return json.loads(INVENTORY_JSON.read_text(encoding="utf-8"))


def dumps(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def stale_message(expected: dict, actual: dict) -> str:
    text = difflib.unified_diff(dumps(expected).splitlines(), dumps(actual).splitlines(),
                                "committed organization-inventory.v1.json", "regenerated", lineterm="", n=1)
    return ("docs/architecture/organization-inventory.v1.json is stale: an entity type, opt-in, contract, "
            f"intake or organization changed.\nIf intended, regenerate with:\n    {REGENERATE}\n\n"
            + "\n".join(list(text)[:200]))


def _codes(values) -> str:
    return ", ".join(f"`{value}`" for value in values) or "—"


def _render_domains(document: dict) -> list[str]:
    lines = ["## Domains", "", ("| Domain | Kind | Catalog | Base entity types | Workload type | Opt-in types "
             "| Produces | Consumes |"), "|---|---|---|---|---|---|---|---|"]
    for d in document["domains"]:
        opt = "; ".join(f"`{e['option']}`: {_codes(e['entity_types'])}" for e in d["opt_in_entity_types"]) or "—"
        lines.append(f"| `{d['id']}` | {d['kind']} | {d['catalog']} | {_codes(d['base_entity_types'])} | "
                     f"{_codes([d['workload_entity_type']] if d['workload_entity_type'] else [])} | {opt} | "
                     f"{_codes(d['produces'])} | {_codes(d['consumes'])} |")
    return lines


def _render_contracts(document: dict) -> list[str]:
    lines = ["", "## Boundary contracts", "", "| Contract | Producer | Default destination | Consumers | Module |",
             "|---|---|---|---|---|"]
    for c in document["contracts"]:
        consumers = ", ".join(f"`{x['domain']}` (`{x['module']}`)" for x in c["consumers"]) or "—"
        lines.append(f"| `{c['contract']}` | `{c['producer']}` | {_codes([c['default_destination']] if c['default_destination'] else [])} "
                     f"| {consumers} | `{c['module']}` |")
    return lines


def _render_organizations(document: dict) -> list[str]:
    lines = ["", "## Organizations", "", ("| Organization | Source | Boundary coverage | Executable | Existing (consumed) "
             "| Published only | Missing |"), "|---|---|---|---|---|---|---|"]
    for o in document["organizations"]:
        edges = o["existing_boundaries"]
        consumed = sum(e["via"] != "published_only" for e in edges)
        lines.append(f"| `{o['id']}` | {o['source']} | `{o['boundary_coverage']}` | `{o['executable']}` | {consumed} | "
                     f"{len(edges) - consumed} | {len(o['missing_boundaries'])} |")
    for o in document["organizations"]:
        lines += ["", f"### `{o['id']}` — coverage `{o['boundary_coverage']}`, executable `{o['executable']}`", "", f"Components: {_codes(o['components'])}.", ""]
        lines += ["| Producer | Consumer | Boundary | State |", "|---|---|---|---|"]
        lines += [f"| `{e['producer']}` | `{e['consumer']}` | `{e['contract']}` | {e['via']} |"
                  for e in o["existing_boundaries"]]
        lines += [f"| `{m['producer']}` | `{m['consumer']}` | {m['business_fact']} | **missing** |"
                  for m in o["missing_boundaries"]]
    return lines


def render(document: dict) -> str:
    c = document["counts"]
    coverage = ", ".join(f"{key} {value}" for key, value in c["organizations_by_boundary_coverage"].items())
    executable = ", ".join(f"{key} {value}" for key, value in c["organizations_by_executable"].items())
    lines = ["## Counts", "", (f"Matrix `{document['matrix_version']}`: {c['definitions']} definitions, "
             f"{c['entity_types']} entity types, {c['contracts']} boundary contracts, {c['organizations']} "
             f"organizations (boundary coverage: {coverage}; executable: {executable})."), ""]
    return "\n".join(lines + _render_domains(document) + _render_contracts(document)
                     + _render_organizations(document)) + "\n"


def generated_block(markdown: str) -> str:
    start, end = markdown.index(BEGIN) + len(BEGIN), markdown.index(END)
    return markdown[start:end].strip("\n") + "\n"


def write(document: dict | None = None) -> None:
    """Regenerate the JSON inventory and the generated block of its Markdown."""
    document = collect() if document is None else document
    INVENTORY_JSON.write_text(dumps(document), encoding="utf-8")
    markdown = INVENTORY_MD.read_text(encoding="utf-8")
    head, tail = markdown[:markdown.index(BEGIN)], markdown[markdown.index(END):]
    INVENTORY_MD.write_text(f"{head}{BEGIN}\n\n{render(document)}\n{tail}", encoding="utf-8")
