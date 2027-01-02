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
- ``ensure_requested`` / ``request`` with ``resource_name=``: a request site.
- ``put`` / ``ensure_put`` and ``get`` / ``ensure_selection`` with ``store_name=``: buffer
  sides. ``resources.cancel_pending`` (the receiver is checked: ``scheduler.cancel_pending``
  cancels a timer): a queued request given up. ``resources.release`` / ``withdraw``: a
  reservation released.
- *Wrappers*: a function that forwards a parameter as ``resource_name`` (to a request or
  another wrapper, by position or keyword), or takes ``resource_name`` itself. Its call
  sites are request sites, resolved by position or keyword.
- *Hold and wait*: a request inside an ``if`` whose test reads ``reservation_for``, or a
  name assigned from it, in the same function.
- *Canonical blocks* (ADR-0025): ``<...>namespace.name(local)`` resolves to ``local`` (the
  block's own name, prefixed or not), ``self.<property>`` to the expression the one-line
  ``@property`` returns, and a function returning a ``reservation_for`` read is a *hold
  probe*, read like ``reservation_for`` itself. Methods of a class are *ports*: a call to
  one carries the caller's hold state and guards, and the rules follow it one level.
  A guard that calls ``has_request`` is an idempotency check, not a completion check.
- *Trace*: a function's events with the package functions it calls inlined in call order,
  three levels down.

**Mechanisms.** Each is ``verified`` when the full shape is present, ``undetectable``
when only part of it is, ``plausible`` for a weaker form named by the rule (only
``job_shop`` has one), and ``no_primitive`` when the domain holds none of the SOSE
primitives the mechanism would use. Neither of the last two refutes the hypothesis: a
mechanism hand-rolled in entity attributes is invisible to these rules.

- ``producer_consumer``: a bounded store, with both a put and a get site.
- ``sleeping_barber``: requests on a finite server, plus queue admission or abandonment:
  one function that takes from a bounded store and requests a server (a bounded waiting
  room), or that requests a server and puts into a store (overflow), or a
  ``resources.cancel_pending``.
- ``dining_philosophers``: two distinct resources requested in one block (all or nothing
  for one holder, not separate loops or branches), or a hold-and-wait request.
- ``readers_writers``: one function requesting a shared resource (capacity other than the
  literal ``1``) beside an exclusive gate (capacity ``1``) that two request classes
  (distinct priorities) contend for.
- ``job_shop``: routed operations. ``verified``: a request whose resource is chosen from
  the job's data (a family or computed name, not a constant), past a completion check
  (an enclosing ``if`` or an earlier ``if ...: continue/return``) that reads the same job
  key as its ``request_id``, not a hold-and-wait, in a flow function; the package holds a
  release and two or more request sites. ``plausible``: only serial stages, where in the
  trace of one function a request on resource B follows a release, with another resource
  A requested earlier; the script or dispatcher fixes the order and the release need not
  be the same entity's. Flow functions exclude the tick dispatchers of a
  ``definition.py`` and scripted ``run_*`` paths: they fix the step order themselves.
  ``plausible`` is never an adoption candidate; it is listed apart, under its label.

**Calibration.** The five canonicals go through all five rules: each must verify its own
mechanism and no other, not even as ``plausible`` (``also_verified`` and
``also_plausible`` are empty). A mechanism verified in a domain
whose hypotheses omit it is reported as *unhypothesised*. The matrix is never edited here.
"""

from __future__ import annotations

import ast
import builtins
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
STATUSES = ("verified", "plausible", "undetectable", "no_primitive")
RESOURCE_CALLS = {"ResourceDefinition", "PreemptiveResourceDefinition"}
REQUEST_CALLS = {"ensure_requested", "request"}
PUT_CALLS = {"put", "ensure_put"}
GET_CALLS = {"get", "ensure_selection"}
RELEASE_CALLS = {"release", "withdraw"}
EVIDENCE_LIMIT = 8
TRACE_DEPTH = 3
NOISE = set(dir(builtins)) | {
    "engine",
    "backend",
    "persistence",
    "self",
    "resources",
    "stores",
    "config",
}


# ------------------------------------------------------------------ facts


@dataclass
class Function:
    """One function's primitive events, in source order."""

    name: str
    params: list[str]
    events: list[tuple] = field(default_factory=list)
    method: bool = False  # defined in a class: a canonical block's port, followed by the rules


@dataclass
class Facts:
    resources: list[dict] = field(default_factory=list)
    stores: list[dict] = field(default_factory=list)
    functions: dict[str, Function] = field(default_factory=dict)

    def events(self, kind: str) -> list[dict]:
        return [e[1] for f in self.functions.values() for e in f.events if e[0] == kind]

    @property
    def requests(self) -> list[dict]:
        return self.events("request")


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)


