"""The ``sose commerce-export`` command (#1029).

The CLI imports this module at start, so it stays outside ``commerce_run`` and imports it
on use: the commerce domains need the optional ``simpy``, the CLI does not.
"""

from __future__ import annotations

import argparse
import json


def commerce_export_command(args: argparse.Namespace) -> int:
    """Run the configured organization to its cutoff, in memory or on ``--state``, and print the outcome."""
    from .commerce_run import PROFILES, generate_commerce_export

    persistence = None
    if args.state:
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        persistence = SQLiteIncrementalPersistence(args.state)
    try:
        result = generate_commerce_export(args.config or PROFILES[args.profile], args.output,
                                          persistence=persistence, max_triggers=args.max_triggers)
    finally:
        if persistence is not None:
            persistence.close()
    manifest = result.manifest or {}
    print(json.dumps({"output": str(result.output), "complete": result.complete,
                      "triggers_run": result.triggers_run, "next_tick": result.next_tick,
                      "cut": manifest.get("cut"), "references": manifest.get("references")},
                     indent=2, sort_keys=True))
    return 0
