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
  arrives, after the hand-over. Until then the freight is unknown;
- ``route_exceptions`` (opt-in, #1058): the chance that a held-up leg records an
  ``exception`` reading, and the reasons one is drawn from. Omitted from the
  serialized intake when unset, so intakes without it keep their bytes;
- ``route_exceptions.spread`` (opt-in, #1059): the chance that such a problem
  reaches another shipment that shares its hub or its carrier at that instant,
  and how soon after it (``within``). Omitted when unset;
- ``recording_lag`` (opt-in, #1060): the chance that a reading reaches the job
  late, and the range of that lag after its ``observed_at``. Omitted when unset.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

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


DEFAULT_EXCEPTION_REASONS = ("weather", "vehicle_breakdown", "sorting_backlog", "address_issue")


class ExceptionSpread(BaseModel):
    """A problem that reaches another shipment at the same hub or with the same carrier (#1059)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    probability: float = Field(default=0.25, gt=0, le=1, allow_inf_nan=False)
    within: timedelta = Field(default=timedelta(hours=2), ge=timedelta(seconds=1))


class RouteExceptions(BaseModel):
    """Problems on the way (#1058): a held-up leg records why, and the shipment goes on."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    probability: float = Field(default=1.0, gt=0, le=1, allow_inf_nan=False)
    reasons: tuple[Label, ...] = Field(default=DEFAULT_EXCEPTION_REASONS, min_length=1)
    spread: ExceptionSpread | None = None

    @model_validator(mode="after")
    def _unique(self) -> RouteExceptions:
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError("route_exceptions.reasons must be unique")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_spread(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.spread is None:
            data.pop("spread", None)
        return data


def _range(low: timedelta, high: timedelta, name: str) -> None:
    if low > high:
        raise ValueError(f"{name}_min must not exceed {name}_max")


class RecordingLag(BaseModel):
    """A reading that reaches the job some time after it was observed (#1060)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    probability: float = Field(default=0.2, gt=0, le=1, allow_inf_nan=False)
    lag_min: timedelta = Field(default=timedelta(minutes=30), ge=timedelta(seconds=1))
    lag_max: timedelta = Field(default=timedelta(hours=6), ge=timedelta(seconds=1))

    @model_validator(mode="after")
    def _ordered(self) -> RecordingLag:
        if self.lag_min > self.lag_max:
            raise ValueError("recording_lag.lag_min must not exceed recording_lag.lag_max")
        return self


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
    route_exceptions: RouteExceptions | None = None
    recording_lag: RecordingLag | None = None

    @model_validator(mode="after")
    def _consistent(self) -> FulfillmentIntake:
        for name in ("pickup_delay", "leg_time", "delay", "freight_delay"):
            _range(getattr(self, f"{name}_min"), getattr(self, f"{name}_max"), name)
        keys = [carrier.key for carrier in self.carriers]
        if len(set(keys)) != len(keys):
            raise ValueError("carrier keys must be unique")
        if len(set(self.hubs)) != len(self.hubs):
            raise ValueError("hubs must be unique")
        if self.route_exceptions is not None and self.delay_probability == 0:
            raise ValueError("route_exceptions requires delay_probability > 0: an exception is "
                             "recorded only on a held-up leg")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_options(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in ("route_exceptions", "recording_lag"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data
