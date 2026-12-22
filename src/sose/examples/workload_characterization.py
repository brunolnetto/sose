"""Declared workload characterizations of ITSM and Fleet (#906).

Two domains with different stochastic structure:

- **ITSM** covers the arrivals, the shares at its three ``always_enabled``
  decision points (``outcome``, ``closure``, ``follow_up``), the declared service
  (``handle_minutes``) and the ``start -> work`` transition, which the domain
  schedules exactly ``handle_minutes`` after ``start``. Waits for an agent or a
  manager are shaped by contention and have no mechanistic expectation.
- **Fleet** contributes arrivals only: it declares no decision point and no
  service model, and its trips are shaped by vehicle contention.

The seed lists are fixed here, before any run, and never tuned to a result:
``CI_SEEDS`` for the default suite, ``SCALE_SEEDS`` for the ``slow`` run.

``python -m sose.examples.workload_characterization OUT_DIR [--scale]`` writes
``<name>.json`` and ``<name>.md`` per characterization.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sose.examples.catalog import builtin_catalog
from sose.examples.fleet_management.definition import definition as fleet_definition
from sose.examples.workload_characterization_runner import characterize
from sose.workload.characterization import Characterization, render_json, render_markdown
from sose.workload.characterization_samples import ServiceProbe

CI_SEEDS = tuple(range(1, 9))
SCALE_SEEDS = tuple(range(1, 201))

ITSM = Characterization(
    name="itsm",
    definition=builtin_catalog().get("itsm"),
    config={"tick_step": "PT1H", "support_agent_capacity": 2},
    workload={
        "arrival": {"kind": "poisson", "rate": 3.0},
        "horizon": {"until": "PT8H"},
        "attributes": {
            "handle_minutes": {"kind": "uniform", "low": 10, "high": 40},
            "customer": {"kind": "categorical", "weights": {"a": 1.0, "b": 1.0}},
        },
    },
    triggers=12,
    arrival_bins=4,
    service_probe=ServiceProbe("start", "work"),
    not_derivable=(
        ("duration.agent_wait",
         "triaged -> assigned waits for a support agent; contention shapes it"),
        ("duration.escalation",
         "escalated -> resolved includes the wait for an escalation manager; contention shapes it"),
    ),
)

FLEET = Characterization(
    name="fleet_management",
    definition=fleet_definition,
    config={"tick_step": "PT1H"},
    workload={"arrival": {"kind": "poisson", "rate": 3.0}, "horizon": {"until": "PT8H"}},
    triggers=9,
    arrival_bins=4,
    not_derivable=(
        ("duration.trip", "trips wait for their staffed vehicle; contention shapes them"),
    ),
    notes=(("Fleet contributes arrivals only: it declares no decision point and no service model; "
            "decision shares and service durations are covered by ITSM."),),
)

CHARACTERIZATIONS = (ITSM, FLEET)


def write_reports(out_dir: Path, seeds=CI_SEEDS) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for profile in CHARACTERIZATIONS:
        data = characterize(profile, seeds)
        for suffix, text in ((".json", render_json(data)), (".md", render_markdown(data))):
            path = out_dir / f"{profile.name}{suffix}"
            path.write_text(text, encoding="utf-8")
            written.append(path)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--scale", action="store_true", help="use the scale seed list")
    args = parser.parse_args(argv)
    for path in write_reports(args.out_dir, SCALE_SEEDS if args.scale else CI_SEEDS):
        print(path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
