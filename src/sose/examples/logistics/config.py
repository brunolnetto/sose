from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .intake_config import FulfillmentIntake
from .simulation import ORIGIN


class LogisticsConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 126

    service_level: str = "standard"
    route: str = "origin-a:destination-b"
    resource_capacity: int = Field(default=1, ge=1)
    hub_queue_capacity: int = Field(default=10, ge=1)
    pickup_delay: timedelta = Field(
        default=timedelta(hours=1),
        gt=timedelta(0),
    )
    auto_progress_shipment: bool = True

    # Opt-in (#1026): deliver the shipments Warehouse Fulfillment hands over by
    # boundary message. Omitted from the serialized configuration when unset, so
    # canonical configurations are unchanged.
    fulfillment_intake: FulfillmentIntake | None = None

    @model_validator(mode="after")
    def _intake_progresses(self) -> "LogisticsConfig":
        if self.fulfillment_intake is not None and not self.auto_progress_shipment:
            raise ValueError("fulfillment_intake requires auto_progress_shipment=true: a paused "
                             "job would receive no shipment")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.fulfillment_intake is None:
            data.pop("fulfillment_intake", None)
        return data
