"""Semantic bindings of the canonical export columns (#753, dataset bindings v1).

The export manifest says what each column *is* (type, role, source); this
registry says what each column *means* to a downstream catalog: a stable
semantic identifier, a value kind and a fidelity. It never restates a type,
role or nullability: those are read from the export manifest, and
``value_kind`` and ``fidelity`` are checked against them (``compatible``).

The registry is declarative data (#1032, ADR-0023 decision 7): one JSON file
per dataset kind and schema major, ``registry/<kind>.v<major>.json``, and the
gaps in ``registry/gaps.json``. Their JSON Schemas (``kind.schema.json``,
``gaps.schema.json``) sit beside them and are checked in the tests. This module
loads the files through ``importlib.resources``.

Fidelity:

- ``exact``: the column holds the named quantity, copied or derived by its
  declared rule. Never allowed on a ``projected`` column.
- ``assumed``: the value rests on a stated modelling assumption (``note``).
- ``proxy``: a nearby quantity standing in for the named one (``note``).
- ``missing``: the column exists but SOSE does not persist the value; every
  row holds null (``note``).

Gaps with no column at all are listed in ``GAPS``. Metric formulas stay in the
downstream catalog: nothing here computes or names a metric.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable

from .schema import ExportContractError

FIDELITIES = frozenset({"exact", "assumed", "proxy", "missing"})
# The column types a value kind may be stored as.
VALUE_KINDS = {
    "identifier": frozenset({"string"}),
    "category": frozenset({"string"}),
    "text": frozenset({"string"}),
    "timestamp": frozenset({"timestamp"}),
    "count": frozenset({"integer"}),
    "ordinal": frozenset({"integer"}),
    "quantity": frozenset({"integer", "number"}),
    # An amount of money in integer minor units; its currency is another column (#1033).
    "money_minor": frozenset({"integer"}),
    "flag": frozenset({"boolean"}),
    "document": frozenset({"json"}),
}
# Value kind of an entity attribute column, which the domain types but does not classify.
ATTRIBUTE_VALUE_KINDS = {"string": "text", "integer": "quantity", "number": "quantity",
                         "boolean": "flag", "timestamp": "timestamp", "json": "document"}
ATTRIBUTE_SEMANTIC_ID = "sose.entity.attribute"
TIME_BASIS = "sose_logical_time"


@dataclass(frozen=True, slots=True)
class ColumnSemantics:
    semantic_id: str
    value_kind: str
    meaning: str
    fidelity: str = "exact"
    note: str | None = None

    def __post_init__(self) -> None:
        if self.value_kind not in VALUE_KINDS or self.fidelity not in FIDELITIES:
            raise ExportContractError(f"{self.semantic_id}: unknown value kind or fidelity")
        if self.fidelity != "exact" and not self.note:
            raise ExportContractError(f"{self.semantic_id}: a {self.fidelity} binding needs a note")


@dataclass(frozen=True, slots=True)
class KindSemantics:
    """What one row of a dataset kind describes, and the meaning of its canonical columns."""

    describes: str
    grain: str
    columns: dict[str, ColumnSemantics]
    # Entity datasets also carry one domain attribute column per exported attribute.
    attribute_columns: bool = False
    absent_when: str = ""


@dataclass(frozen=True, slots=True)
class Gap:
    """A quantity a consumer may expect that the export has no column for."""

    semantic_id: str
    kind: str
    reason: str
    proxy_column: str | None = None
    proxy_note: str | None = None

    def to_dict(self) -> dict:
        return {"semantic_id": self.semantic_id, "kind": self.kind, "fidelity": "missing",
                "reason": self.reason, "proxy_column": self.proxy_column,
                "proxy_note": self.proxy_note, "tracking": TRACKING}


_REGISTRY = "registry"
_KIND_FILE = re.compile(r"(?P<kind>[a-z][a-z0-9_]*)\.v(?P<major>[1-9][0-9]*)\.json")
_GAPS_FILE = "gaps.json"


def _read(resource: Traversable) -> dict:
    return json.loads(resource.read_text(encoding="utf-8"))


def _kind(document: dict) -> KindSemantics:
    columns = {name: ColumnSemantics(**column) for name, column in document["columns"].items()}
    return KindSemantics(document["describes"], document["grain"], columns,
                         attribute_columns=document.get("attribute_columns", False),
                         absent_when=document.get("absent_when", ""))


def _kind_files(registry: Traversable) -> list[Traversable]:
    """The registry's kind files, ``<kind>.v<major>.json``, in name order."""
    return sorted((entry for entry in registry.iterdir() if _KIND_FILE.fullmatch(entry.name)),
                  key=lambda entry: entry.name)


def load_registry(registry: Traversable | None = None) -> tuple[dict, dict, tuple, str]:
    """Registry, money columns, gaps and tracking issue, read from the data files.

    ``registry`` defaults to the package's ``registry/`` directory.

    The files are validated by their JSON Schema in the tests, not here: this only
    checks that each file sits under the name of its kind and major.
    """
    registry = registry or files(__package__).joinpath(_REGISTRY)
    semantics: dict[tuple[str, int], KindSemantics] = {}
    money: dict[tuple[str, str], tuple[str, str]] = {}
    for resource in _kind_files(registry):
        document = _read(resource)
        named = _KIND_FILE.fullmatch(resource.name)
        key = (document["kind"], document["schema_major"])
        if key != (named["kind"], int(named["major"])):
            raise ExportContractError(f"{resource.name}: holds {key[0]} v{key[1]}")
        semantics[key] = _kind(document)
        for column, pair in document.get("money_columns", {}).items():
            money[(key[0], column)] = (pair["currency_column"], pair["exponent_column"])
    gaps = _read(registry.joinpath(_GAPS_FILE))
    return semantics, money, tuple(Gap(**gap) for gap in gaps["gaps"]), gaps["tracking"]


# Semantics per (kind, schema major), one data file each under ``registry/``.
# A new major needs its own file.
SEMANTICS: dict[tuple[str, int], KindSemantics]
# The (currency, exponent) columns of each money_minor column, by (kind, column).
MONEY_COLUMNS: dict[tuple[str, str], tuple[str, str]]
GAPS: tuple[Gap, ...]
SEMANTICS, MONEY_COLUMNS, GAPS, TRACKING = load_registry()


def kind_semantics(kind: str, schema_major: int) -> KindSemantics:
    try:
        return SEMANTICS[(kind, schema_major)]
    except KeyError:
        raise ExportContractError(
            f"no semantic bindings for dataset kind {kind!r} schema major {schema_major}"
        ) from None


def compatible(column_type: str, role: str, nullable: bool, semantics: ColumnSemantics) -> str | None:
    """Why a column cannot carry ``semantics``, or ``None`` when it can."""
    if column_type not in VALUE_KINDS[semantics.value_kind]:
        return f"a {semantics.value_kind} is never a {column_type} column"
    if role == "projected" and semantics.fidelity == "exact":
        return "a projected column cannot be bound as exact"
    if semantics.fidelity == "missing" and not nullable:
        return "a missing value needs a nullable column"
    return None
