"""Generated seed map: which draws each catalog domain consumes (#943, part 1).

The map is derived from execution, never maintained by hand. ``DrawRecorder``
wraps the random source for the duration of a ``with`` block and records the
logical identity of every draw: root seed, RNG model, stream, mechanism and the
*type* of the keyed entity (never its id, so the map stays stable). The wrapped
calls return the original value unchanged; ``tests/unit/sose/architecture/
test_seed_map.py`` proves that a recorded run persists exactly the bytes of an
unrecorded one and of the #702 canonical baseline.

Each domain of ``builtin_catalog`` and ``metric_domain_catalog`` is run twice:

- its canonical reference run, exactly as the #702 byte-identity harness runs it
  (default configuration, ``TRIGGERS`` triggers, ``MemoryPersistence``);
- for domains with workload support, a shortened workload run (``WORKLOAD``,
  ``WORKLOAD_TRIGGERS``), so the workload arrival, attribute and decision draws
  appear in the map;
- for opt-in features that draw only when configured (``OPT_IN``), one more
  workload run with that configuration (and the decision weights of
  ``OPT_IN_DECISIONS``, when it needs them), so their streams appear too;
- for opt-in features that run only in a chain of jobs (``COMPOSED``), one run
  of that chain; the domain's run keeps the draws of its own streams
  (``<domain>/...``), since the other domains' draws belong to their own runs.

``docs/architecture/seed-map.v1.json`` is the committed result and the
generated block of ``docs/architecture/seed-map.md`` its rendering. Regenerate
both after a change that starts or stops consuming a stream, mechanism or
entity type with::

    python -c "from tests.support.seed_map import write; write()"
"""

from __future__ import annotations

import difflib
import importlib
import inspect
import json
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from tests.support import canonical_identity

ROOT = Path(__file__).resolve().parents[2]
MAP_JSON = ROOT / "docs/architecture/seed-map.v1.json"
MAP_MD = ROOT / "docs/architecture/seed-map.md"
BEGIN = "<!-- BEGIN GENERATED from seed-map.v1.json -->"
END = "<!-- END GENERATED -->"
REGENERATE = 'python -c "from tests.support.seed_map import write; write()"'

SCHEMA_VERSION = 1
TRIGGERS = canonical_identity.TRIGGERS
JOB_ID = canonical_identity.JOB_ID
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 2.0},
            "horizon": {"until": "PT24H", "max_cases": 12}}
