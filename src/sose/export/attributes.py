"""A domain's declared column types for exported entity attributes (decision 6).

A domain may declare the export column of an entity attribute. An undeclared
attribute is inferred from its values by the producer, and mixed types fail the
export. Declarations only describe the export: they never change how SOSE stores
an entity, so canonical bytes are unaffected.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from .schema import RESERVED_ENTITY_TYPE_PREFIX, TYPES, ExportContractError
from .semantics import VALUE_KINDS

# Contract section 5: entity datasets reserve these column names.
RESERVED_ENTITY_COLUMNS = frozenset({
    "run_id", "batch_id", "entity_id", "entity_type", "state", "version",
    "attribute_revision", "created_at", "updated_at",
})

ALWAYS = "always"
WHEN_OBSERVED = "when_observed"
EMIT_MODES = (ALWAYS, WHEN_OBSERVED)


@dataclass(frozen=True, slots=True)
class AttributeColumn:
    """The declared export column of one entity attribute.

    ``nullable`` defaults to ``False``: every exported entity of the type must
    then carry a non-null value, so the column does not change between cuts.
    ``meaning`` (what the attribute holds) and ``value_kind`` (identifier,
    ordinal, quantity, ... of ``semantics.VALUE_KINDS``) are passed to downstream
    catalogs by the dataset bindings manifest (#753). They never change the
    export files.

    ``emit`` is ``"always"`` (the default) or ``"when_observed"`` (#1041): the
    column is emitted only when an exported entity of the type carries the
    attribute, and must be nullable. The attribute column set is therefore
    run-dependent under one ``schema_version``; the bindings' ``schema_sha256``
    identifies the exact set (contract sections 5 and 9). A domain's
    ``configured_columns`` hook names the ``when_observed`` columns a run's
    configuration turns on; the export then emits them at every cut (#1067).
    """

    entity_type: str
    name: str
    type: str
    nullable: bool = False
    meaning: str | None = None
    value_kind: str | None = None
    emit: str = "always"

    def __post_init__(self) -> None:
        if not self.entity_type or self.entity_type.startswith(RESERVED_ENTITY_TYPE_PREFIX):
            raise ExportContractError(f"attribute column: invalid entity type {self.entity_type!r}")
        if not self.name or self.name in RESERVED_ENTITY_COLUMNS:
            raise ExportContractError(f"attribute column {self.name!r}: name is reserved or empty")
        if self.type not in TYPES:
            raise ExportContractError(f"attribute column {self.name!r}: unknown type {self.type!r}")
        if not isinstance(self.nullable, bool):
            raise ExportContractError(f"attribute column {self.name!r}: nullable must be a bool")
        _check_semantics(self)
        _check_emit(self)


def _check_semantics(column: AttributeColumn) -> None:
    """The optional meaning and value kind passed to catalogs (#753)."""
    if column.meaning is not None and (not isinstance(column.meaning, str) or not column.meaning):
        raise ExportContractError(f"attribute column {column.name!r}: meaning must be text")
    if column.value_kind is not None and column.type not in VALUE_KINDS.get(column.value_kind, ()):
        raise ExportContractError(
            f"attribute column {column.name!r}: value kind {column.value_kind!r} does not fit "
            f"a {column.type} column")


def _check_emit(column: AttributeColumn) -> None:
    if column.emit not in EMIT_MODES:
        raise ExportContractError(f"attribute column {column.name!r}: emit must be one of "
                                  f"{list(EMIT_MODES)}, not {column.emit!r}")
    if column.emit == WHEN_OBSERVED and not column.nullable:
        raise ExportContractError(f"attribute column {column.name!r}: emit={WHEN_OBSERVED!r} "
                                  "needs nullable=True")


def check_attribute_columns(columns: tuple[AttributeColumn, ...]) -> None:
    """Refuse a declaration that is not a tuple of unique ``AttributeColumn``s."""
    if not isinstance(columns, tuple) or not all(isinstance(c, AttributeColumn) for c in columns):
        raise ExportContractError("export attribute columns must be a tuple of AttributeColumn")
    keys = [(column.entity_type, column.name) for column in columns]
    if len(set(keys)) != len(keys):
        raise ExportContractError("export attribute columns declare an attribute twice")


def emitted_when_configured(columns: tuple[AttributeColumn, ...],
                            configured: Iterable[tuple[str, str]]) -> tuple[AttributeColumn, ...]:
    """``columns`` with each configured ``when_observed`` column emitted ``"always"`` (#1067).

    ``configured`` holds ``(entity_type, name)`` keys. A key that names no declared
    ``when_observed`` column is refused, so a hook cannot silently turn on nothing.
    """
    keys = set(configured)
    observed = {(column.entity_type, column.name) for column in columns if column.emit == WHEN_OBSERVED}
    unknown = sorted(keys - observed)
    if unknown:
        raise ExportContractError(f"configured columns {unknown} are not declared emit={WHEN_OBSERVED!r}")
    return tuple(replace(column, emit=ALWAYS) if (column.entity_type, column.name) in keys else column
                 for column in columns)
