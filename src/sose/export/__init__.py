"""Canonical export contract v1 (ADR-0013, TRD-0008).

Typed models, identity recipes, validation and the schema-evolution rule of
``docs/architecture/canonical-export-contract.md``. Producers (#751, #752) build
exports with these models; nothing here reads persistence or writes files.
"""

from .attributes import RESERVED_ENTITY_COLUMNS, AttributeColumn, check_attribute_columns
from .bindings import BINDINGS_CONTRACT, BINDINGS_VERSION, build_bindings, check_bindings
from .contracts import ODCS_API_VERSION, build_contracts, check_contracts
from .identity import batch_id, dataset_id, export_id, run_id, store_namespace
from .manifest import (
    CONTRACT,
    CONTRACT_VERSION,
    Cut,
    DatasetEntry,
    Manifest,
    Run,
    encode_row,
    encode_rows,
    parse_manifest,
    validate_dataset_file,
)
from .organization import NotOneOrganization, SharedOrganization, shared_organization
from .schema import (
    ROLES,
    TYPES,
    Column,
    DatasetSchema,
    ExportContractError,
    major,
    minor_compatible,
)

__all__ = [
    "BINDINGS_CONTRACT",
    "BINDINGS_VERSION",
    "CONTRACT",
    "CONTRACT_VERSION",
    "ODCS_API_VERSION",
    "RESERVED_ENTITY_COLUMNS",
    "ROLES",
    "TYPES",
    "AttributeColumn",
    "Column",
    "Cut",
    "DatasetEntry",
    "DatasetSchema",
    "ExportContractError",
    "Manifest",
    "NotOneOrganization",
    "Run",
    "SharedOrganization",
    "batch_id",
    "build_bindings",
    "build_contracts",
    "check_attribute_columns",
    "check_bindings",
    "check_contracts",
    "dataset_id",
    "encode_row",
    "encode_rows",
    "export_id",
    "major",
    "minor_compatible",
    "parse_manifest",
    "run_id",
    "shared_organization",
    "store_namespace",
    "validate_dataset_file",
]
