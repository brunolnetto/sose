"""A domain's declared column types for exported entity attributes (decision 6).

A domain may declare the export column of an entity attribute. An undeclared
attribute is inferred from its values by the producer, and mixed types fail the
export. Declarations only describe the export: they never change how SOSE stores
an entity, so canonical bytes are unaffected.
"""

from __future__ import annotations

from dataclasses import dataclass

from .schema import RESERVED_ENTITY_TYPE_PREFIX, TYPES, ExportContractError

# Contract section 5: entity datasets reserve these column names.
RESERVED_ENTITY_COLUMNS = frozenset({
    "run_id", "batch_id", "entity_id", "entity_type", "state", "version",
    "attribute_revision", "created_at", "updated_at",
})


@dataclass(frozen=True, slots=True)
class AttributeColumn:
    """The declared export column of one entity attribute.

    ``nullable`` defaults to ``False``: every exported entity of the type must
    then carry a non-null value, so the column does not change between cuts.
    """

    entity_type: str
    name: str
    type: str
    nullable: bool = False

    def __post_init__(self) -> None:
        if not self.entity_type or self.entity_type.startswith(RESERVED_ENTITY_TYPE_PREFIX):
            raise ExportContractError(f"attribute column: invalid entity type {self.entity_type!r}")
        if not self.name or self.name in RESERVED_ENTITY_COLUMNS:
            raise ExportContractError(f"attribute column {self.name!r}: name is reserved or empty")
        if self.type not in TYPES:
            raise ExportContractError(f"attribute column {self.name!r}: unknown type {self.type!r}")
        if not isinstance(self.nullable, bool):
            raise ExportContractError(f"attribute column {self.name!r}: nullable must be a bool")


def check_attribute_columns(columns: tuple[AttributeColumn, ...]) -> None:
    """Refuse a declaration that is not a tuple of unique ``AttributeColumn``s."""
    if not isinstance(columns, tuple) or not all(isinstance(c, AttributeColumn) for c in columns):
        raise ExportContractError("export attribute columns must be a tuple of AttributeColumn")
    keys = [(column.entity_type, column.name) for column in columns]
    if len(set(keys)) != len(keys):
        raise ExportContractError("export attribute columns declare an attribute twice")
