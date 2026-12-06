"""Fleet dataset configuration contract v1 (#770).

``FleetDatasetConfig`` is the validated, versioned input of one synthetic Fleet
dataset: root seed, generator and schema versions, logical horizon, scale profile,
population and telemetry parameters, and enabled anomalies. It is not a
``WorkloadSpec`` and not a ``DomainConfig``: the generator (#772) maps ``seed`` and
``start_at`` onto the domain's ``random_seed`` and ``start_at``, and TRD-0007 then
resolves the workload seed from them. See ``docs/examples/fleet-management/dataset.md``.

A profile sets scale only (population, telemetry density, horizon length). The
models a profile may set have no field that changes process semantics.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

_STRICT = ConfigDict(extra="forbid", frozen=True)

CONFIG_VERSION = 1
GENERATOR_NAME = "sose.examples.fleet_management"
GENERATOR_VERSION = 1
SCHEMA_VERSION = "1.0"
DEFAULT_START_AT = datetime(2026, 1, 5, tzinfo=UTC)
MAX_VEHICLES = 1_000_000
MAX_DURATION = timedelta(days=366)
MAX_TENANT_SKEW = 4.0
# The declared anomaly kinds of #776 (``anomalies.md``), in the order they are applied
# to one record. ``anomalies`` maps a kind to its dataset-wide rate.
ANOMALY_KIND_ORDER: tuple[str, ...] = (
    "absence", "association_ambiguity", "resolution_inconsistency", "delay", "duplication",
    "revision",
)
ANOMALY_KINDS: frozenset[str] = frozenset(ANOMALY_KIND_ORDER)

AnomalyRate = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
ProfileName = Literal["test", "small", "reference_300"]
_SCALE_FIELDS = ("duration", "population", "telemetry")


class FleetConfigError(ValueError):
    """A Fleet dataset configuration is invalid. The message names every bad field."""


class PopulationParameters(BaseModel):
    """How many tenants, fleets, vehicles and drivers the dataset has.

    The ``*_per_*`` values are means. ``tenant_skew`` (#771) is the Zipf exponent of
    tenant size: ``0`` gives every tenant exactly the means, a larger value moves
    fleets, vehicles and drivers to the largest tenants and keeps every total. The
    canonical JSON omits it while it is ``0``, so it changes no existing hash.
    """

    model_config = _STRICT
    tenants: int = Field(ge=1, le=100_000)
    fleets_per_tenant: int = Field(ge=1, le=1_000)
    vehicles_per_fleet: int = Field(ge=1, le=100_000)
    drivers_per_fleet: int = Field(ge=1, le=100_000)
    tenant_skew: float = Field(default=0.0, ge=0, le=MAX_TENANT_SKEW, allow_inf_nan=False)

    @model_serializer(mode="wrap")
    def _omit_unset_skew(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.tenant_skew == 0:
            data.pop("tenant_skew", None)
        return data

    @property
    def vehicles(self) -> int:
        return self.tenants * self.fleets_per_tenant * self.vehicles_per_fleet

    @model_validator(mode="after")
    def _bounded(self) -> PopulationParameters:
        if self.vehicles > MAX_VEHICLES:
            raise ValueError(
                f"population has {self.vehicles} vehicles; the v1 contract allows at most "
                f"{MAX_VEHICLES}"
            )
        return self


class TelemetryParameters(BaseModel):
    """Telemetry density: one sample per vehicle and channel every ``sample_interval``."""

    model_config = _STRICT
    sample_interval: timedelta = Field(ge=timedelta(seconds=1))


class ScaleProfile(BaseModel):
    """The only values a profile may set. None of them changes process semantics."""

    model_config = _STRICT
    duration: timedelta
    population: PopulationParameters
    telemetry: TelemetryParameters


PROFILES: Mapping[str, ScaleProfile] = {
    "test": ScaleProfile(
        duration=timedelta(days=1),
        population=PopulationParameters(
            tenants=1, fleets_per_tenant=1, vehicles_per_fleet=2, drivers_per_fleet=2
        ),
        telemetry=TelemetryParameters(sample_interval=timedelta(minutes=15)),
    ),
    "small": ScaleProfile(
        duration=timedelta(days=7),
        population=PopulationParameters(
            tenants=5, fleets_per_tenant=2, vehicles_per_fleet=10, drivers_per_fleet=12
        ),
        telemetry=TelemetryParameters(sample_interval=timedelta(minutes=5)),
    ),
    "reference_300": ScaleProfile(
        duration=timedelta(days=1),
        population=PopulationParameters(
            tenants=300, fleets_per_tenant=2, vehicles_per_fleet=25, drivers_per_fleet=30
        ),
        telemetry=TelemetryParameters(sample_interval=timedelta(minutes=1)),
    ),
}


class FleetDatasetConfig(BaseModel):
    """The resolved configuration of one Fleet dataset.

    Scale fields left out are filled from ``profile`` before validation, so a
    validated config always holds explicit values and its hash never depends on
    the profile table of a later release.
    """

    model_config = _STRICT
    version: Literal[1] = CONFIG_VERSION
    generator_version: int = GENERATOR_VERSION
    schema_version: str = SCHEMA_VERSION
    seed: int = Field(ge=0, le=2**63 - 1)
    start_at: AwareDatetime = DEFAULT_START_AT
    profile: ProfileName = "test"
    duration: timedelta
    population: PopulationParameters
    telemetry: TelemetryParameters
    anomalies: dict[str, AnomalyRate] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _apply_profile(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        name = data.get("profile", "test")
        profile = PROFILES.get(name) if isinstance(name, str) else None
        if profile is None:
            raise ValueError(f"unknown profile {name!r}; known profiles: {', '.join(PROFILES)}")
        resolved = dict(data)
        for name in _SCALE_FIELDS:
            if resolved.get(name) is None:
                resolved[name] = getattr(profile, name)
        return resolved

    @field_validator("start_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _consistent(self) -> FleetDatasetConfig:
        if self.generator_version != GENERATOR_VERSION:
            raise ValueError(
                f"generator_version {self.generator_version} is not supported; this release "
                f"generates version {GENERATOR_VERSION}"
            )
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"schema_version {self.schema_version!r} is not supported; this release "
                f"writes {SCHEMA_VERSION!r}"
            )
        if not timedelta(0) < self.duration <= MAX_DURATION:
            raise ValueError(f"duration must be > 0 and at most {MAX_DURATION.days} days")
        if self.telemetry.sample_interval >= self.duration:
            raise ValueError("telemetry.sample_interval must be shorter than duration")
        _check_anomalies(self.anomalies)
        return self

    @property
    def end_at(self) -> datetime:
        """Exclusive end of the logical horizon ``[start_at, end_at)``."""
        return self.start_at + self.duration

    def scale(self) -> ScaleProfile:
        return ScaleProfile(duration=self.duration, population=self.population,
                            telemetry=self.telemetry)

    def process_parameters(self) -> dict[str, object]:
        """Everything except scale: the values a profile can never change."""
        return self.model_dump(mode="json", exclude={"profile", *_SCALE_FIELDS})


def _check_anomalies(anomalies: Mapping[str, float]) -> None:
    unknown = sorted(set(anomalies) - ANOMALY_KINDS)
    if unknown:
        known = ", ".join(sorted(ANOMALY_KINDS))
        raise ValueError(f"unknown anomalies {unknown}; known anomalies: {known}")


def load_fleet_config(data: Mapping[str, object]) -> FleetDatasetConfig:
    """Validate a configuration mapping; raise ``FleetConfigError`` naming each bad field."""
    try:
        return FleetDatasetConfig.model_validate(dict(data))
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'config'}: {error['msg']}"
            for error in exc.errors()
        )
        raise FleetConfigError(f"invalid Fleet dataset configuration: {problems}") from exc