WORKLOAD_TRIGGERS = 6
# Opt-in features that consume draws only when configured: one extra workload run
# each, with ``WORKLOAD`` and the given configuration (domain -> run name -> config).
OPT_IN = {
    "storefront": {
        # #1021: hourly ticks so one account registers and returns, changing its profile.
        "workload_accounts": {"tick_step": "PT1H", "step_interval": "PT1H", "accounts": {
            "size": 1, "link_probability": 1.0, "change_probability": 1.0}},
        # #1023: hourly ticks and a minutes-long order lifecycle, so the orders are promised,
        # delivered and returned twice inside the run; line_probability 0 also draws return_pick.
        "workload_item_returns": {
            "tick_step": "PT1H", "step_interval": "PT1H", "cancellation_window": "PT2M",
            "cancel_after": "PT1M", "delivery_lead_time": "PT1M", "return_after": "PT1M",
            "delivery_promise": {}, "item_returns": {
                "line_probability": 0.0, "second_return_after": "PT1H", "second_return_probability": 1.0}},
        # #1024: hourly ticks so visits start inside the run; two contacts a visit draw the
        # count, the campaign and the earlier contact's offset.
        "workload_campaign_contacts": {"tick_step": "PT1H", "step_interval": "PT1H",
                                       "campaign_contacts": {"count_weights": [0.0, 0.0, 1.0]}},
        # #1061: hourly ticks so the account returns and draws its closure, and its orders
        # draw a profile change at their placement.
        "workload_account_lifecycle": {"tick_step": "PT1H", "step_interval": "PT1H", "accounts": {
            "size": 1, "link_probability": 1.0, "closure_probability": 1.0,
            "checkout_change_probability": 1.0}},
    },
}
# Decision weights an opt-in run needs to reach its draws, merged into ``WORKLOAD``
# (domain -> run name -> decisions); a run not named here uses ``WORKLOAD`` as is.
OPT_IN_DECISIONS = {
    "storefront": {
        # #1023: every visit buys at once and returns its order.
        "workload_item_returns": {
            "browse": {"view_product": 0.0, "add_to_cart": 1.0, "leave": 0.0},
            "cart": {"keep_browsing": 0.0, "add_viewed": 0.0, "remove_item": 0.0, "checkout": 1.0,
                     "abandon_cart": 0.0},
            "pay": {"submit_payment": 1.0, "abandon_checkout": 0.0},
            "authorization": {"authorize": 1.0, "decline": 0.0},
            "after_purchase": {"keep_order": 0.0, "cancel_order": 0.0, "return_order": 1.0}},
        # #1061: every visit buys at once, so its order draws the checkout change.
        "workload_account_lifecycle": {
            "browse": {"view_product": 0.0, "add_to_cart": 1.0, "leave": 0.0},
            "cart": {"keep_browsing": 0.0, "add_viewed": 0.0, "remove_item": 0.0, "checkout": 1.0,
                     "abandon_cart": 0.0},
            "pay": {"submit_payment": 1.0, "abandon_checkout": 0.0},
            "authorization": {"authorize": 1.0, "decline": 0.0}},
    },
}
# Opt-in features that draw only inside a chain of jobs on one persistence:
# domain -> run name -> (description, "module:function"). The function runs the
# chain on a fresh ``MemoryPersistence`` and returns the persistence. The run keeps
# only the draws of the domain's own streams (``<domain>/...``).
_DIGITAL = ("the tests.support.digital_service chain (marketing_funnel workload, sales_pipeline "
            "marketing_intake, subscription_saas sales_intake, product_usage subscription_intake); draws of "
            "{domain}/* streams")
