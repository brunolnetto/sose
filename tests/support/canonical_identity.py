"""Canonical-mode byte identity harness (#702, ADR-0012 §compatibility).

Runs every built-in domain's canonical recurring job (default configuration,
no workload) for a fixed number of triggers on ``MemoryPersistence`` and
digests EVERY persisted collection with the durable codec: entities, the
ordered event log, commands, scheduled work, resource/store/container records,
job state, sink and boundary records. Nothing is summarised or counted only.

The same file runs against two source trees:

- the approved baseline (a recorded source commit), to write the baseline
  fixture once, by an explicit, reviewed decision: ``python
  tests/support/canonical_identity.py --source-commit SHA --out FILE`` with
  ``PYTHONPATH=<baseline checkout>/src``;
- the current tree, from ``tests/unit/sose/examples/test_canonical_byte_identity.py``.

It therefore uses only APIs present in both trees and records, per domain, why
a domain is not eligible instead of inventing a digest for it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import fields

HARNESS_VERSION = 1
TRIGGERS = 12
JOB_ID = "canonical-byte-identity"


def _encode(values, *, ordered: bool) -> list[str]:
    from sose.persistence.codec import dumps

    encoded = [dumps(value) for value in values]
    return encoded if ordered else sorted(encoded)


def _collections(persistence) -> dict[str, list[str]]:
    """Every collection of the committed memory state, codec-encoded."""
    state = persistence._state
    out: dict[str, list[str]] = {}
    for spec in fields(state):
        value = getattr(state, spec.name)
        if isinstance(value, dict):
            out[spec.name] = _encode(value.values(), ordered=False)
        elif isinstance(value, list):
            # Event-log order is part of the data.
            out[spec.name] = _encode(value, ordered=True)
        else:  # pragma: no cover - the memory state holds only dicts and lists
            out[spec.name] = [repr(value)]
    return out


def _digest(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def run_domain(name: str, *, triggers: int = TRIGGERS) -> dict[str, list[str]]:
    from sose.backends.simpy import SimPyBackend
    from sose.examples.catalog import builtin_catalog
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    persistence = MemoryPersistence()
    job = SimulationJob(
        job_id=JOB_ID, definition=builtin_catalog().get(name), persistence=persistence,
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    job.initialize({})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"canonical-{index}")
    return _collections(persistence)


def domain_record(name: str, *, triggers: int = TRIGGERS) -> dict[str, object]:
    try:
        collections = run_domain(name, triggers=triggers)
    except Exception as exc:  # recorded, never digested
        return {"status": "not_eligible", "reason": f"{type(exc).__name__}: {exc}"}
    non_empty = {key: lines for key, lines in collections.items() if lines}
    return {
        "status": "eligible",
        "digest": _digest([f"{key}:{_digest(lines)}" for key, lines in sorted(non_empty.items())]),
        "collections": {key: {"count": len(lines), "sha256": _digest(lines)}
                        for key, lines in sorted(non_empty.items())},
    }


def snapshot(*, triggers: int = TRIGGERS) -> dict[str, dict[str, object]]:
    from sose.examples.catalog import builtin_catalog

    return {name: domain_record(name, triggers=triggers) for name in builtin_catalog().names()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source-commit", required=True, help="commit the imported sose comes from")
    parser.add_argument("--out", required=True)
    parser.add_argument("--triggers", type=int, default=TRIGGERS)
    args = parser.parse_args(argv)
    import sose

    document = {
        "harness_version": HARNESS_VERSION,
        "source_commit": args.source_commit,
        "source_path": sose.__file__,
        "triggers": args.triggers,
        "job_id": JOB_ID,
        "domains": snapshot(triggers=args.triggers),
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