def _receiver(node: ast.Call) -> str:
    return ast.unparse(node.func.value) if isinstance(node.func, ast.Attribute) else ""


def _keyword(node: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in node.keywords if k.arg == name), None)


def _argument(node: ast.Call, position: int, keyword: str) -> ast.AST | None:
    return node.args[position] if len(node.args) > position else _keyword(node, keyword)


class _Module(ast.NodeVisitor):
    """The facts of one module. ``loops`` maps loop targets to their literal values; ``scope``
    is the innermost block (function, loop or branch) a request sits in."""

    def __init__(self, module, relative: str, facts: Facts, wrappers: dict) -> None:
        self.namespace, self.relative, self.facts = vars(module), relative, facts
        self.wrappers = wrappers
        self.loops: dict[str, list] = {}
        self.function = Function(f"{relative}::<module>", [])
        self.held: set[str] = set()
        self.scope: tuple = ("<module>",)
        self.holding = False
        self.assigned: dict[str, ast.AST] = {}
        self.properties: dict[str, ast.AST] = {}
        self.klass: str | None = None
        self.probes: set[str] = set()
        self.guards: list[set[str]] = []

    # -- name resolution: a constant, a module global, a literal loop target, or a pattern
    def values(self, node: ast.AST | None) -> list[str]:
        if node is None:
            return []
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
        if _namespaced(
            node
        ):  # a block's ``namespace.name(local)``: the local name, prefixed or not
            return self.values(node.args[0])
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and node.attr in self.properties
        ):
            return self.values(self.properties[node.attr])
        resolved = self._global(node)
        return [resolved] if isinstance(resolved, str) else [f"<{ast.unparse(node)}>"]

    def _global(self, node: ast.AST) -> object:
        if isinstance(node, ast.Name):
            return self.namespace.get(node.id)
        if isinstance(node, ast.Attribute):
            owner = self._global(node.value)
            return getattr(owner, node.attr, None) if owner is not None else None
        return None

    def tokens(self, node: ast.AST | None, depth: int = 2) -> set[str]:
        """Local names an expression is built from, through the function's assignments."""
        found = set()
        for name in (
            (n.id for n in ast.walk(node) if isinstance(n, ast.Name)) if node is not None else ()
        ):
            if name in NOISE:
                continue
            found.add(name)
            if depth and name in self.assigned:
                found |= self.tokens(self.assigned[name], depth - 1)
        return found

    def site(self, node: ast.AST) -> str:
        return f"{self.relative}:{node.lineno}"

    def _in_scope(self, scope: tuple, nodes: list) -> None:
        saved, guards, self.scope = self.scope, len(self.guards), scope
        for child in nodes:
            self.visit(child)
            if _early_exit(child):
                self.guards.append(self._guard(child.test, holding=False))
        self.scope = saved
        del self.guards[guards:]

    def visit_For(self, node: ast.For) -> None:
        bound = _loop_values(node.target, node.iter)
        self.loops.update(bound)
        self.visit(node.iter)
        self._in_scope(("for", node.lineno), node.body + node.orelse)
        for name in bound:
            self.loops.pop(name, None)

    def visit_While(self, node: ast.While) -> None:
        self.visit(node.test)
        self._in_scope(("while", node.lineno), node.body + node.orelse)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        saved = self.function, self.held, self.scope, self.holding
        params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
        self.function = Function(
            f"{self.relative}::{node.name}", params, method=self.klass is not None
        )
        self.facts.functions[self.function.name] = self.function
        self.held = {
            t.id
            for n in ast.walk(node)
            if isinstance(n, ast.Assign) and self._probe(n.value)
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        saved_locals = self.assigned, self.guards
        self.assigned = {
            t.id: n.value
            for n in ast.walk(node)
            if isinstance(n, ast.Assign)
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        self.guards, self.holding = [], False
        self._in_scope(("def", node.lineno), node.body)
        self.function, self.held, self.scope, self.holding = saved
        self.assigned, self.guards = saved_locals

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        saved, self.properties, self.klass = self.properties, _properties(node), node.name
        self.generic_visit(node)
        self.properties, self.klass = saved, None

    def _guard(self, test: ast.AST, holding: bool) -> set[str]:
        """The job key a completion check reads; none for hold tests and idempotency checks
        (``has_request``), which say nothing about a finished operation."""
        idempotent = any(
            isinstance(n, ast.Call) and _call_name(n) == "has_request" for n in ast.walk(test)
        )
        return set() if holding or idempotent else self.tokens(test)

    def _probe(self, node: ast.AST) -> bool:
        """A call reading whether a reservation is held: ``reservation_for`` or a probe wrapping it."""
        return isinstance(node, ast.Call) and _call_name(node) in {"reservation_for", *self.probes}

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        holding = any(
            self._probe(n) or (isinstance(n, ast.Name) and n.id in self.held)
            for n in ast.walk(node.test)
        )
        saved, self.holding = self.holding, self.holding or holding
        self.guards.append(self._guard(node.test, holding))
        self._in_scope(("if", node.lineno), node.body)
        self.guards.pop()
        self.holding = saved
        self._in_scope(("else", node.lineno), node.orelse)

    def visit_Call(self, node: ast.Call) -> None:
        for child in ast.iter_child_nodes(node):
            self.visit(child)
        name = _call_name(node)
        if name in RESOURCE_CALLS:
            self._on_resource(node, preemptive=name.startswith("Preemptive"))
        elif name == "StoreDefinition":
            self._on_store(node)
        elif name in self.wrappers and _keyword(node, "store_name") is None:
            index, param = self.wrappers[name]
            self._request(self.values(_argument(node, index, param)), node, wrapper=name)
        else:
            self._on_operation(name, node)

    def _on_resource(self, node: ast.Call, *, preemptive: bool) -> None:
        capacity = _argument(node, 1, "capacity")
        literal = capacity.value if isinstance(capacity, ast.Constant) else None
        for value in self.values(_argument(node, 0, "name")):
            self.facts.resources.append(
                {
                    "name": value,
                    "capacity": literal if literal is not None else ast.unparse(capacity),
                    "preemptive": preemptive,
                    "site": self.site(node),
                }
            )

    def _on_store(self, node: ast.Call) -> None:
        kind, capacity = _argument(node, 1, "kind"), _argument(node, 2, "capacity")
        bounded = capacity is not None and not (
            isinstance(capacity, ast.Constant) and capacity.value is None
        )
        for value in self.values(_argument(node, 0, "name")):
            self.facts.stores.append(
                {
                    "name": value,
                    "kind": kind.value if isinstance(kind, ast.Constant) else "fifo",
                    "bounded": bounded,
                    "site": self.site(node),
                }
            )

    def _emit(self, kind: str, **row) -> None:
        self.function.events.append((kind, {"function": self.function.name, **row}))

    def _request(self, names: list[str], node: ast.Call, *, wrapper: str | None = None) -> None:
        priority = _keyword(node, "priority")
        key = self.tokens(_keyword(node, "request_id"))
        keyed = bool(key) and any(key & guard for guard in self.guards)
        for value in names:
            self._emit(
                "request",
                resource=value,
                site=self.site(node),
                scope=self.scope,
                priority=ast.unparse(priority) if priority else None,
                holding=self.holding,
                routed="*" in value or value.startswith("<"),
                keyed=keyed,
            )
        if wrapper is not None:
            self._emit("call", callee=wrapper)

    def _on_operation(self, name: str | None, node: ast.Call) -> None:
        resource, store = _keyword(node, "resource_name"), _keyword(node, "store_name")
        if name in REQUEST_CALLS and resource is not None:
            if not (isinstance(resource, ast.Name) and resource.id in self.function.params):
                self._request(
                    self.values(resource), node
                )  # a forwarded parameter is its wrapper's call site
        elif name in PUT_CALLS | GET_CALLS and store is not None:
            self._emit(
                "put" if name in PUT_CALLS else "get",
                store=self.values(store)[0],
                site=self.site(node),
            )
        elif (
            name in RELEASE_CALLS and len(node.args) == 2 and _receiver(node).endswith("resources")
        ):
            self._emit("release", site=self.site(node))
        elif name == "cancel_pending" and _receiver(node).endswith("resources"):
            self._emit("cancel", site=self.site(node))
        elif name is not None:
            key = set().union(
                *(self.tokens(a) for a in [*node.args, *(k.value for k in node.keywords)])
            )
            self._emit(
                "call",
                callee=name,
                site=self.site(node),
                holding=self.holding,
                keyed=bool(key) and any(key & guard for guard in self.guards),
            )


def _namespaced(node: ast.AST) -> bool:
    """``<...>namespace.name(local)``: a canonical block's port naming its own resource or store."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "name"
        and ast.unparse(node.func.value).endswith("namespace")
        and len(node.args) == 1
    )


def _properties(node: ast.ClassDef) -> dict[str, ast.AST]:
    """A class's one-line ``@property`` methods: name -> the returned expression."""
    return {
        f.name: f.body[-1].value
        for f in node.body
        if isinstance(f, ast.FunctionDef)
        and any(getattr(d, "id", None) == "property" for d in f.decorator_list)
        and isinstance(f.body[-1], ast.Return)
        and f.body[-1].value is not None
    }


def _probes(trees: list[ast.Module]) -> set[str]:
    """Functions returning whether a reservation is held (they return a ``reservation_for`` read)."""
    return {
        f.name
        for tree in trees
        for f in ast.walk(tree)
        if isinstance(f, ast.FunctionDef)
        and any(
            isinstance(r, ast.Return)
            and r.value is not None
            and any(
                isinstance(c, ast.Call) and _call_name(c) == "reservation_for"
                for c in ast.walk(r.value)
            )
            for r in ast.walk(f)
        )
    }


def _early_exit(node: ast.AST) -> bool:
    """``if <test>: continue`` / ``return`` / ``raise``: the rest of the block runs only past the test."""
    return (
        isinstance(node, ast.If)
        and not node.orelse
        and len(node.body) == 1
        and isinstance(node.body[0], (ast.Continue, ast.Return, ast.Raise))
    )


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


def _wrappers(trees: list[ast.Module]) -> dict[str, tuple[int, str]]:
    """Functions that take the resource to request: name -> (position, parameter) of it.

    A wrapper forwards one of its parameters as ``resource_name`` to a request or to another
    wrapper (by position or keyword), or declares a ``resource_name`` parameter itself.
    """
    functions = [n for tree in trees for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    found: dict[str, tuple[int, str]] = {}
    changed = True
    while changed:
        changed = False
        for function in functions:
            params = [
                a.arg
                for a in function.args.posonlyargs + function.args.args + function.args.kwonlyargs
            ]
            forwarded = {"resource_name"} & set(params)
            for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
                name = _call_name(call)
                argument = (
                    _keyword(call, "resource_name")
                    if name in REQUEST_CALLS
                    else _argument(call, *found[name])
                    if name in found
                    else None
                )
                if isinstance(argument, ast.Name) and argument.id in params:
                    forwarded.add(argument.id)
            if forwarded and function.name not in found:
                param = min(forwarded)
                found[function.name] = (params.index(param), param)
                changed = True
    return found


def _scan(sources: list[tuple[object, Path]]) -> Facts:
    facts = Facts()
    trees = [
        (module, ast.parse(path.read_text(encoding="utf-8")), path) for module, path in sources
    ]
    wrappers, probes = _wrappers([t for _, t, _ in trees]), _probes([t for _, t, _ in trees])
    for module, tree, path in trees:
        visitor = _Module(module, path.relative_to(ROOT).as_posix(), facts, wrappers)
        visitor.probes = probes
        visitor.visit(tree)
    return facts


def _scan_source(module, source: str, relative: str = "probe.py") -> Facts:
    """The facts of one source text, resolved against ``module`` (for tests of the rules)."""
    facts, tree = Facts(), ast.parse(source)
    _Module(module, relative, facts, _wrappers([tree])).visit(tree)
    return facts


def package_facts(package_dir: Path) -> Facts:
    """The facts of every module under ``package_dir`` (a ``sose.examples`` package)."""
    sources = []
    for path in sorted(package_dir.rglob("*.py")):
        relative = path.relative_to(ROOT / "src").with_suffix("")
        sources.append(
            (importlib.import_module(".".join(relative.parts).removesuffix(".__init__")), path)
        )
    return _scan(sources)


def canonical_facts(canonical: str) -> Facts:
    """One canonical module, with the shared ``blocks`` and ``common`` code it runs through."""
    return _scan(
        [
            (
                importlib.import_module(f"sose.examples.canonical.{name}"),
                ROOT / f"src/sose/examples/canonical/{name}.py",
            )
            for name in ("blocks", "common", canonical)
        ]
    )


# ---------------------------------------------------------- mechanism rules


def _defined(facts: Facts, pattern: str) -> list[dict]:
    return [
        r
        for r in facts.resources
        if fnmatch.fnmatchcase(r["name"], pattern) or fnmatch.fnmatchcase(pattern, r["name"])
    ]


def _distinct(names: set[str]) -> int:
    """Distinct resources behind request or definition names; a family counts as two."""
    return sum(2 if "*" in name else 1 for name in names if not name.startswith("<"))


def _result(status: str, evidence: list[str]) -> dict:
    return {"status": status, "evidence": list(dict.fromkeys(evidence))[:EVIDENCE_LIMIT]}


def _by_function(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["function"], []).append(row)
    return grouped


def producer_consumer(facts: Facts) -> dict:
    if not facts.stores:
        return _result("no_primitive", ["no StoreDefinition in the package"])
    names = {s["name"] for s in facts.stores if s["bounded"]}
    put = [p for p in facts.events("put") if any(fnmatch.fnmatchcase(p["store"], n) for n in names)]
    get = [g for g in facts.events("get") if any(fnmatch.fnmatchcase(g["store"], n) for n in names)]
    evidence = [
        f"bounded store `{s['name']}` ({s['kind']}) at {s['site']}"
        for s in facts.stores
        if s["bounded"]
    ]
    if names and put and get:
        return _result(
            "verified", evidence + [f"put at {put[0]['site']}", f"get at {get[0]['site']}"]
        )
    missing = [
        label for label, ok in (("bounded store", names), ("put", put), ("get", get)) if not ok
    ]
    stores = [f"store `{s['name']}` at {s['site']}" for s in facts.stores]
    return _result("undetectable", stores + [f"missing: {', '.join(missing)}"])


def _methods(facts: Facts) -> dict[str, list[Function]]:
    by_name: dict[str, list[Function]] = {}
    for f in facts.functions.values():
        if f.method:
            by_name.setdefault(f.name.rsplit("::", 1)[1], []).append(f)
    return by_name


def _ports(facts: Facts, function: str, by_name: dict[str, list[Function]]) -> list[Function]:
    """The function and the block port methods it calls directly (one level)."""
    called = [e[1]["callee"] for e in facts.functions[function].events if e[0] == "call"]
    return [facts.functions[function]] + [m for name in called for m in by_name.get(name, ())]


def _port_calls(facts: Facts, kind: str) -> list[tuple[dict, list[dict]]]:
    """Calls to port methods: (call event, the callee's ``kind`` events)."""
    methods = {f.name.rsplit("::", 1)[1]: f for f in facts.functions.values() if f.method}
    return [
        (e[1], [x[1] for x in methods[e[1]["callee"]].events if x[0] == kind])
        for f in facts.functions.values()
        for e in f.events
        if e[0] == "call" and e[1]["callee"] in methods
    ]


def sleeping_barber(facts: Facts) -> dict:
    if not facts.requests:
        return _result("no_primitive", ["no resource request site in the package"])
    bounded = {s["name"] for s in facts.stores if s["bounded"]}
    evidence = []
    methods = _methods(facts)
    for function in sorted(facts.functions):
        own = [e for f in _ports(facts, function, methods) for e in f.events]
        if not any(kind == "request" for kind, _ in own):
            continue
        takes = [g for kind, g in own if kind == "get" and g["store"] in bounded]
        puts = [p for kind, p in own if kind == "put"]
        evidence += [
            f"waiting room `{g['store']}` taken before a server request in {function}"
            for g in takes
        ]
        evidence += [
            f"overflow put to `{p['store']}` beside a server request in {function}" for p in puts
        ]
    evidence += [
        f"queued request given up (resources.cancel_pending) at {c['site']}"
        for c in facts.events("cancel")
    ]
    servers = sorted({r["resource"] for r in facts.requests})
    if evidence:
        return _result("verified", evidence + [f"servers requested: {', '.join(servers)}"])
    return _result(
        "undetectable",
        [
            f"servers requested: {', '.join(servers)}",
            "missing: bounded waiting room, overflow or resources.cancel_pending",
        ],
    )


def dining_philosophers(facts: Facts) -> dict:
    if _distinct({r["name"] for r in facts.resources}) < 2:
        return _result("no_primitive", ["fewer than two resources defined"])
    evidence = [
        f"hold and wait: `{r['resource']}` requested while holding another, at {r['site']}"
        for r in facts.requests
        if r["holding"]
    ]
    evidence += [
        f"hold and wait: {call['callee']} requests `{rows[0]['resource']}` while holding another, at {call['site']}"
        for call, rows in _port_calls(facts, "request")
        if call["holding"] and rows
    ]
    for function, sites in _by_function(facts.requests).items():
        scopes: dict[tuple, set[str]] = {}
        for row in sites:
            scopes.setdefault(row["scope"], set()).add(row["resource"])
        evidence += [
            f"{function} acquires {', '.join(sorted(names))} together"
            for names in scopes.values()
            if _distinct(names) >= 2 and len(names) >= 2
        ]
    if evidence:
        return _result("verified", evidence)
    return _result(
        "undetectable",
        [
            f"resources: {', '.join(sorted({r['name'] for r in facts.resources}))}",
            "missing: two resources acquired in one block, or hold and wait",
        ],
    )


def _capacity_kinds(facts: Facts, resource: str) -> set[str]:
    return {"exclusive" if r["capacity"] == 1 else "shared" for r in _defined(facts, resource)}


def readers_writers(facts: Facts) -> dict:
    if not facts.requests:
        return _result("no_primitive", ["no resource request site in the package"])
    classes: dict[str, set] = {}
    for row in facts.requests:
        classes.setdefault(row["resource"], set()).add(row["priority"])
    evidence = []
    for function, sites in _by_function(facts.requests).items():
        names = {s["resource"] for s in sites}
        gates = sorted(
            g for g in names if "exclusive" in _capacity_kinds(facts, g) and len(classes[g]) >= 2
        )
        shared = sorted(
            n for n in names if "shared" in _capacity_kinds(facts, n) and n not in gates
        )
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


def _trace(
    facts: Facts, function: str, depth: int, seen: frozenset = frozenset(), by_name=None
) -> list[tuple]:
    """The function's events with package callees inlined in call order, ``depth`` levels down."""
    if by_name is None:
        by_name = {}
        for name in facts.functions:
            by_name.setdefault(name.rsplit("::", 1)[1], []).append(name)
    events = []
    for event in facts.functions[function].events:
        if event[0] != "call":
            events.append(event)
        elif depth > 0:
            for callee in by_name.get(event[1]["callee"], ()):
                if callee not in seen:
                    events += _trace(facts, callee, depth - 1, seen | {function}, by_name)
    return events


def _precedence(facts: Facts, function: str) -> str | None:
    """A request on resource B that follows, in one reconcile trace, a release of work on resource A."""
    before: set[str] = set()
    released = False
    for kind, row in _trace(facts, function, TRACE_DEPTH):
        if kind == "release" and before:
            released = True
        elif kind == "request" and not row["resource"].startswith("<"):
            later = row["resource"]
            earlier = sorted(a for a in before if a != later or "*" in later)
            if released and earlier and not row["holding"]:
                return (
                    f"{function}: `{earlier[0]}` requested, a reservation released, then `{later}` "
                    f"requested at {row['site']}"
                )
            before.add(later)
    return None


def _driver(function: str) -> bool:
    """Tick dispatchers of a ``definition.py`` and scripted ``run_*`` paths fix the step order themselves."""
    module, name = function.split("::")
    return module.endswith("/definition.py") or name.startswith("run_")


def job_shop(facts: Facts) -> dict:
    names = {r["resource"] for r in facts.requests}
    if _distinct(names) < 2:
        return _result("no_primitive", ["fewer than two resources requested"])
    routed = [
        r
        for r in facts.requests
        if r["routed"] and r["keyed"] and not r["holding"] and not _driver(r["function"])
    ]
    calls = [(c, rows) for c, rows in _port_calls(facts, "request") if rows]
    routed += [
        rows[0] | {"site": c["site"], "function": c["function"]}
        for c, rows in calls
        if c["keyed"]
        and not c["holding"]
        and not _driver(c["function"])
        and any(r["routed"] for r in rows)
    ]
    releases = facts.events("release")
    # one routed dispatch is not a route of operations; a port's callers are its operations
    operations = len({r["site"] for r in facts.requests} | {c["site"] for c, _ in calls})
    if routed and releases and operations >= 2:
        return _result(
            "verified",
            [
                f"route: `{r['resource']}` chosen from the job's data, requested past a "
                f"completion check on the same job key, at {r['site']} ({r['function']})"
                for r in routed
            ]
            + [f"release at {releases[0]['site']}"],
        )
    serial = [
        p
        for p in (
            _precedence(facts, f)
            for f in sorted(facts.functions)
            if not f.split("::")[0].endswith("/definition.py")
        )
        if p
    ]
    if serial:
        return _result(
            "plausible",
            [f"serial stages, not routed work: {serial[0]}"] + [f"also {p}" for p in serial[1:]],
        )
    return _result(
        "undetectable",
        [
            f"resources requested: {', '.join(sorted(names))}",
            "missing: a routed request past a completion check, or serial stages",
        ],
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
            if c not in hypotheses and results[c]["status"] in ("verified", "plausible")
        ],
    }


def calibration() -> list[dict]:
    """Every rule on every canonical: each verifies its own mechanism and no other (specificity)."""
    rows = []
    for canonical in CANONICALS:
        results = classify(canonical_facts(canonical))
        rows.append(
            {
                "canonical": canonical,
                "own_mechanism": results[canonical]["status"],
                "also_verified": sorted(
                    c for c, r in results.items() if c != canonical and r["status"] == "verified"
                ),
                "also_plausible": sorted(
                    c for c, r in results.items() if c != canonical and r["status"] == "plausible"
                ),
            }
        )
    return rows


def counts(domains: list[dict]) -> dict:
    rows = [h for d in domains for h in d["hypotheses"]]
    found = {status: sum(h["status"] == status for h in rows) for status in STATUSES}
    return {
        "domains": len(domains),
        "hypotheses": len(rows),
        **found,
        "unhypothesised": sum(
            u["status"] == "verified" for d in domains for u in d["unhypothesised"]
        ),
        "unhypothesised_plausible": sum(
            u["status"] == "plausible" for d in domains for u in d["unhypothesised"]
        ),
    }


def adoption_candidates(domains: list[dict], status: str = "verified") -> dict[str, list[str]]:
    """Per canonical, the domains whose code shows its mechanism with ``status``.

    Only ``verified`` domains are adoption candidates; ``plausible`` ones are listed apart,
    under that label, for a person to check.
    """
    found = {c: [] for c in CANONICALS}
    for domain in domains:
        for row in domain["hypotheses"] + domain["unhypothesised"]:
            if row["status"] == status:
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
        "plausible_not_candidates": {
            c: ids for c, ids in adoption_candidates(domains, "plausible").items() if ids
        },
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
            f"hypotheses: {c['verified']} verified, {c['plausible']} plausible, {c['undetectable']} undetectable, "
            f"{c['no_primitive']} without any primitive; {c['unhypothesised']} unhypothesised mechanisms verified "
            f"and {c['unhypothesised_plausible']} plausible."
        ),
        "",
        "## Calibration",
        "",
        "| Canonical | Own mechanism | Other mechanisms verified | Other mechanisms plausible |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| `{row['canonical']}` | `{row['own_mechanism']}` | {', '.join(row['also_verified']) or '—'} "
        f"| {', '.join(row['also_plausible']) or '—'} |"
        for row in document["calibration"]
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
        "## Plausible, not adoption candidates",
        "",
        "| Canonical | Domains with the pattern's weaker form (to check by hand) |",
        "|---|---|",
    ]
    lines += [
        f"| `{c}` | {', '.join(f'`{d}`' for d in ids)} |"
        for c, ids in document["plausible_not_candidates"].items()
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
        "| Domain | Canonical | Status | Evidence |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| `{d['id']}` | `{u['canonical']}` | `{u['status']}` | {'; '.join(u['evidence'])} |"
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
