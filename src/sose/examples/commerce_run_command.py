"""The ``sose organization-export`` and ``sose commerce-export`` commands (#1029, #1078).

The CLI imports this module at start, so it stays outside ``organization_run`` and
``commerce_run`` and imports them on use: the domains need the optional ``simpy``,
the CLI does not. ``commerce-export`` is ``organization-export --organization
commerce``: the same run, the same bytes.
"""

from __future__ import annotations

import argparse
import json


def _add_run_arguments(parser: argparse.ArgumentParser, profile_choices: list[str] | None) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", help="The run's configuration file (.toml or .json).")
    source.add_argument("--profile", choices=profile_choices, help="A bundled configuration.")
    parser.add_argument("--output", required=True, help="Directory of the export.")
    parser.add_argument(
        "--state",
        help="SQLite file of the run's durable state, so a stopped run resumes; in memory if omitted.",
    )
    parser.add_argument("--max-triggers", type=int,
                        help="Run at most this many triggers now; export once the cutoff is reached.")


def add_organization_parsers(subparsers) -> None:
    """Add ``organization-export`` and its ``commerce-export`` alias to the CLI."""
    organization = subparsers.add_parser(
        "organization-export",
        help="Run a declared organization to its cutoff and write its export (#1078).",
    )
    organization.add_argument(
        "--organization", required=True,
        help="A declared organization's id (such as commerce), or its declaration file (.toml or .json).",
    )
    _add_run_arguments(organization, None)
    organization.set_defaults(handler=organization_export_command)
    commerce = subparsers.add_parser(
        "commerce-export",
        help="Run the integrated commerce organization to its cutoff and write its export (#1029).",
    )
    _add_run_arguments(commerce, ["small"])
    commerce.set_defaults(handler=commerce_export_command, organization="commerce")


def _run(args: argparse.Namespace):
    # The runtime asks for simpy first, before any file is written.
    from .organization_run import admit, generate_organization_export
    from .organization_run.runtime import OrganizationRuntime  # noqa: F401

    organization = admit(args.organization)
    config = args.config or organization.declaration.profile(args.profile)
    persistence = None
    if args.state:
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        persistence = SQLiteIncrementalPersistence(args.state)
    try:
        return generate_organization_export(organization, config, args.output, persistence=persistence,
                                            max_triggers=args.max_triggers)
    finally:
        if persistence is not None:
            persistence.close()


def _outcome(result) -> dict:
    manifest = result.manifest or {}
    return {"output": str(result.output), "complete": result.complete,
            "triggers_run": result.triggers_run, "next_tick": result.next_tick,
            "cut": manifest.get("cut"), "references": manifest.get("references")}


def organization_export_command(args: argparse.Namespace) -> int:
    """Run the declared organization to its cutoff, in memory or on ``--state``, and print the outcome."""
    result = _run(args)
    outcome = {**_outcome(result), "organization": args.organization, "static_fingerprint": result.static_fingerprint}
    print(json.dumps(outcome, indent=2, sort_keys=True))
    return 0


def commerce_export_command(args: argparse.Namespace) -> int:
    """Run the commerce organization to its cutoff, in memory or on ``--state``, and print the outcome."""
    print(json.dumps(_outcome(_run(args)), indent=2, sort_keys=True))
    return 0