COMPOSED = {
    # #1079: the digital service provider, linked only by boundary messages.
    "sales_pipeline": {
        "marketing_intake": (_DIGITAL.format(domain="sales_pipeline"), "tests.support.digital_service:seed_map_run"),
    },
    "subscription_saas": {
        "sales_intake": (_DIGITAL.format(domain="subscription_saas"), "tests.support.digital_service:seed_map_run"),
    },
    "product_usage": {
        "subscription_intake": (_DIGITAL.format(domain="product_usage"),
                                "tests.support.digital_service:seed_map_run"),
    },
    "cards_payments": {
        # #1077: Order to Cash bills its due receivable by card; the payment intake decides it.
        "payment_intake": (("the tests.support.order_to_cash_finance chain (order_to_cash card_billing, "
                            "cards_payments payment_intake, record_to_report posting_intake); draws of "
                            "cards_payments/* streams"),
                           "tests.support.order_to_cash_finance:seed_map_run"),
    },
    "order_to_cash": {
        # #1077: every card payment is declined, so each decline draws the next attempt's retry.
        "card_billing": (("the tests.support.order_to_cash_finance chain with every payment declined "
                          "(order_to_cash card_billing, cards_payments payment_intake, record_to_report "
                          "posting_intake); draws of order_to_cash/* streams"),
                         "tests.support.order_to_cash_finance:seed_map_retry_run"),
    },
    "p2p": {
        # #1028: the supplier population buys the warehouse network's reorders.
        "population": (("the tests.support.procured_network chain (storefront workload, "
                        "warehouse_fulfillment storefront_intake with origin_warehouses, "
                        "warehouse_management network with purchasing=p2p, p2p population); "
                        "draws of p2p/* streams"),
                       "tests.support.procured_network:seed_map_run"),
        # #1077: the same population buys a manufacturing plant's material requests.
        "material_intake": (("the tests.support.procured_manufacturing chain (manufacturing without "
                             "auto_seed_material, p2p population with material_intake sources=manufacturing); "
                             "draws of p2p/* streams"),
                            "tests.support.procured_manufacturing:seed_map_run"),
    },
    "warehouse_management": {
        # #1027: the network picks the fulfillment's shipments, replenishes and counts.
        "network": (("the tests.support.fulfillment_network chain (storefront workload, "
                     "warehouse_fulfillment storefront_intake with origin_warehouses, "
                     "warehouse_management network); draws of warehouse_management/* streams"),
                    "tests.support.fulfillment_network:seed_map_run"),
    },
    "logistics": {
        # #1029: the five jobs of one organization, every seed derived from one root seed.
        "commerce_run": (("the tests.support.commerce_run chain (storefront, warehouse_fulfillment, "
                          "p2p, warehouse_management and logistics under one root seed); draws of "
                          "logistics/* streams"),
                         "tests.support.commerce_run:seed_map_run"),
        # #1058: the same chain with route exceptions, so the exception draws appear.
        "route_exceptions": (("the tests.support.storefront_delivery chain with route_exceptions "
                              "(storefront workload, warehouse_fulfillment storefront_intake, logistics "
                              "fulfillment_intake with route_exceptions); draws of logistics/* streams"),
                             "tests.support.storefront_delivery:seed_map_exceptions_run"),
        # #1059: the same chain with problems that spread, so the spread draws appear.
        "exception_spread": (("the tests.support.storefront_delivery chain with route_exceptions.spread "
                              "(storefront workload, warehouse_fulfillment storefront_intake, logistics "
                              "fulfillment_intake with route_exceptions and spread); draws of logistics/* "
                              "streams"),
                             "tests.support.storefront_delivery:seed_map_spread_run"),
        # #1060: the spreading chain with a recording lag, so the lag draws appear.
        "recording_lag": (("the tests.support.storefront_delivery chain with route_exceptions.spread and "
                           "recording_lag (storefront workload, warehouse_fulfillment storefront_intake, "
                           "logistics fulfillment_intake); draws of logistics/* streams"),
                          "tests.support.storefront_delivery:seed_map_lag_run"),
        # #1026: storefront -> warehouse_fulfillment -> logistics, by boundary messages.
        "fulfillment_intake": (("the tests.support.storefront_delivery chain (storefront "
                                "workload, warehouse_fulfillment storefront_intake, logistics "
                                "fulfillment_intake); draws of logistics/* streams"),
                               "tests.support.storefront_delivery:seed_map_run"),
    },
    "warehouse_fulfillment": {
        # #1027: shipments leave from the network's warehouses (the intake's origin draw).
        "network_intake": (("the tests.support.fulfillment_network chain (storefront workload, "
                            "warehouse_fulfillment storefront_intake with origin_warehouses, "
                            "warehouse_management network); draws of warehouse_fulfillment/* streams"),
                           "tests.support.fulfillment_network:seed_map_run"),
        # #1025: storefront -> warehouse_fulfillment, by boundary messages.
        "storefront_intake": (("the tests.support.storefront_fulfillment chain (storefront "
                               "workload, warehouse_fulfillment storefront_intake); draws of "
                               "warehouse_fulfillment/* streams"),
                              "tests.support.storefront_fulfillment:seed_map_run"),
    },
}
NOT_MAPPED = {
    "fleet_management": (
        "not a catalog domain: its population, telemetry and anomaly generators draw "
        "from CounterRandomSource(config.seed) outside SimulationJob; its streams are "
        "declared in sose.examples.fleet_management (STREAMS)"),
    "sose.organizational": (
        "reference experiments, not catalog domains: per-replication seeds are "
        "scoped_seed(root_seed, crn_group, replication) and frozen by ADR-0007 gates"),
}


@dataclass(frozen=True, order=True, slots=True)
class Draw:
    root_seed: int
    rng_model: str
    stream: str
    mechanism: str
    entity_type: str


_INDEX = re.compile(r":\d+(?=:|$)")


