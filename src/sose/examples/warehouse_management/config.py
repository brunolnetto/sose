from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .network_config import WarehouseNetwork
from .simulation import ORIGIN


class WarehouseManagementConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 5505

    origin_on_hand: float = Field(default=20.0, ge=0.0)
    transfer_quantity: float = Field(default=8.0, gt=0.0)
    dock_count: int = Field(default=2, ge=1)
    forklift_count: int = Field(default=2, ge=1)
    planned_completion_hours: float = Field(default=4.0, gt=0.0)
    auto_progress_transfer: bool = True

    # Opt-in (#1027): a network of warehouses with daily stock by SKU, instead of
    # the configured transfer. Omitted from the serialized configuration when
    # unset, so canonical configurations are unchanged.
    network: WarehouseNetwork | None = None

    @model_validator(mode="after")
    def _network_progresses(self) -> "WarehouseManagementConfig":
        if self.network is not None and not self.auto_progress_transfer:
            raise ValueError("network requires auto_progress_transfer=true: a paused job would book "
                             "no stock movement")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_network(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.network is None:
            data.pop("network", None)
        return data
