"""Write and check the ODCS v3 contracts of a published export (#1031).

One ``<dataset name>.odcs.yaml`` file per dataset, written to a directory of
its own outside the export partition, as the bindings document is: the
partition's files and its commit marker stay exactly as the canonical export
contract lays them out.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import yaml

from sose.export import ExportContractError, Manifest
from sose.export.bindings import check_bindings
from sose.export.contracts import (
    CONTRACT_SUFFIX,
    build_contracts,
    check_contracts,
    contract_file,
    to_yaml,
)

from .bindings import read_partition


def _bindings(bindings: Mapping | Path | str) -> Mapping:
    if isinstance(bindings, Mapping):
        return bindings
    return json.loads(Path(bindings).read_text(encoding="utf-8"))


def partition_contracts(directory: Path | str, bindings: Mapping | Path | str) -> dict[str, dict]:
    """The contracts of the export published at ``directory``, checked.

    ``bindings`` is the export's bindings document, or the path of its file.
    """
    document = _bindings(bindings)
    raw, files = read_partition(directory)
    return build_contracts(check_bindings(document, raw, files), document)


def write_contracts(directory: Path | str, output: Path | str,
                    bindings: Mapping | Path | str) -> dict[str, dict]:
    """Write one contract file per dataset of the export at ``directory`` into ``output``.

    A ``*.odcs.yaml`` file of ``output`` that names no dataset of this export, left
    by an earlier run, is removed; no other file is touched.
    """
    contracts = partition_contracts(directory, bindings)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    current = {contract_file(name) for name in contracts}
    for stale in output.glob(f"*{CONTRACT_SUFFIX}"):
        if stale.name not in current:
            stale.unlink()
    for name, contract in contracts.items():
        (output / contract_file(name)).write_bytes(to_yaml(contract))
    return contracts


def read_contracts(directory: Path | str) -> dict[str, dict]:
    """Every ``*.odcs.yaml`` file of ``directory``, by dataset name."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ExportContractError(f"{directory} is not a directory of contracts")
    return {path.name[:-len(CONTRACT_SUFFIX)]: yaml.safe_load(path.read_text(encoding="utf-8"))
            for path in sorted(directory.glob(f"*{CONTRACT_SUFFIX}"))}


def check_published_contracts(contracts: Path | str, bindings: Path | str,
                              directory: Path | str) -> Manifest:
    """Fail unless the contract files agree with the bindings and the export at ``directory``."""
    raw, files = read_partition(directory)
    return check_contracts(read_contracts(contracts), _bindings(bindings), raw, files)
