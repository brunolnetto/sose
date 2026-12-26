"""An integrated commerce run: one seed, one cutoff, one coherent export (#1029).

Opt-in. One configuration file (:mod:`.config`) describes one organization whose
storefront, Warehouse Fulfillment, Logistics, Warehouse Management and P2P jobs
run in workload mode under one root seed
(:class:`~sose.examples.commerce_organization.CommerceOrganization`).
:func:`generate_commerce_export` runs them to a common cutoff and writes the
canonical export of every job at that logical instant, with bindings, ODCS
contracts, the seed manifest, a referential check (:mod:`.references`) and
``commerce-manifest.json``. ``sose commerce-export`` is its command line.
:data:`SMALL_PROFILE` is the bundled small configuration.
"""

from __future__ import annotations

from pathlib import Path

from .config import COMPONENTS, CommerceRunConfig, load_config
from .generate import CommerceExport, generate_commerce_export
from .manifest import (
    COMMERCE_MANIFEST,
    source_commit,
    verify_commerce_export,
    write_commerce_export,
)
from .references import (
    REFERENCES,
    DanglingReferenceError,
    LastTick,
    Reference,
    check_references,
    load_entities,
)

__all__ = [
    "COMMERCE_MANIFEST",
    "COMPONENTS",
    "PROFILES",
    "REFERENCES",
    "SMALL_PROFILE",
    "CommerceExport",
    "CommerceRunConfig",
    "DanglingReferenceError",
    "LastTick",
    "Reference",
    "check_references",
    "generate_commerce_export",
    "load_config",
    "load_entities",
    "source_commit",
    "verify_commerce_export",
    "write_commerce_export",
]

# Bundled configuration files, by profile name.
PROFILES = {"small": Path(__file__).with_name("profiles") / "small.toml"}
SMALL_PROFILE = PROFILES["small"]
