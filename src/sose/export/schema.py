"""Dataset schemas, column roles and the schema-evolution rule (sections 5, 9)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

ROLES = frozenset({"identity", "authoritative", "derived", "projected", "operational"})
TYPES = frozenset({"string", "integer", "number", "boolean", "timestamp", "json"})
# resource_occupancy (#838) is the contract 1.1 addition, resource_preemption
# (#909) the 1.2 addition and posting_entry (#1033) the 1.3 addition; each is a
# minor (section 9).
KINDS = frozenset({"entity", "state_entry", "resource_interval", "resource_occupancy",
                   "resource_preemption", "job_trigger", "posting_entry"})
ENTITY_SCOPED_KINDS = frozenset({"entity", "state_entry", "resource_interval",
                                 "resource_occupancy", "resource_preemption"})
RESERVED_ENTITY_TYPE_PREFIX = "sose."
_VERSION = re.compile(r"[1-9][0-9]*\.(0|[1-9][0-9]*)")


class ExportContractError(ValueError):
    """A manifest, schema or dataset file breaks the canonical export contract."""


def major(version: str) -> int:
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ExportContractError(f"version must be MAJOR.MINOR, got {version!r}")
    return int(version.split(".")[0])


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool
    role: str
    source: str
    derivation: str | None = None

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ExportContractError(f"column {self.name!r}: unknown role {self.role!r}")
        if self.type not in TYPES:
            raise ExportContractError(f"column {self.name!r}: unknown type {self.type!r}")
        if not self.source:
            raise ExportContractError(f"column {self.name!r}: source is required")
        _check_derivation(self)

    @classmethod
    def from_dict(cls, data: Mapping) -> Column:
        return cls(**dict(data))

    def to_dict(self) -> dict:
        out = {"name": self.name, "type": self.type, "nullable": self.nullable,
               "role": self.role, "source": self.source}
        if self.derivation is not None:
            out["derivation"] = self.derivation
        return out


def _check_derivation(column: Column) -> None:
    if column.role in {"derived", "projected"} and not column.derivation:
        raise ExportContractError(f"column {column.name!r}: {column.role} needs a derivation")
    if column.role in {"authoritative", "operational"} and column.derivation is not None:
        raise ExportContractError(f"column {column.name!r}: {column.role} has no derivation")


@dataclass(frozen=True)
class DatasetSchema:
    name: str
    kind: str
    entity_type: str | None
    schema_version: str
    row_key: tuple[str, ...]
    columns: tuple[Column, ...]

    def __post_init__(self) -> None:
        major(self.schema_version)
        self._check_scope()
        self._check_columns()

    def _check_scope(self) -> None:
        if self.kind not in KINDS:
            raise ExportContractError(f"dataset {self.name!r}: unknown kind {self.kind!r}")
        if self.kind in ENTITY_SCOPED_KINDS:
            if not self.entity_type or self.entity_type.startswith(RESERVED_ENTITY_TYPE_PREFIX):
                raise ExportContractError(f"dataset {self.name!r}: invalid entity type")
            expected = f"{self.kind}.{self.entity_type}"
        else:
            if self.entity_type is not None:
                raise ExportContractError(f"dataset {self.name!r}: run-scoped, no entity type")
            expected = self.kind
        if self.name != expected:
            raise ExportContractError(f"dataset {self.name!r}: name must be {expected!r}")

    def _check_columns(self) -> None:
        by_name = self.by_name()
        if len(by_name) != len(self.columns):
            raise ExportContractError(f"dataset {self.name!r}: duplicate column")
        _require_role(self.name, by_name, "run_id", "identity")
        _require_role(self.name, by_name, "batch_id", "operational")
        operational = {c.name for c in self.columns if c.role == "operational"}
        if operational != {"batch_id"}:
            raise ExportContractError(f"dataset {self.name!r}: only batch_id may be operational")
        if not self.row_key or any(
            by_name.get(key) is None or by_name[key].role != "identity" for key in self.row_key
        ):
            raise ExportContractError(f"dataset {self.name!r}: row_key must name identity columns")

    def by_name(self) -> dict[str, Column]:
        return {column.name: column for column in self.columns}

    @property
    def major(self) -> int:
        return major(self.schema_version)


def _require_role(dataset: str, by_name: Mapping[str, Column], name: str, role: str) -> None:
    column = by_name.get(name)
    if column is None or column.role != role:
        raise ExportContractError(f"dataset {dataset!r}: {name} must be an {role} column")


def minor_compatible(old: Mapping[str, DatasetSchema], new: Mapping[str, DatasetSchema]) -> bool:
    """A minor version may only add datasets and nullable columns (section 9)."""
    return all(_dataset_minor_compatible(before, new.get(name)) for name, before in old.items())


def _dataset_minor_compatible(before: DatasetSchema, after: DatasetSchema | None) -> bool:
    if after is None or after.major != before.major or after.row_key != before.row_key:
        return False
    old_columns, new_columns = before.by_name(), after.by_name()
    if any(new_columns.get(name) != column for name, column in old_columns.items()):
        return False
    return all(new_columns[name].nullable for name in new_columns.keys() - old_columns.keys())