def mechanism_family(mechanism: str) -> str:
    """The mechanism with its numeric segments (visit, item index) folded to ``<n>``."""
    return _INDEX.sub(":<n>", mechanism)


def entity_type(stream: str, entity_id: object) -> str:
    """The stable type of a draw's keyed entity; never its id."""
    if stream.startswith("workload/"):
        return "workload-case"
    if isinstance(entity_id, tuple) and entity_id:
        head = entity_id[0]
        if stream == "scenario-activation":
            return f"trigger:{head}"
        if isinstance(head, str):
            return head
    return type(entity_id).__name__


@dataclass
class DrawRecorder:
    """Opt-in recording wrapper around both RNG models; values pass through."""

    draws: set[Draw] = field(default_factory=set)

    def record(self, root_seed: int, rng_model: str, stream: str, mechanism: str,
               entity_id: object) -> None:
        self.draws.add(Draw(root_seed, rng_model, stream, mechanism_family(mechanism),
                            entity_type(stream, entity_id)))

    @contextmanager
    def installed(self) -> Iterator[DrawRecorder]:
        from sose.core import randomness

        for site in ("sose.probability.runtime", "sose.scenarios.engine"):
            importlib.import_module(site)  # bind the draw sites before scanning them

        counter = randomness.CounterRandomSource._counter
        original = randomness.draw_uniform
        recorder = self

        def recording_counter(source, *, stream, entity_id, mechanism, draw_index):
            value = counter(source, stream=stream, entity_id=entity_id,
                            mechanism=mechanism, draw_index=draw_index)
            recorder.record(source.root_seed, "counter", stream, mechanism, entity_id)
            return value

        def recording_draw_uniform(source, *, stream, entity_id, mechanism,
                                   draw_index=0, legacy_scope):
            value = original(source, stream=stream, entity_id=entity_id,
                             mechanism=mechanism, draw_index=draw_index,
                             legacy_scope=legacy_scope)
            if isinstance(source, randomness.RandomSource):  # counter draws record above
                recorder.record(source.root_seed, "legacy", stream, mechanism, entity_id)
            return value

        bound = [module for name, module in list(sys.modules.items())
                 if name.startswith("sose") and getattr(module, "draw_uniform", None) is original]
        randomness.CounterRandomSource._counter = recording_counter
        for module in bound:
            module.draw_uniform = recording_draw_uniform
        try:
            yield self
        finally:
            randomness.CounterRandomSource._counter = counter
            # Rescan: a module first imported inside the block bound the wrapper too.
            for name, module in list(sys.modules.items()):
                if name.startswith("sose") and getattr(module, "draw_uniform", None) is recording_draw_uniform:
                    module.draw_uniform = original


