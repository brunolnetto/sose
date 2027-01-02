from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .maintenance_intake import MaintenanceIntake
from .simulation import ORIGIN, PART_CAPACITY

# The canonical reference work order's fields, which the maintenance intake does not read.
_REFERENCE_ONLY = {"quantity": 1.0, "technician_capacity": 1, "maintenance_bay_capacity": 1,
                   "spare_part_store_capacity": 10, "release_delay": timedelta(hours=1),
                   "auto_seed_spare_parts": True}


class MROConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 42

    quantity: float = Field(default=1.0, gt=0, le=PART_CAPACITY)
    technician_capacity: int = Field(default=1, ge=1)
    maintenance_bay_capacity: int = Field(default=1, ge=1)
    spare_part_store_capacity: int = Field(default=10, ge=1)
    release_delay: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    auto_seed_spare_parts: bool = True

    # Opt-in (#1077): open a work order for each ``mro.maintenance_requested`` v1
    # request of these asset owners, instead of the canonical reference work order.
    # Omitted from the serialized configuration when unset.
    maintenance_intake: MaintenanceIntake | None = None

    @model_validator(mode="after")
    def _intake_reads_its_own_fields(self) -> MROConfig:
        if self.maintenance_intake is None:
            return self
        for name, default in _REFERENCE_ONLY.items():
            if getattr(self, name) != default:
                raise ValueError(f"maintenance_intake ignores {name}: it replaces the reference work order")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.maintenance_intake is None:
            data.pop("maintenance_intake", None)
        return data
