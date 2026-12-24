from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .intake_config import StorefrontIntake
from .simulation import ORIGIN


class WarehouseFulfillmentConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 1429

    requested_quantity: float = Field(default=10.0, gt=0)
    primary_on_hand: float = Field(default=6.0, ge=0)
    substitute_on_hand: float = Field(default=5.0, ge=0)
    allow_substitute: bool = True

    picker_capacity: int = Field(default=1, ge=1)
    packing_station_capacity: int = Field(default=1, ge=1)
    shipping_dock_capacity: int = Field(default=1, ge=1)
    pick_duration: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    pack_duration: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    ship_duration: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))

    auto_progress_fulfillment: bool = True

    # Opt-in (#1025): fulfil the orders the storefront releases, received by
    # boundary message. Omitted from the serialized configuration when unset, so
    # canonical configurations are unchanged.
    storefront_intake: StorefrontIntake | None = None

    @model_validator(mode="after")
    def _intake_progresses(self) -> "WarehouseFulfillmentConfig":
        if self.storefront_intake is not None and not self.auto_progress_fulfillment:
            raise ValueError("storefront_intake requires auto_progress_fulfillment=true: a paused "
                             "job would receive no storefront order")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.storefront_intake is None:
            data.pop("storefront_intake", None)
        return data
