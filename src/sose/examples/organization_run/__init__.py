"""Run any declared organization to one cutoff and write one coherent export (#1078).

Generalizes the integrated commerce run of #1029. An organization is declared as
data (:mod:`.declaration`, package data of :mod:`sose.examples.organizations`):
its jobs, the boundaries between them (each a declared contract), the steps of
one trigger and its bundled run configurations. :func:`admit` admits it,
:func:`generate_organization_export` runs it under one root seed to the cutoff
and writes the canonical export of every job at that logical instant, with
bindings, ODCS contracts, the seed manifest, the referential check collected from
the declarations (:mod:`.references`) and the manifest. ``sose
organization-export`` is its command line; ``sose commerce-export`` is the same
run of the ``commerce`` organization.
"""

from __future__ import annotations

from .admission import AdmittedOrganization, admit, organization_checks
from .config import OrganizationRunConfig, load_run_config, run_config_model
from .declaration import (
    ContractDeclaration,
    DomainDeclaration,
    OrganizationDeclaration,
    bundled_organizations,
    load_contract,
    load_domain,
    load_organization,
)
from .generate import OrganizationExport, generate_organization_export, verify_export
from .references import (
    Check,
    DanglingReferenceError,
    LastTick,
    Reference,
    check_references,
    load_entities,
)

__all__ = [
    "AdmittedOrganization",
    "Check",
    "ContractDeclaration",
    "DanglingReferenceError",
    "DomainDeclaration",
    "LastTick",
    "OrganizationDeclaration",
    "OrganizationExport",
    "OrganizationRunConfig",
    "Reference",
    "admit",
    "bundled_organizations",
    "check_references",
    "generate_organization_export",
    "load_contract",
    "load_domain",
    "load_entities",
    "load_organization",
    "load_run_config",
    "organization_checks",
    "run_config_model",
    "verify_export",
]
