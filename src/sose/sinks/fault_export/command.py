"""``sose inject-faults``: publish a faulted copy of a published export partition."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sose.export.faults import FaultProfile, FaultProfileError, parse_profile

from .publish import inject_partition


def load_profile(path: Path | str) -> FaultProfile:
    """Read and validate a ``sose.fault_profile`` JSON document."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FaultProfileError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise FaultProfileError(f"{path} must hold a JSON object")
    return parse_profile(data)


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "inject-faults",
        help="Publish a faulted copy of a canonical export partition, with its fault "
             "ledger (#707). The partition and the job store are only read.",
    )
    parser.add_argument("--export", required=True,
                        help="Partition directory holding manifest.json.")
    parser.add_argument("--profile", required=True, help="Fault profile JSON file.")
    parser.add_argument("--output", required=True,
                        help="Root of the faulted copy (sose_faults/ is created under it).")
    parser.add_argument("--control", action="store_true",
                        help="Inject nothing: publish the comparable fault-free baseline.")
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    result = inject_partition(args.export, load_profile(args.profile), args.output,
                              control=args.control)
    summary = {"path": str(result.path), "written": result.written,
               "control": result.document["control"],
               "profile_id": result.document["profile_id"],
               "datasets": {item["name"]: item["fault_count"]
                            for item in result.document["datasets"]}}
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0
