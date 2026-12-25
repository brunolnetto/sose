"""Opt-in Storefront order intake of Warehouse Fulfillment (#1025).

Every number here is an assumed model parameter (EvidenceClass ``assumed``):

- ``origin_warehouse`` is the warehouse every shipment leaves from, unless
  ``origin_warehouses`` is set (#1027): then each order's shipments leave from
  one of those warehouses, drawn per order with equal weights;
- ``handling_time`` is how long after the order is received its first shipment
  leaves;
- ``split_probability`` is the chance that a line of two or more units is split
  (part of it is back-ordered), drawn per line;
- the back-ordered parts of an order leave together in a second shipment, a
  delay drawn per order in ``[backorder_delay_min, backorder_delay_max]`` after
  the order is received.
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

WAREHOUSE = r"^[a-z][a-z0-9_-]*$"


class StorefrontIntake(BaseModel):
    """Fulfil the orders the storefront releases, instead of an own arrival process."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    origin_warehouse: str = Field(default="dc-main", pattern=WAREHOUSE, max_length=64)
    # Opt-in (#1027): the warehouses of the network. Omitted when unset.
    origin_warehouses: tuple[Annotated[str, Field(pattern=WAREHOUSE, max_length=64)], ...] | None = None
    handling_time: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))
    split_probability: float = Field(default=0.3, ge=0, le=1, allow_inf_nan=False)
    backorder_delay_min: timedelta = Field(default=timedelta(hours=12), gt=timedelta(0))
    backorder_delay_max: timedelta = Field(default=timedelta(hours=36), gt=timedelta(0))

    @model_validator(mode="after")
    def _ordered(self) -> StorefrontIntake:
        if self.backorder_delay_min > self.backorder_delay_max:
            raise ValueError("backorder_delay_min must not exceed backorder_delay_max")
        if self.backorder_delay_min <= self.handling_time:
            raise ValueError("a back-ordered part leaves after the first shipment: "
                             "backorder_delay_min must exceed handling_time")
        origins = self.origin_warehouses
        if origins is not None and (not origins or len(set(origins)) != len(origins)):
            raise ValueError("origin_warehouses must be a non-empty set of unique names")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_origins(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.origin_warehouses is None:
            data.pop("origin_warehouses", None)
        return data
