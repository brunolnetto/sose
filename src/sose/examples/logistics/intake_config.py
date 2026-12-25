"""Opt-in population mode of Logistics: deliveries of the fulfillment shipments (#1026).

Every number here is an assumed model parameter (EvidenceClass ``assumed``):

- ``carriers``: the carriers a shipment can be handed to, each with a selection
  ``weight``, the ``promised_transit`` it promises from the hand-over, and its
  freight tariff in integer minor units of ``currency``: ``freight_base_minor``
  per shipment plus ``freight_per_unit_minor`` per unit;
- ``hubs``: the hubs a delivery can pass through, one drawn per delivery;
- ``pickup_delay_min``/``pickup_delay_max``: from the hand-over to the pickup;
- ``leg_time_min``/``leg_time_max``: each later leg of the route (pickup to
  hub, hub arrival to departure, hub to last mile, last mile to delivery);
- ``delay_probability``: the chance that one leg is held up, by an extra delay
  in ``[delay_min, delay_max]``;
- ``carrier_change_probability``: the chance that another carrier takes the
  last mile at the hub;
- ``freight_delay_min``/``freight_delay_max``: when the carrier's freight bill
  arrives, after the hand-over. Until then the freight is unknown.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

_KEY = r"^[a-z][a-z0-9_-]*$"
Label = Annotated[str, Field(pattern=_KEY, max_length=64)]


class CarrierSpec(BaseModel):
    """One carrier: its share of the shipments, its promise and its tariff."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=_KEY, max_length=64)
    weight: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    promised_transit: timedelta = Field(gt=timedelta(0))
    freight_base_minor: int = Field(ge=0)
    freight_per_unit_minor: int = Field(default=0, ge=0)


DEFAULT_CARRIERS = (
    CarrierSpec(key="swift", weight=2.0, promised_transit=timedelta(days=2),
                freight_base_minor=1500, freight_per_unit_minor=200),
    CarrierSpec(key="economy", weight=1.0, promised_transit=timedelta(days=4),
                freight_base_minor=900, freight_per_unit_minor=100),
)


def _range(low: timedelta, high: timedelta, name: str) -> None:
    if low > high:
        raise ValueError(f"{name}_min must not exceed {name}_max")


class FulfillmentIntake(BaseModel):
    """Deliver the shipments Warehouse Fulfillment hands over, instead of one reference shipment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    carriers: tuple[CarrierSpec, ...] = Field(default=DEFAULT_CARRIERS, min_length=1)
    currency: str = Field(default="BRL", pattern=r"^[A-Z]{3}$")
    hubs: tuple[Label, ...] = Field(default=("hub-central",), min_length=1)
    pickup_delay_min: timedelta = Field(default=timedelta(hours=1), ge=timedelta(seconds=1))
    pickup_delay_max: timedelta = Field(default=timedelta(hours=6), ge=timedelta(seconds=1))
    leg_time_min: timedelta = Field(default=timedelta(hours=4), ge=timedelta(seconds=1))
    leg_time_max: timedelta = Field(default=timedelta(hours=18), ge=timedelta(seconds=1))
    delay_probability: float = Field(default=0.15, ge=0, le=1, allow_inf_nan=False)
    delay_min: timedelta = Field(default=timedelta(hours=6), ge=timedelta(seconds=1))
    delay_max: timedelta = Field(default=timedelta(hours=48), ge=timedelta(seconds=1))
    carrier_change_probability: float = Field(default=0.1, ge=0, le=1, allow_inf_nan=False)
    freight_delay_min: timedelta = Field(default=timedelta(days=1), ge=timedelta(0))
    freight_delay_max: timedelta = Field(default=timedelta(days=10), ge=timedelta(0))

    @model_validator(mode="after")
    def _consistent(self) -> FulfillmentIntake:
        for name in ("pickup_delay", "leg_time", "delay", "freight_delay"):
            _range(getattr(self, f"{name}_min"), getattr(self, f"{name}_max"), name)
        keys = [carrier.key for carrier in self.carriers]
        if len(set(keys)) != len(keys):
            raise ValueError("carrier keys must be unique")
        if len(set(self.hubs)) != len(self.hubs):
            raise ValueError("hubs must be unique")
        return self
