"""Generated verification of the matrix's canonical hypotheses against the code (#1092).

``docs/architecture/canonical-domain-organization-matrix.v1.json`` links every domain to
the canonicals it is *thought* to reimplement (``canonical_pattern_hypotheses``). This
module checks each hypothesis against the domain's code, in the way of
``tests/support/organization_inventory.py``: the result is derived, never edited by hand.
``docs/architecture/canonical-hypotheses.v1.json`` is the committed result and the
generated block of ``docs/architecture/canonical-hypotheses.md`` its rendering.
Regenerate both after changing a domain's resources, stores or their use with::

    python -c "from tests.support.canonical_hypotheses import write; write()"

**Facts.** Every module of the domain's package (the directory of its
``definition_path``) is parsed with :mod:`ast` and imported, so that names resolve from
module globals; no code runs beyond the import. Names and docs never count as evidence:
only these calls do.

- ``ResourceDefinition`` / ``PreemptiveResourceDefinition``: a finite server, with its
  name and capacity. A definition inside a ``for`` over a literal tuple is expanded; one
  whose name is still not constant is a *family* (``fork-*``).
- ``StoreDefinition``: a buffer, with its kind and capacity (``None`` is unbounded).
- ``ensure_requested`` / ``request`` with ``resource_name=``: a request site. A function
  whose ``resource_name`` is one of its parameters is a *request wrapper*; calls to it in
  the package are request sites too.
- ``put`` / ``ensure_put`` and ``get`` / ``ensure_selection`` with ``store_name=``: buffer
  sides. ``cancel_pending``: a queued demand given up.
- *Hold and wait*: a request inside an ``if`` whose test reads ``reservation_for``, or a
  name assigned from it, in the same function.

**Mechanisms.** Each is ``verified`` when the full shape is present, ``undetectable``
when only part of it is (the rest may be hand-rolled outside these primitives, and the
code cannot tell), and ``refuted`` when none of the mechanism's primitives is present.

- ``producer_consumer``: a bounded store, with both a put and a get site.
- ``sleeping_barber``: requests on a finite server, plus queue admission or abandonment:
  one function that takes from a bounded store and requests a server (a bounded waiting
  room), or that requests a server and puts into a store (overflow), or a
  ``cancel_pending`` call. Refuted without any request site.
- ``dining_philosophers``: one function requesting two or more distinct resources, or a
  hold-and-wait request. Refuted with fewer than two resources defined.
- ``readers_writers``: one function requesting both an exclusive gate (capacity literal
  ``1``) and a shared resource (any other capacity). Refuted without any request site.
- ``job_shop``: two or more distinct resources requested from two or more functions
  (separate stages, not one co-acquisition), with a release or withdrawal in the
  package. Refuted with fewer than two resources requested.

The five canonicals themselves are run through the same rules as a calibration: each
must be ``verified`` for its own mechanism. A mechanism verified in a domain whose
hypotheses omit it is reported as *unhypothesised*. The matrix is never edited here.
"""

from __future__ import annotations

import ast
import difflib
import fnmatch
import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
HYPOTHESES_JSON = ROOT / "docs/architecture/canonical-hypotheses.v1.json"
HYPOTHESES_MD = ROOT / "docs/architecture/canonical-hypotheses.md"
BEGIN = "<!-- BEGIN GENERATED from canonical-hypotheses.v1.json -->"
END = "<!-- END GENERATED -->"
REGENERATE = 'python -c "from tests.support.canonical_hypotheses import write; write()"'
SCHEMA_VERSION = 1
CANONICALS = (
    "producer_consumer",
    "sleeping_barber",
    "dining_philosophers",
    "readers_writers",
    "job_shop",
)
STATUSES = ("verified", "undetectable", "refuted")
RESOURCE_CALLS = {"ResourceDefinition", "PreemptiveResourceDefinition"}
REQUEST_CALLS = {"ensure_requested", "request"}
PUT_CALLS = {"put", "ensure_put"}
GET_CALLS = {"get", "ensure_selection"}
RELEASE_CALLS = {"release", "withdraw"}
EVIDENCE_LIMIT = 8


# ------------------------------------------------------------------ facts


