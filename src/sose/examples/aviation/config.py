from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .simulation import ORIGIN


class AviationConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 713

    tail_number: str = "N-SOSE"
    leg1_number: str = "SOSE101"
    leg2_number: str = "SOSE102"
    flight_crew_capacity: int = Field(default=1, ge=1)
    inspection_team_capacity: int = Field(default=1, ge=1)
    maintenance_bay_capacity: int = Field(default=1, ge=1)
    maintenance_queue_capacity: int = Field(default=100, ge=1)
    part_lot_capacity: int = Field(default=100, ge=1)
    leg1_departure_delay: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    leg2_departure_delay: timedelta = Field(default=timedelta(hours=5), gt=timedelta(0))
    auto_land: bool = True
    inspection_fail: bool = False
    auto_seed_aog_part: bool = True

    # Opt-in (#1077): the MRO domain that maintains an aircraft grounded by a failed
    # inspection, instead of the in-house AOG work order. The failed inspection is
    # published as an ``mro.maintenance_requested`` v1 request and the aircraft stays
    # AOG until the provider's completion is consumed. Omitted when unset.
    maintenance_provider: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*$")

    @model_validator(mode="after")
    def _provider_needs_a_failure(self) -> "AviationConfig":
        if self.maintenance_provider is None:
            return self
        if not self.inspection_fail:
            raise ValueError("maintenance_provider needs inspection_fail: without a failed inspection "
                             "no maintenance is requested")
        if not self.auto_seed_aog_part:
            raise ValueError("maintenance_provider ignores auto_seed_aog_part: the provider maintains the "
                             "aircraft, not the in-house work order")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_provider(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.maintenance_provider is None:
            data.pop("maintenance_provider", None)
        return data