def run(definition, *, workload: dict | None = None, config: dict | None = None) -> dict[str, list[str]]:
    """One reference run; the persisted collections, codec-encoded."""
    from sose.backends.simpy import SimPyBackend
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    persistence = MemoryPersistence()
    job = SimulationJob(job_id=JOB_ID, definition=definition, persistence=persistence,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    if workload is None:
        job.initialize({})
        triggers, prefix = TRIGGERS, "canonical"
    else:
        job.initialize(config or {}, workload=workload)
        triggers, prefix = WORKLOAD_TRIGGERS, "workload"
    for index in range(triggers):
        job.run_trigger(trigger_id=f"{prefix}-{index}")
    return canonical_identity._collections(persistence)


def run_composed(target: str) -> dict[str, list[str]]:
    """One ``COMPOSED`` chain run; the persisted collections, codec-encoded."""
    module, function = target.split(":")
    return canonical_identity._collections(getattr(importlib.import_module(module), function)())


def digest(collections: dict[str, list[str]]) -> str:
    """The #702 harness digest of a run's non-empty collections."""
    return canonical_identity._digest([
        f"{key}:{canonical_identity._digest(lines)}"
        for key, lines in sorted(collections.items()) if lines])


def _root_seeds(draws: set[Draw], default_seed: int | None) -> list[dict[str, object]]:
    seeds = sorted({draw.root_seed for draw in draws})
    return [{"seed": seed,
             "source": "domain_default" if seed == default_seed else "derived"}
            for seed in seeds]


def summarize(draws: set[Draw], default_seed: int | None) -> dict[str, object]:
    return {
        "root_seeds": _root_seeds(draws, default_seed),
        "rng_models": sorted({draw.rng_model for draw in draws}),
        "streams": sorted({draw.stream for draw in draws}),
        "mechanisms": sorted({draw.mechanism for draw in draws}),
        "draws": [[stream, mechanism, entity] for stream, mechanism, entity in sorted(
            {(draw.stream, draw.mechanism, draw.entity_type) for draw in draws})],
    }


def _catalogs() -> list[tuple[str, object]]:
    from sose.examples.catalog import builtin_catalog, metric_domain_catalog

    return [("builtin", builtin_catalog()), ("metric", metric_domain_catalog())]


def _default_seed(definition) -> int | None:
    spec = definition.config_model.model_fields.get("random_seed")
    return None if spec is None else spec.default


def _seed_declared_in(definition) -> str:
    """The config class whose own body declares the ``random_seed`` default."""
    for klass in definition.config_model.__mro__:
        if "random_seed" in inspect.get_annotations(klass):
            return f"{klass.__module__}.{klass.__qualname__}"
    return "unknown"  # pragma: no cover - every catalog config has random_seed


Observer = Callable[[str, str, dict[str, list[str]], dict[str, list[str]] | None], None]


def _observe(execute: Callable[[], dict[str, list[str]]], *, recorder, observer, run_id,
             prove) -> None:
    baseline = execute() if prove else None
    with recorder.installed():
        recorded = execute()
    if observer is not None:
        observer(run_id, digest(recorded), recorded, baseline)


def _opt_in_workload(name: str, mode: str) -> dict:
    decisions = OPT_IN_DECISIONS.get(name, {}).get(mode)
    return WORKLOAD if decisions is None else {**WORKLOAD, "decisions": decisions}


def _runner(definition, workload, config) -> Callable[[], dict[str, list[str]]]:
    return lambda: run(definition, workload=workload, config=config)


def _composed_runner(target: str) -> Callable[[], dict[str, list[str]]]:
    return lambda: run_composed(target)


def collect(*, observer: Observer | None = None, prove: bool = False) -> dict[str, object]:
    """Run every reference run under the recorder and build the map.

    With ``prove``, each run without a #702 baseline digest (metric-catalog and
    workload runs) is also executed unrecorded first; ``observer`` receives
    ``(run_id, recorded_digest, recorded, unrecorded)`` for each run, with
    ``unrecorded`` None for the builtin canonical runs the baseline pins.
    """
    domains: dict[str, object] = {}
    for catalog_name, catalog in _catalogs():
        for name in catalog.names():
            definition = catalog.get(name)
            default_seed = _default_seed(definition)
            runs: dict[str, object] = {}
            modes = [("canonical", None, None)] + (
                [("workload", WORKLOAD, None)] if definition.workload is not None else []) + [
                (mode, _opt_in_workload(name, mode), config) for mode, config in OPT_IN.get(name, {}).items()]
            runners = [(mode, _runner(definition, workload, config), None)
                       for mode, workload, config in modes]
            runners += [(mode, _composed_runner(target), f"{name}/")
                        for mode, (_, target) in COMPOSED.get(name, {}).items()]
            for mode, execute, own_prefix in runners:
                recorder = DrawRecorder()
                # #702 baseline digests already pin the builtin canonical runs.
                twin = prove and not (catalog_name == "builtin" and mode == "canonical")
                _observe(execute, recorder=recorder, observer=observer, run_id=f"{name}/{mode}",
                         prove=twin)
                draws = recorder.draws if own_prefix is None else {
                    draw for draw in recorder.draws if draw.stream.startswith(own_prefix)}
                runs[mode] = summarize(draws, default_seed)
            domains[name] = {
                "catalog": catalog_name,
                "default_random_seed": default_seed,
                "seed_declared_in": _seed_declared_in(definition),
                "runs": runs,
            }
    domains = dict(sorted(domains.items()))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "tests/support/seed_map.py",
        "regenerate": REGENERATE,
        "harness": {
            "canonical": {"job_id": JOB_ID, "triggers": TRIGGERS, "config": "domain defaults",
                          "horizon": "full #702 canonical byte-identity horizon"},
            "workload": {"job_id": JOB_ID, "triggers": WORKLOAD_TRIGGERS, "config": "domain defaults",
                         "spec": WORKLOAD,
                         "horizon": "shortened for CI (rate 2/h, at most 12 cases within 24h)",
                         "not_exercised": "attribute:* draws (the spec declares no attributes)"},
            "opt_in": {"spec": "the workload spec", "config": OPT_IN, "decisions": OPT_IN_DECISIONS},
            "composed": {domain: {mode: description for mode, (description, _) in chains.items()}
                         for domain, chains in COMPOSED.items()},
            "mechanism": "numeric segments (visit counters, item indices) folded to <n>",
            "entity_type": "transition: the entity type; scenario-activation: trigger kind; "
                           "workload/*: workload-case; otherwise the Python type of the key",
            "seed_sources": {"domain_default": "the domain config's random_seed default",
                             "derived": "any other root seed (e.g. scoped from another seed)"},
        },
        "domains": domains,
        "shared_default_seeds": shared_default_seeds(domains),
        "shared_consumed_root_seeds": shared_consumed_root_seeds(domains),
        "not_mapped": NOT_MAPPED,
    }