@dataclass
class Facts:
    resources: list[dict] = field(default_factory=list)
    stores: list[dict] = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)
    puts: list[dict] = field(default_factory=list)
    gets: list[dict] = field(default_factory=list)
    releases: list[str] = field(default_factory=list)
    cancels: list[str] = field(default_factory=list)
    holds: list[str] = field(default_factory=list)
    calls: dict[str, set[str]] = field(default_factory=dict)


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)


def _keyword(node: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in node.keywords if k.arg == name), None)


class _Module(ast.NodeVisitor):
    """The facts of one module; ``loops`` maps loop targets to their literal values."""

    def __init__(self, module, relative: str, facts: Facts, wrappers: dict) -> None:
        self.namespace, self.relative, self.facts, self.wrappers = (
            vars(module),
            relative,
            facts,
            wrappers,
        )
        self.loops: dict[str, list] = {}
        self.function = "<module>"
        self.params: set[str] = set()
        self.held: set[str] = set()

    # -- name resolution: a constant, a module global, a literal loop target, or a pattern
    def values(self, node: ast.AST) -> list[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.Name) and node.id in self.loops:
            bound = self.loops.pop(node.id)
            try:
                return [value for item in bound for value in self.values(item)] or [f"<{node.id}>"]
            finally:
                self.loops[node.id] = bound
        if isinstance(node, ast.JoinedStr):
            return ["".join(p.value if isinstance(p, ast.Constant) else "*" for p in node.values)]
        resolved = self._global(node)
        return [resolved] if isinstance(resolved, str) else [f"<{ast.unparse(node)}>"]

    def _global(self, node: ast.AST) -> object:
        if isinstance(node, ast.Name):
            return self.namespace.get(node.id)
        if isinstance(node, ast.Attribute):
            owner = self._global(node.value)
            return getattr(owner, node.attr, None) if owner is not None else None
        return None

    def site(self, node: ast.AST) -> str:
        return f"{self.relative}:{node.lineno}"

    def visit_For(self, node: ast.For) -> None:
        bound = self._loop_values(node.target, node.iter)
        self.loops.update(bound)
        self.generic_visit(node)
        for name in bound:
            self.loops.pop(name, None)

    @staticmethod
    def _loop_values(target: ast.AST, iterable: ast.AST) -> dict[str, list]:
        if not isinstance(iterable, (ast.Tuple, ast.List)):
            return {}
        if isinstance(target, ast.Name):
            return {target.id: list(iterable.elts)}
        if isinstance(target, ast.Tuple):
            rows = [e.elts for e in iterable.elts if isinstance(e, ast.Tuple)]
            return {
                t.id: [row[i] for row in rows if i < len(row)]
                for i, t in enumerate(target.elts)
                if isinstance(t, ast.Name)
            }
        return {}

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        saved = self.function, self.params, self.held
        self.function = node.name
        self.params = {a.arg for a in node.args.args + node.args.kwonlyargs}
        self.held = {
            t.id
            for n in ast.walk(node)
            if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Call)
            and _call_name(n.value) == "reservation_for"
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        self.generic_visit(node)
        self.function, self.params, self.held = saved

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_If(self, node: ast.If) -> None:
        test = ast.walk(node.test)
        holding = any(
            (isinstance(n, ast.Call) and _call_name(n) == "reservation_for")
            or (isinstance(n, ast.Name) and n.id in self.held)
            for n in test
        )
        if holding and any(
            isinstance(n, ast.Call)
            and _call_name(n) in REQUEST_CALLS
            and _keyword(n, "resource_name") is not None
            for b in node.body
            for n in ast.walk(b)
        ):
            self.facts.holds.append(f"{self.site(node)} ({self.function})")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        if name is not None:
            self.facts.calls.setdefault(f"{self.relative}::{self.function}", set()).add(name)
        if name in RESOURCE_CALLS:
            self._on_resource(node, preemptive=name.startswith("Preemptive"))
        elif name == "StoreDefinition":
            self._on_store(node)
        elif name in self.wrappers and node.args:
            self._add_request(self.wrappers[name](node), node)
        else:
            self._on_operation(name, node)
        self.generic_visit(node)

    def _argument(self, node: ast.Call, position: int, keyword: str) -> ast.AST | None:
        return node.args[position] if len(node.args) > position else _keyword(node, keyword)

    def _on_resource(self, node: ast.Call, *, preemptive: bool) -> None:
        capacity = self._argument(node, 1, "capacity")
        literal = capacity.value if isinstance(capacity, ast.Constant) else None
        for value in self.values(self._argument(node, 0, "name")):
            self.facts.resources.append(
                {
                    "name": value,
                    "capacity": literal if literal is not None else ast.unparse(capacity),
                    "preemptive": preemptive,
                    "site": self.site(node),
                }
            )

    def _on_store(self, node: ast.Call) -> None:
        kind, capacity = self._argument(node, 1, "kind"), self._argument(node, 2, "capacity")
        bounded = capacity is not None and not (
            isinstance(capacity, ast.Constant) and capacity.value is None
        )
        for value in self.values(self._argument(node, 0, "name")):
            self.facts.stores.append(
                {
                    "name": value,
                    "kind": kind.value if isinstance(kind, ast.Constant) else "fifo",
                    "bounded": bounded,
                    "site": self.site(node),
                }
            )

    def _add_request(self, names: list[str], node: ast.Call) -> None:
        priority = _keyword(node, "priority")
        for value in names:
            self.facts.requests.append(
                {
                    "resource": value,
                    "function": f"{self.relative}::{self.function}",
                    "site": self.site(node),
                    "priority": ast.unparse(priority) if priority else None,
                }
            )

    def _on_operation(self, name: str | None, node: ast.Call) -> None:
        resource, store = _keyword(node, "resource_name"), _keyword(node, "store_name")
        where = f"{self.site(node)} ({self.function})"
        if name in REQUEST_CALLS and resource is not None:
            self._wrap_or_request(resource, node)
        elif name in PUT_CALLS | GET_CALLS and store is not None:
            side = self.facts.puts if name in PUT_CALLS else self.facts.gets
            side.append(
                {
                    "store": self.values(store)[0],
                    "function": f"{self.relative}::{self.function}",
                    "site": self.site(node),
                }
            )
        elif name in RELEASE_CALLS and len(node.args) == 2:
            self.facts.releases.append(where)
            self.facts.calls.setdefault(f"{self.relative}::{self.function}", set()).add("<release>")
        elif name == "cancel_pending":
            self.facts.cancels.append(where)

    def _wrap_or_request(self, resource: ast.AST, node: ast.Call) -> None:
        if (
            isinstance(resource, ast.Name)
            and resource.id in self.params
            and resource.id not in self.loops
        ):
            return  # a request wrapper: its call sites are collected in the second pass
        self._add_request(self.values(resource), node)


