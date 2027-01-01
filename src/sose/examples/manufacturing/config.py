from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .simulation import ORIGIN


class ManufacturingConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 84
    quantity: float = Field(default=10.0, gt=0)
    auto_seed_material: bool = True
    quality_outcome: Literal["pass", "hold"] = "pass"

    # Opt-in (#1077): the P2P domain that buys the raw material a waiting order
    # requests; its receipts release the order and its declines cancel it. Needs
    # ``auto_seed_material`` false. Omitted from the serialized configuration when unset.
    purchasing: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*$")

    @model_validator(mode="after")
    def _purchasing_buys_the_material(self) -> "ManufacturingConfig":
        if self.purchasing is not None and self.auto_seed_material:
            raise ValueError("purchasing needs auto_seed_material false: a plant that stocks its own raw "
                             "material never waits for a purchase")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_purchasing(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.purchasing is None:
            data.pop("purchasing", None)
        return data