def _shared(users: dict[int, set[str]]) -> dict[str, list[str]]:
    return {str(seed): sorted(names) for seed, names in sorted(users.items()) if len(names) > 1}


def shared_default_seeds(domains: dict) -> dict[str, list[str]]:
    """Default ``random_seed`` values declared by more than one domain."""
    users: dict[int, set[str]] = {}
    for name, domain in domains.items():
        users.setdefault(domain["default_random_seed"], set()).add(name)
    return _shared(users)


def shared_consumed_root_seeds(domains: dict) -> dict[str, list[str]]:
    """Root seeds that more than one domain actually draws from."""
    users: dict[int, set[str]] = {}
    for name, domain in domains.items():
        for summary in domain["runs"].values():
            for seed in summary["root_seeds"]:
                users.setdefault(seed["seed"], set()).add(name)
    return _shared(users)


def load() -> dict:
    return json.loads(MAP_JSON.read_text(encoding="utf-8"))


def dumps(document: dict) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def drift(expected: dict, actual: dict) -> list[str]:
    """Human-readable per-domain changes from ``expected`` to ``actual``."""
    lines: list[str] = []
    old, new = expected.get("domains", {}), actual.get("domains", {})
    for name in sorted(old.keys() - new.keys()):
        lines.append(f"{name}: domain no longer mapped")
    for name in sorted(new.keys() - old.keys()):
        lines.append(f"{name}: new domain")
    for name in sorted(old.keys() & new.keys()):
        old_runs, new_runs = old[name]["runs"], new[name]["runs"]
        for mode in sorted(old_runs.keys() | new_runs.keys()):
            before, after = old_runs.get(mode, {}), new_runs.get(mode, {})
            for key in ("streams", "mechanisms", "draws", "root_seeds", "rng_models"):
                was = {json.dumps(item) for item in before.get(key, [])}
                now = {json.dumps(item) for item in after.get(key, [])}
                lines += [f"{name}/{mode}: started consuming {key[:-1]} {item}" for item in sorted(now - was)]
                lines += [f"{name}/{mode}: stopped consuming {key[:-1]} {item}" for item in sorted(was - now)]
    return lines


def stale_message(expected: dict, actual: dict) -> str:
    changes = drift(expected, actual) or ["(metadata only)"]
    text = difflib.unified_diff(dumps(expected).splitlines(), dumps(actual).splitlines(),
                                "committed seed-map.v1.json", "regenerated", lineterm="", n=1)
    return ("docs/architecture/seed-map.v1.json is stale: the draws consumed by a domain changed.\n"
            + "\n".join(changes)
            + f"\n\nIf the change is intended, regenerate the map and its Markdown with:\n    {REGENERATE}\n\n"
            + "\n".join(list(text)[:200]))