def _wrappers(trees: list[tuple[object, ast.Module]]) -> dict:
    """Functions forwarding a parameter as ``resource_name``: name -> resolver of a call's argument."""
    found = {}
    for module, tree in trees:
        for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
            params = [a.arg for a in function.args.args]
            for call in (
                n
                for n in ast.walk(function)
                if isinstance(n, ast.Call) and _call_name(n) in REQUEST_CALLS
            ):
                resource = _keyword(call, "resource_name")
                if isinstance(resource, ast.Name) and resource.id in params:
                    index = params.index(resource.id)
                    found[function.name] = _resolver(module, index)
    return found


def _resolver(module, index: int):
    def resolve(call: ast.Call) -> list[str]:
        visitor = _Module(module, "", Facts(), {})
        return visitor.values(call.args[index]) if len(call.args) > index else []

    return resolve


def package_facts(package_dir: Path) -> Facts:
    """The facts of every module under ``package_dir`` (a ``sose.examples`` package)."""
    facts, trees = Facts(), []
    for path in sorted(package_dir.rglob("*.py")):
        relative = path.relative_to(ROOT / "src").with_suffix("")
        module = importlib.import_module(".".join(relative.parts).removesuffix(".__init__"))
        trees.append(
            (module, ast.parse(path.read_text(encoding="utf-8")), path.relative_to(ROOT).as_posix())
        )
    wrappers = _wrappers([(module, tree) for module, tree, _ in trees])
    for module, tree, relative in trees:
        _Module(module, relative, facts, wrappers).visit(tree)
    return facts


def canonical_facts(canonical: str) -> Facts:
    """One canonical module, with the shared ``common`` helpers it reconciles through."""
    facts = Facts()
    for name in ("common", canonical):
        module = importlib.import_module(f"sose.examples.canonical.{name}")
        path = ROOT / f"src/sose/examples/canonical/{name}.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        _Module(
            module, path.relative_to(ROOT).as_posix(), facts, _wrappers([(module, tree)])
        ).visit(tree)
    return facts


