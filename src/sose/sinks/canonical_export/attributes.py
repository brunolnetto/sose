"""Type entity attribute columns: declared by the domain, else inferred (decision 6).

Values are copied without coercion. A value that does not fit its column, or an
undeclared attribute whose values have more than one type, fails the export.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import datetime

from sose.domain.entity import Entity
from sose.export import RESERVED_ENTITY_COLUMNS, AttributeColumn, Column, ExportContractError
from sose.export.attributes import WHEN_OBSERVED
from sose.export.manifest import value_matches

ATTRIBUTE_SOURCE = "entity.attributes"
# bool before int: a bool is an int in Python, never in the export.
_INFERRED = ((bool, "boolean"), (int, "integer"), (float, "number"), (str, "string"),
             (datetime, "timestamp"), (dict, "json"), (list, "json"), (tuple, "json"))


def infer_type(label: str, value: object) -> str:
    for kind, column_type in _INFERRED:
        if isinstance(value, kind):
            return column_type
    raise ExportContractError(f"{label}: unsupported attribute value type {type(value).__name__}")


def _inferred_column(entity_type: str, name: str, values: Sequence[object]) -> Column:
    label = f"{entity_type}.{name}"
    types = {infer_type(label, value) for value in values if value is not None}
    if len(types) != 1:
        found = ", ".join(sorted(types)) or "only nulls"
        raise ExportContractError(
            f"{label}: cannot infer one column type ({found}); declare it in the domain"
        )
    return Column(name=name, type=types.pop(), nullable=None in values, role="authoritative",
                  source=ATTRIBUTE_SOURCE)


def _declared_columns(declared: Iterable[AttributeColumn], *, observed: set[str]) -> list[Column]:
    """Every declared column, but a ``when_observed`` one only if an entity carries it (#1041)."""
    return [Column(name=column.name, type=column.type, nullable=column.nullable,
                   role="authoritative", source=ATTRIBUTE_SOURCE)
            for column in declared if column.emit != WHEN_OBSERVED or column.name in observed]


def attribute_columns(entity_type: str, entities: Sequence[Entity],
                      declared: Iterable[AttributeColumn]) -> tuple[Column, ...]:
    """Declared columns in declaration order, then inferred ones sorted by name.

    A declared ``when_observed`` column is left out unless an entity of the type
    carries the attribute (#1041).
    """
    declared_here = {column.name: column for column in declared if column.entity_type == entity_type}
    names = sorted({name for entity in entities for name in entity.attributes})
    reserved = sorted(RESERVED_ENTITY_COLUMNS.intersection(names))
    if reserved:
        raise ExportContractError(f"{entity_type}: attributes collide with reserved columns {reserved}")
    columns = _declared_columns(declared_here.values(), observed=set(names))
    columns.extend(
        _inferred_column(entity_type, name, [entity.attributes.get(name) for entity in entities])
        for name in names if name not in declared_here
    )
    return tuple(columns)


def _timestamp(label: str, value: object) -> str:
    if isinstance(value, datetime):
        text = value.isoformat()
    elif isinstance(value, str):
        text = value
    else:
        raise ExportContractError(f"{label}: {value!r} is not a timestamp")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ExportContractError(f"{label}: {value!r} is not a timestamp") from exc
    if parsed.tzinfo is None or parsed.isoformat() != text:
        raise ExportContractError(f"{label}: {value!r} is not a timezone-aware isoformat() text")
    return text


def _json(label: str, value: object) -> object:
    if isinstance(value, tuple):
        value = list(value)
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ExportContractError(f"{label}: value is not plain JSON: {exc}") from exc
    return value


def export_value(label: str, column: Column, value: object) -> object:
    """The JSON value of one cell, refused if it does not fit ``column``."""
    if value is not None and column.type == "timestamp":
        value = _timestamp(label, value)
    elif value is not None and column.type == "json":
        value = _json(label, value)
    if not value_matches(column, value):
        raise ExportContractError(f"{label}: {value!r} does not fit a {column.type} column"
                                  + ("" if column.nullable else " (not nullable)"))
    return value
