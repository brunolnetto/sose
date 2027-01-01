from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.domain.registry import EntityType
from sose.export.attributes import AttributeColumn, check_attribute_columns, emitted_when_configured
from sose.persistence.base import Persistence

if TYPE_CHECKING:
    from sose.workload.support import WorkloadSupport


class DomainConfig(BaseModel):
    """Validated, serializable configuration owned by one domain."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    start_at: datetime
    tick_step: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    random_seed: int = 42


ConfigT = TypeVar("ConfigT", bound=DomainConfig)
SeedT = TypeVar("SeedT")


BuildRuntime = Callable[
    [Persistence, ConfigT, datetime, int, str],
    tuple[SimulationContext, Engine],
]
SeedDomain = Callable[[Persistence, ConfigT, str], SeedT]


@dataclass(frozen=True, slots=True)
class DomainDefinition(Generic[ConfigT, SeedT]):
    """High-level executable domain contract.

    Domain-specific meaning remains inside the domain. This descriptor only
    standardizes validated configuration, runtime construction, and seeding so
    jobs/CLI code do not need bespoke imports or keyword conventions.
    """

    name: str
    description: str
    config_model: type[ConfigT]
    build_runtime: Callable[
        [Persistence, ConfigT, datetime, int, str],
        tuple[SimulationContext, Engine],
    ]
    seed: Callable[[Persistence, ConfigT, str], SeedT]
    kind: Literal["domain", "canonical"] = "domain"
    process_version: int = 1
    # Side-effect-free executable chart registrations shared with build_runtime.
    # Unknown domains have no admissible chart metadata until explicitly bound.
    registered_entity_types: tuple[EntityType, ...] = ()
    reconcile_tick: Callable[
        [Persistence, Engine, object, ConfigT, SeedT],
        None,
    ] | None = None
    runtime_mutable_fields: frozenset[str] = frozenset(
        {"tick_step", "random_seed"}
    )
    # Opt-in to workload mode (ADR-0012, TRD-0007); None means unsupported.
    workload: WorkloadSupport | None = None
    # Optional export column types of entity attributes (#751, contract decision 6).
    # Export-only metadata: it never changes what the domain stores.
    export_attributes: tuple[AttributeColumn, ...] = ()
    # Optional (#1067): the ``(entity_type, name)`` of each ``when_observed`` column a run
    # of ``config`` turns on; the flag says whether the run is in workload mode, since
    # some features are read by workload mode only. Such a column is exported at every
    # cut of the run, all ``null`` before the feature writes it; a run without the
    # feature keeps its bytes.
    configured_columns: Callable[[ConfigT, bool], Iterable[tuple[str, str]]] | None = None

    def __post_init__(self) -> None:
        check_attribute_columns(self.export_attributes)
        if type(self.process_version) is not int or self.process_version < 1:
            raise ValueError("process_version must be a positive integer")
        if len({entry.name for entry in self.registered_entity_types}) != len(self.registered_entity_types):
            raise ValueError("duplicate declared runtime entity type")
        known = set(self.config_model.model_fields)
        unknown = set(self.runtime_mutable_fields) - known
        if unknown:
            raise ValueError(
                f"runtime mutable fields are not in {self.config_model.__name__}: "
                f"{sorted(unknown)}"
            )
        if "start_at" in self.runtime_mutable_fields:
            raise ValueError("start_at cannot be runtime mutable")

    def export_attributes_for(self, config: ConfigT, *, workload: bool = False) -> tuple[AttributeColumn, ...]:
        """The export columns of a run of ``config`` (in workload mode when ``workload``):
        ``export_attributes``, with the ``when_observed`` columns ``configured_columns``
        names emitted at every cut."""
        if self.configured_columns is None:
            return self.export_attributes
        return emitted_when_configured(self.export_attributes, self.configured_columns(config, workload))

    def default_config(self) -> ConfigT:
        return self.config_model()

    def parse_config(self, value: ConfigT | dict[str, object] | None = None) -> ConfigT:
        if value is None:
            return self.default_config()
        if isinstance(value, self.config_model):
            return value
        return self.config_model.model_validate(value)

    def changed_config_fields(
        self,
        before: ConfigT,
        after: ConfigT,
    ) -> frozenset[str]:
        return frozenset(
            name
            for name in self.config_model.model_fields
            if getattr(before, name) != getattr(after, name)
        )

    def validate_runtime_config_change(
        self,
        before: ConfigT,
        after: ConfigT,
    ) -> frozenset[str]:
        changed = self.changed_config_fields(before, after)
        blocked = changed - self.runtime_mutable_fields
        if blocked:
            raise ValueError(
                "configuration fields are bootstrap-only after initialization: "
                + ", ".join(sorted(blocked))
            )
        return changed

    def describe_config(self) -> dict[str, object]:
        """Return JSON-serializable parameter metadata for discovery/UIs."""

        # Discovery describes values that callers may submit back through
        # model_validate(), so use Pydantic's validation-side aliases for the
        # schema. Serialization aliases can intentionally differ.
        schema = self.config_model.model_json_schema(
            mode="validation",
            by_alias=True,
        )
        required = set(schema.get("required", ()))
        properties = schema.get("properties", {})

        # model_dump(by_alias=True) follows serialization aliases and therefore
        # cannot be joined directly to a validation-mode schema. Preserve field
        # order and pair each schema property with the field's Python attribute
        # value instead. Pydantic emits model properties in model-field order.
        instance = self.default_config()
        model_field_names = tuple(self.config_model.model_fields)
        property_names = tuple(properties)
        if len(model_field_names) != len(property_names):
            raise RuntimeError(
                "domain config discovery cannot align model fields with JSON schema"
            )
        field_defaults = instance.model_dump(mode="json")
        field_to_property = dict(
            zip(model_field_names, property_names, strict=True)
        )
        property_to_field = {
            property_name: field_name
            for field_name, property_name in field_to_property.items()
        }
        # A field may be omitted from the dump when unset (an opt-in block); its
        # default is then None.
        defaults = {
            property_name: field_defaults.get(field_name)
            for field_name, property_name in field_to_property.items()
        }

        parameters: list[dict[str, object]] = []
        for name, field_schema in properties.items():
            field_name = property_to_field[name]
            parameters.append(
                {
                    "name": name,
                    "field_name": field_name,
                    "required": name in required,
                    "default": defaults.get(name),
                    "mutability": (
                        "runtime"
                        if field_name in self.runtime_mutable_fields
                        else "bootstrap"
                    ),
                    "schema": field_schema,
                }
            )

        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "config_model": self.config_model.__name__,
            "defaults": defaults,
            "parameters": parameters,
            "$defs": schema.get("$defs", {}),
            "workload": None if self.workload is None else self.workload.describe(),
        }


class DomainCatalog:
    def __init__(self) -> None:
        self._definitions: dict[str, DomainDefinition] = {}

    def register(self, definition: DomainDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"domain already registered: {definition.name}")
        self._definitions[definition.name] = definition

    def get(self, name: str) -> DomainDefinition:
        try:
            return self._definitions[name]
        except KeyError as exc:
            raise KeyError(f"unknown domain: {name}") from exc

    def names(self, *, kind: Literal["domain", "canonical"] | None = None) -> tuple[str, ...]:
        return tuple(
            sorted(
                name
                for name, definition in self._definitions.items()
                if kind is None or definition.kind == kind
            )
        )

    def definitions(
        self, *, kind: Literal["domain", "canonical"] | None = None
    ) -> tuple[DomainDefinition, ...]:
        return tuple(self._definitions[name] for name in self.names(kind=kind))