# ---------------------------------------------------------- mechanism rules


def _defined(facts: Facts, pattern: str) -> list[dict]:
    return [
        r
        for r in facts.resources
        if fnmatch.fnmatchcase(r["name"], pattern) or fnmatch.fnmatchcase(pattern, r["name"])
    ]


def _distinct(names: set[str], facts: Facts) -> int:
    """Distinct resources behind request or definition names; a family counts as two."""
    return sum(2 if "*" in name or name.startswith("<") else 1 for name in names)


def _result(status: str, evidence: list[str]) -> dict:
    return {"status": status, "evidence": list(dict.fromkeys(evidence))[:EVIDENCE_LIMIT]}


def _by_function(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["function"], []).append(row)
    return grouped


def producer_consumer(facts: Facts) -> dict:
    if not facts.stores:
        return _result("refuted", ["no StoreDefinition in the package"])
    bounded = [s for s in facts.stores if s["bounded"]]
    names = {s["name"] for s in bounded}
    put = [p for p in facts.puts if any(fnmatch.fnmatchcase(p["store"], n) for n in names)]
    get = [g for g in facts.gets if any(fnmatch.fnmatchcase(g["store"], n) for n in names)]
    evidence = [f"bounded store `{s['name']}` ({s['kind']}) at {s['site']}" for s in bounded]
    if bounded and put and get:
        return _result(
            "verified", evidence + [f"put at {put[0]['site']}", f"get at {get[0]['site']}"]
        )
    missing = [
        label for label, ok in (("bounded store", bounded), ("put", put), ("get", get)) if not ok
    ]
    stores = [f"store `{s['name']}` at {s['site']}" for s in facts.stores]
    return _result("undetectable", stores + [f"missing: {', '.join(missing)}"])


def sleeping_barber(facts: Facts) -> dict:
    if not facts.requests:
        return _result("refuted", ["no resource request site in the package"])
    requests = _by_function(facts.requests)
    bounded = {s["name"] for s in facts.stores if s["bounded"]}
    evidence = []
    for function in requests:
        takes = [g for g in facts.gets if g["function"] == function and g["store"] in bounded]
        puts = [p for p in facts.puts if p["function"] == function]
        evidence += [
            f"waiting room `{g['store']}` taken before a server request in {function}"
            for g in takes
        ]
        evidence += [
            f"overflow put to `{p['store']}` beside a server request in {function}" for p in puts
        ]
    evidence += [f"cancel_pending at {site}" for site in facts.cancels]
    servers = sorted({r["resource"] for r in facts.requests})
    if evidence:
        return _result("verified", evidence + [f"servers requested: {', '.join(servers)}"])
    return _result(
        "undetectable",
        [
            f"servers requested: {', '.join(servers)}",
            "missing: bounded waiting room, overflow or cancel_pending",
        ],
    )


def dining_philosophers(facts: Facts) -> dict:
    if _distinct({r["name"] for r in facts.resources}, facts) < 2:
        return _result("refuted", ["fewer than two resources defined"])
    evidence = [f"hold and wait at {site}" for site in facts.holds]
    for function, sites in _by_function(facts.requests).items():
        names = {s["resource"] for s in sites}
        if len(names) >= 2:
            evidence.append(f"{function} requests {', '.join(sorted(names))}")
    if evidence:
        return _result("verified", evidence)
    return _result(
        "undetectable",
        [
            f"resources: {', '.join(sorted({r['name'] for r in facts.resources}))}",
            "missing: co-acquisition or hold and wait in one function",
        ],
    )


def _capacity_kinds(facts: Facts, resource: str) -> set[str]:
    return {"exclusive" if r["capacity"] == 1 else "shared" for r in _defined(facts, resource)}


