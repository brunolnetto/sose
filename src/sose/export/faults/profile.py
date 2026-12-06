"""Versioned fault profile: rules, declared constraints and parsing (ADR-0015, TRD-0009).

A profile names which faults to inject into a *copy* of an exported dataset, at
which rate, and which validity constraints a data-quality check declares. It is
pure data: it reads no persistence and writes no file.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from sose.core.identity import deterministic_id

from ..manifest import encode_row, value_matches
from ..schema import Column, DatasetSchema, major
from .constraints import ColumnConstraint, FaultProfileError, is_int, is_number

PROFILE = "sose.fault_profile"
PROFILE_VERSION = "1.0"
FAULTS = ("duplicate", "late_arrival", "missing_value", "invalid_value", "schema_violation")
VARIANTS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "duplicate": ("copy",),
    "late_arrival": ("late",),
    "missing_value": ("null", "absent"),
    "invalid_value": ("constraint",),
    "schema_violation": ("type_mismatch", "unexpected_column"),
})
COLUMN_FAULTS = frozenset({"missing_value", "invalid_value", "schema_violation"})
_COMMON = frozenset({"rule_id", "fault", "dataset", "rate"})
# (required, optional) parameters of each fault, beyond the common ones.
_PARAMS: Mapping[str, tuple[frozenset[str], frozenset[str]]] = MappingProxyType({
    "duplicate": (frozenset(), frozenset({"copies"})),
    "late_arrival": (frozenset({"delay_seconds"}), frozenset()),
    "missing_value": (frozenset({"column"}), frozenset({"variant"})),
    "invalid_value": (frozenset({"column", "value"}), frozenset()),
    "schema_violation": (frozenset({"variant", "column", "value"}), frozenset()),
})
_PROFILE_KEYS = frozenset({"profile", "profile_version", "name", "revision", "seed",
                           "ingestion_column", "constraints", "rules"})
_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]*")


@dataclass(frozen=True)
class FaultRule:
    """One fault applied to the rows of one dataset with a per-row probability."""

    rule_id: str
    fault: str
    dataset: str
    rate: float
    column: str | None = None
    variant: str = ""
    value: object = None
    copies: int = 1
    delay_seconds: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.rule_id, str) or not _NAME.fullmatch(self.rule_id):
            raise FaultProfileError(f"invalid rule_id {self.rule_id!r}")
        if self.fault not in FAULTS:
            raise FaultProfileError(f"rule {self.rule_id}: unknown fault {self.fault!r}")
        if not self.variant:
            object.__setattr__(self, "variant", VARIANTS[self.fault][0])
        if self.variant not in VARIANTS[self.fault]:
            raise FaultProfileError(f"rule {self.rule_id}: invalid variant {self.variant!r}")
        if not isinstance(self.dataset, str) or not self.dataset:
            raise FaultProfileError(f"rule {self.rule_id}: dataset is required")
        if not is_number(self.rate) or not 0.0 <= self.rate <= 1.0:
            raise FaultProfileError(f"rule {self.rule_id}: rate must be in [0, 1]")
        self._check_parameters()

    def _check_parameters(self) -> None:
        has_column = isinstance(self.column, str) and bool(self.column)
        if has_column != (self.fault in COLUMN_FAULTS):
            raise FaultProfileError(f"rule {self.rule_id}: column is required exactly "
                                    "for missing_value, invalid_value and schema_violation")
        if not is_int(self.copies) or self.copies < 1:
            raise FaultProfileError(f"rule {self.rule_id}: copies must be an integer >= 1")
        late = self.fault == "late_arrival"
        if not is_int(self.delay_seconds) or (self.delay_seconds > 0) != late:
            raise FaultProfileError(f"rule {self.rule_id}: late_arrival needs delay_seconds > 0")
        if self.value is None and self.variant in {"constraint", "type_mismatch"}:
            raise FaultProfileError(f"rule {self.rule_id}: a null value is a missing_value")

    @classmethod
    def from_dict(cls, data: Mapping) -> FaultRule:
        fault = data.get("fault")
        if not isinstance(fault, str) or fault not in _PARAMS:
            raise FaultProfileError(f"unknown fault {fault!r}")
        required, optional = _PARAMS[fault]
        keys = set(data)
        if not (_COMMON | required) <= keys or keys - _COMMON - required - optional:
            raise FaultProfileError(f"rule {data.get('rule_id')!r}: {fault} takes "
                                    f"{sorted(_COMMON | required)} and optionally "
                                    f"{sorted(optional)}")
        return cls(**dict(data))

    def to_dict(self) -> dict:
        required, optional = _PARAMS[self.fault]
        return {name: getattr(self, name) for name in sorted(_COMMON | required | optional)}


@dataclass(frozen=True)
class FaultProfile:
    """A versioned, seeded set of fault rules and declared validity constraints."""

    name: str
    revision: int
    seed: int
    rules: tuple[FaultRule, ...]
    ingestion_column: str | None = None
    constraints: Mapping[str, Mapping[str, ColumnConstraint]] = field(default_factory=dict)
    profile_version: str = PROFILE_VERSION

    def __post_init__(self) -> None:
        self._check_fields()
        self._check_rules()

    def _check_fields(self) -> None:
        if major(self.profile_version) != major(PROFILE_VERSION):
            raise FaultProfileError(f"unsupported profile_version {self.profile_version!r}")
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise FaultProfileError(f"invalid profile name {self.name!r}")
        if not is_int(self.revision) or self.revision < 1:
            raise FaultProfileError("revision must be an integer >= 1")
        if not is_int(self.seed) or self.seed < 0:
            raise FaultProfileError("seed must be an integer >= 0")
        if self.ingestion_column == "" or not isinstance(self.ingestion_column, str | None):
            raise FaultProfileError("ingestion_column must be a non-empty string or null")

    def _check_rules(self) -> None:
        ids = [rule.rule_id for rule in self.rules]
        if len(set(ids)) != len(ids):
            raise FaultProfileError("rule_id values must be unique")
        targets = [_target(rule) for rule in self.rules]
        if len(set(targets)) != len(targets):
            raise FaultProfileError("two rules target the same dataset fault or column")
        for rule in self.rules:
            if rule.fault == "late_arrival" and self.ingestion_column is None:
                raise FaultProfileError(f"rule {rule.rule_id}: late_arrival needs an "
                                        "ingestion_column")
            if rule.fault == "invalid_value" and self.constraint(rule.dataset, rule.column) is None:
                raise FaultProfileError(f"rule {rule.rule_id}: invalid_value needs a declared "
                                        "constraint on its column")

    def constraint(self, dataset: str, column: str | None) -> ColumnConstraint | None:
        return self.constraints.get(dataset, {}).get(column or "")

    def rules_for(self, dataset: str) -> tuple[FaultRule, ...]:
        return tuple(rule for rule in self.rules if rule.dataset == dataset)

    @property
    def profile_id(self) -> str:
        return deterministic_id("sose.fault_profile", self.name, self.revision)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(encode_row(self.to_dict()).encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        return {
            "profile": PROFILE, "profile_version": self.profile_version, "name": self.name,
            "revision": self.revision, "seed": self.seed,
            "ingestion_column": self.ingestion_column,
            "constraints": {dataset: {column: rule.to_dict() for column, rule in columns.items()}
                            for dataset, columns in self.constraints.items()},
            "rules": [rule.to_dict() for rule in self.rules],
        }

    def check(self, schema: DatasetSchema) -> None:
        """Refuse rules or constraints that do not fit ``schema``."""
        columns = schema.by_name()
        if self.ingestion_column in columns:
            raise FaultProfileError(f"{schema.name}: ingestion_column collides with a column")
        for name, constraint in self.constraints.get(schema.name, {}).items():
            if name not in columns or not constraint.fits(columns[name]):
                raise FaultProfileError(f"{schema.name}.{name}: constraint does not fit")
        for rule in self.rules_for(schema.name):
            if rule.fault in COLUMN_FAULTS:
                _check_column_rule(self, rule, columns)


def _target(rule: FaultRule) -> tuple[str, str]:
    if rule.fault in COLUMN_FAULTS:
        return rule.dataset, f"column:{rule.column}"
    return rule.dataset, rule.fault


def _check_column_rule(profile: FaultProfile, rule: FaultRule,
                       columns: Mapping[str, Column]) -> None:
    if rule.variant != "unexpected_column":
        _check_existing_column_rule(profile, rule, columns)
    elif rule.column in columns or rule.column == profile.ingestion_column:
        raise FaultProfileError(f"rule {rule.rule_id}: unexpected column already exists")


def _check_existing_column_rule(profile: FaultProfile, rule: FaultRule,
                                columns: Mapping[str, Column]) -> None:
    column = columns.get(rule.column or "")
    if column is None or column.role in {"identity", "operational"}:
        raise FaultProfileError(f"rule {rule.rule_id}: column must be a non-key column")
    if rule.fault == "missing_value" and column.nullable:
        raise FaultProfileError(f"rule {rule.rule_id}: a missing value needs a non-nullable "
                                "column")
    if rule.fault == "invalid_value" and not _violates(profile, rule, column):
        raise FaultProfileError(f"rule {rule.rule_id}: value must have the column type and "
                                "break its constraint")
    if rule.variant == "type_mismatch" and value_matches(column, rule.value):
        raise FaultProfileError(f"rule {rule.rule_id}: value must not match the column type")


def _violates(profile: FaultProfile, rule: FaultRule, column: Column) -> bool:
    constraint = profile.constraint(rule.dataset, rule.column)
    assert constraint is not None  # guaranteed by FaultProfile._check_rules
    return value_matches(column, rule.value) and not constraint.holds(rule.value)


def parse_profile(data: Mapping) -> FaultProfile:
    """Validate a fault-profile document and return its typed model."""
    if data.get("profile") != PROFILE:
        raise FaultProfileError(f"profile must be {PROFILE!r}")
    if set(data) != _PROFILE_KEYS:
        raise FaultProfileError(f"a profile has exactly the keys {sorted(_PROFILE_KEYS)}")
    try:
        constraints = {
            dataset: {column: ColumnConstraint.from_dict(rule) for column, rule in columns.items()}
            for dataset, columns in data["constraints"].items()
        }
        return FaultProfile(
            name=data["name"], revision=data["revision"], seed=data["seed"],
            rules=tuple(FaultRule.from_dict(rule) for rule in data["rules"]),
            ingestion_column=data["ingestion_column"], constraints=constraints,
            profile_version=data["profile_version"],
        )
    except (AttributeError, TypeError) as exc:
        raise FaultProfileError(f"malformed profile: {exc}") from exc