def _seed_label(summary: dict) -> str:
    return ", ".join(f"{seed['seed']} ({seed['source']})" for seed in summary["root_seeds"]) or "—"


def _codes(values) -> str:
    return ", ".join(f"`{value}`" for value in values) or "—"


def render(document: dict) -> str:
    domains = dict(sorted(document["domains"].items()))
    lines = ["## Summary", "",
             ("| Domain | Catalog | Default `random_seed` | Run | Root seed drawn (source) | RNG "
              "| Streams | Mechanisms | Draw keys |"),
             "|---|---|---|---|---|---|---|---|---|"]
    for name, domain in domains.items():
        for mode, summary in domain["runs"].items():
            lines.append(
                f"| `{name}` | {domain['catalog']} | {domain['default_random_seed']} | {mode} | "
                f"{_seed_label(summary)} | "
                f"{', '.join(summary['rng_models']) or '—'} | {_codes(summary['streams'])} | "
                f"{len(summary['mechanisms'])} | {len(summary['draws'])} |")
    lines += ["", "## Root seeds shared by several domains", "",
              "| Root seed | Declared as default by | Drawn from by |", "|---|---|---|"]
    declared, consumed = document["shared_default_seeds"], document["shared_consumed_root_seeds"]
    for seed in sorted(declared.keys() | consumed.keys(), key=int):
        lines.append(f"| {seed} | {_codes(declared.get(seed, []))} | {_codes(consumed.get(seed, []))} |")
    silent = [f"{name}/{mode}" for name, domain in domains.items()
              for mode, summary in domain["runs"].items() if not summary["draws"]]
    lines += ["", "## Runs with no draws", "",
              "Deterministic at the default configuration: " + _codes(silent) + ".", "",
              "## Draws per domain", "",
              "Each row is one `(stream, mechanism, entity type)` key the run consumed.", ""]
    for name, domain in domains.items():
        drawing = {mode: summary for mode, summary in domain["runs"].items() if summary["draws"]}
        if not drawing:
            continue
        lines += [f"### `{name}`", "",
                  (f"Default `random_seed` {domain['default_random_seed']}, declared in "
                   f"`{domain['seed_declared_in']}`."), ""]
        for mode, summary in drawing.items():
            lines += [(f"**{mode}** — root seed {_seed_label(summary)}; RNG "
                       f"{', '.join(summary['rng_models'])}."), "",
                      "| Stream | Mechanism | Entity type |", "|---|---|---|"]
            lines += [f"| `{stream}` | `{mechanism}` | `{entity}` |"
                      for stream, mechanism, entity in summary["draws"]]
            lines.append("")
    lines += ["## Not mapped", "", "| Constituent | Reason |", "|---|---|"]
    lines += [f"| `{name}` | {reason} |" for name, reason in document["not_mapped"].items()]
    return "\n".join(lines) + "\n"


def generated_block(markdown: str) -> str:
    start, end = markdown.index(BEGIN) + len(BEGIN), markdown.index(END)
    return markdown[start:end].strip("\n") + "\n"


def write(document: dict | None = None) -> None:
    """Regenerate the JSON map and the generated block of its Markdown."""
    document = collect() if document is None else document
    MAP_JSON.write_text(dumps(document), encoding="utf-8")
    markdown = MAP_MD.read_text(encoding="utf-8")
    head, tail = markdown[:markdown.index(BEGIN)], markdown[markdown.index(END):]
    MAP_MD.write_text(f"{head}{BEGIN}\n\n{rendered(document)}\n{tail}", encoding="utf-8")


def rendered(document: dict) -> str:
    """``render`` of ``document`` as committed: the JSON round-trip sorts every key, as ``load`` does."""
    return render(json.loads(dumps(document)))