def readers_writers(facts: Facts) -> dict:
    if not facts.requests:
        return _result("refuted", ["no resource request site in the package"])
    evidence = []
    classes = {}
    for site in facts.requests:
        classes.setdefault(site["resource"], set()).add(site["priority"])
    for function, sites in _by_function(facts.requests).items():
        names = {s["resource"] for s in sites}
        gates = [
            g for g in names if "exclusive" in _capacity_kinds(facts, g) and len(classes[g]) >= 2
        ]
        shared = [n for n in names if "shared" in _capacity_kinds(facts, n) and n not in gates]
        if gates and shared:
            evidence.append(
                f"{function} requests the shared `{shared[0]}` beside the exclusive `{gates[0]}`, "
                f"which two request classes (priorities {', '.join(sorted(map(str, classes[gates[0]])))}) "
                "contend for"
            )
    if evidence:
        return _result("verified", evidence)
    kinds = sorted({kind for r in facts.requests for kind in _capacity_kinds(facts, r["resource"])})
    return _result(
        "undetectable",
        [
            f"requested capacity kinds: {', '.join(kinds) or 'unresolved'}",
            "missing: an exclusive gate contended by two request classes beside a shared resource",
        ],
    )


def _handoffs(facts: Facts) -> list[str]:
    """Functions routing work between machines: in their body or a direct callee, a release and requests
    on two or more distinct resources."""
    requesting = _by_function(facts.requests)
    by_name = {}
    for function in facts.calls:
        by_name.setdefault(function.rsplit("::", 1)[1], []).append(function)
    found = []
    for function, called in sorted(facts.calls.items()):
        reach = {function} | {f for name in called for f in by_name.get(name, ())}
        names = {site["resource"] for f in reach for site in requesting.get(f, ())}
        if _distinct(names, facts) >= 2 and any(
            "<release>" in facts.calls.get(f, ()) for f in reach
        ):
            found.append(function)
    return found


def job_shop(facts: Facts) -> dict:
    names = {r["resource"] for r in facts.requests}
    if _distinct(names, facts) < 2:
        return _result("refuted", ["fewer than two resources requested"])
    stages = _by_function(facts.requests)
    staged = [
        f
        for f, sites in stages.items()
        if any(
            s["resource"] != o["resource"] or "*" in s["resource"]
            for s in sites
            for g, others in stages.items()
            if g != f
            for o in others
        )
    ]
    handoffs = _handoffs(facts)
    if len(staged) >= 2 and handoffs:
        return _result(
            "verified",
            [f"release and requests on distinct resources in {handoffs[0]}"]
            + [
                f"stage {f} requests {', '.join(sorted({s['resource'] for s in stages[f]}))}"
                for f in staged
            ],
        )
    missing = (
        "a release routing work to another resource"
        if len(staged) >= 2
        else "requests on distinct resources from separate stages"
    )
    return _result(
        "undetectable", [f"resources requested: {', '.join(sorted(names))}", f"missing: {missing}"]
    )


RULES = {
    "producer_consumer": producer_consumer,
    "sleeping_barber": sleeping_barber,
    "dining_philosophers": dining_philosophers,
    "readers_writers": readers_writers,
    "job_shop": job_shop,
}


# ----------------------------------------------------------------- document


def classify(facts: Facts) -> dict[str, dict]:
    return {canonical: RULES[canonical](facts) for canonical in CANONICALS}


def domain_record(entry: dict, source: str) -> dict:
    facts = package_facts((ROOT / entry["definition_path"]).parent)
    results = classify(facts)
    hypotheses = entry["canonical_pattern_hypotheses"]
    return {
        "id": entry["id"],
        "source": source,
        "binding_status": entry["canonical_binding_status"],
        "primitives": {
            "resources": sorted({r["name"] for r in facts.resources}),
            "stores": sorted({s["name"] for s in facts.stores}),
            "request_sites": len(facts.requests),
        },
        "hypotheses": [{"canonical": c, **results[c]} for c in hypotheses],
        "unhypothesised": [
            {"canonical": c, **results[c]}
            for c in CANONICALS
            if c not in hypotheses and results[c]["status"] == "verified"
        ],
    }


def calibration() -> list[dict]:
    return [
        {"canonical": c, "own_mechanism": RULES[c](canonical_facts(c))["status"]}
        for c in CANONICALS
    ]


def counts(domains: list[dict]) -> dict:
    rows = [h for d in domains for h in d["hypotheses"]]
    found = {status: sum(h["status"] == status for h in rows) for status in STATUSES}
    return {
        "domains": len(domains),
        "hypotheses": len(rows),
        **found,
        "unhypothesised": sum(len(d["unhypothesised"]) for d in domains),
    }


def adoption_candidates(domains: list[dict]) -> dict[str, list[str]]:
    """Per canonical, the domains whose code verifiably reimplements its mechanism."""
    found = {c: [] for c in CANONICALS}
    for domain in domains:
        for row in domain["hypotheses"] + domain["unhypothesised"]:
            if row["status"] == "verified":
                found[row["canonical"]].append(domain["id"])
    return {c: sorted(ids) for c, ids in found.items()}


def collect() -> dict:
    matrix = json.loads(MATRIX_JSON.read_text(encoding="utf-8"))
    domains = [domain_record(e, "domains") for e in matrix["domains"]]
    domains += [domain_record(e, "workload_domains") for e in matrix["workload_domains"]]
    domains.sort(key=lambda d: d["id"])
    return {
        "schema_version": SCHEMA_VERSION,
        "matrix_version": matrix["matrix_version"],
        "counts": counts(domains),
        "calibration": calibration(),
        "adoption_candidates": adoption_candidates(domains),
        "domains": domains,
    }


def load() -> dict:
    return json.loads(HYPOTHESES_JSON.read_text(encoding="utf-8"))


def dumps(document: dict) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def stale_message(expected: dict, actual: dict) -> str:
    text = difflib.unified_diff(
        dumps(expected).splitlines(),
        dumps(actual).splitlines(),
        "committed canonical-hypotheses.v1.json",
        "regenerated",
        lineterm="",
        n=1,
    )
    return (
        "docs/architecture/canonical-hypotheses.v1.json is stale: a domain's resources, stores or their "
        f"use changed, or a matrix hypothesis did.\nIf intended, regenerate with:\n    {REGENERATE}\n\n"
        + "\n".join(list(text)[:200])
    )


def render(document: dict) -> str:
    c = document["counts"]
    lines = [
        "## Counts",
        "",
        (
            f"Matrix `{document['matrix_version']}`: {c['domains']} domains, {c['hypotheses']} "
            f"hypotheses: {c['verified']} verified, {c['undetectable']} undetectable, {c['refuted']} refuted; "
            f"{c['unhypothesised']} unhypothesised mechanisms verified."
        ),
        "",
        "## Calibration",
        "",
        "| Canonical | Own mechanism |",
        "|---|---|",
    ]
    lines += [
        f"| `{row['canonical']}` | `{row['own_mechanism']}` |" for row in document["calibration"]
    ]
    lines += [
        "",
        "## Adoption candidates",
        "",
        "| Canonical | Domains that reimplement it |",
        "|---|---|",
    ]
    lines += [
        f"| `{c}` | {', '.join(f'`{d}`' for d in ids) or '—'} |"
        for c, ids in document["adoption_candidates"].items()
    ]
    lines += [
        "",
        "## Hypotheses",
        "",
        "| Domain | Hypothesis | Status | Evidence |",
        "|---|---|---|---|",
    ]
    for d in document["domains"]:
        for h in d["hypotheses"]:
            lines.append(
                f"| `{d['id']}` | `{h['canonical']}` | `{h['status']}` | {'; '.join(h['evidence'])} |"
            )
    lines += [
        "",
        "## Unhypothesised mechanisms",
        "",
        "| Domain | Canonical | Evidence |",
        "|---|---|---|",
    ]
    lines += [
        f"| `{d['id']}` | `{u['canonical']}` | {'; '.join(u['evidence'])} |"
        for d in document["domains"]
        for u in d["unhypothesised"]
    ]
    return "\n".join(lines) + "\n"


def generated_block(markdown: str) -> str:
    start, end = markdown.index(BEGIN) + len(BEGIN), markdown.index(END)
    return markdown[start:end].strip("\n") + "\n"


def write(document: dict | None = None) -> None:
    """Regenerate the JSON classification and the generated block of its Markdown."""
    document = collect() if document is None else document
    HYPOTHESES_JSON.write_text(dumps(document), encoding="utf-8")
    markdown = HYPOTHESES_MD.read_text(encoding="utf-8")
    head, tail = markdown[: markdown.index(BEGIN)], markdown[markdown.index(END) :]
    HYPOTHESES_MD.write_text(f"{head}{BEGIN}\n\n{render(document)}\n{tail}", encoding="utf-8")
