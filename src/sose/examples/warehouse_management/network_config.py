"""Opt-in warehouse network of Warehouse Management (#1027).

Every number here is an assumed model parameter (EvidenceClass ``assumed``):

- ``warehouses``: the network, each with a name, an ISO 3166-1 alpha-2 country
  and an optional substitute warehouse that serves what it cannot pick;
- ``routes``: directed legs between two warehouses, with a duration in hours.
  Cycles are allowed, and so is a warehouse without legs;
- ``stock``: one stock position per warehouse and SKU, with its opening on-hand
  units and a reorder-point policy (``reorder_point``, ``reorder_quantity``). A
  position is replenished by its supplier (``replenish_from`` unset) after a lead
  time drawn in ``[supplier_lead_time_min, supplier_lead_time_max]``, or by a
  transfer from another warehouse along the leg between them;
- ``adjustment_probability``: the chance that the daily cycle count of a
  position finds a difference; the difference is drawn in
  ``[-adjustment_max_units, adjustment_max_units]`` without 0, and never takes
  the position below zero;
- ``purchasing`` (opt-in, #1028): the job id of the Procure-to-Pay job, configured
  with a supplier population, that buys every supplier replenishment. The network
  hands its reorders to that job by boundary message and books the receipts (or
  cancels the declined orders) it reports, instead of drawing a supplier lead time.
  That job must be initialized first, and a contract must cover every SKU a supplier
  replenishes (``network_purchases.check_purchasing``). Unset, the network draws its
  own lead time, and the field is omitted from the serialized configuration;
- ``count_calendars`` (opt-in, #1062): when each warehouse is counted, as
  ``CountCalendar`` entries (a warehouse, an interval ``every_days`` and the
  ``first_day`` of its counts, in days after the run's start date). A warehouse
  without an entry is counted every day. Set, every count of a position is a
  ``warehouse_stock_count`` record, with or without a difference, and a count's
  adjustment names it as its cause. Unset, the count runs daily, records nothing
  but its differences, and the field is omitted from the serialized configuration.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

NAME = r"^[a-z][a-z0-9_-]*$"
SKU = r"^[a-z][a-z0-9_]*$"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NetworkWarehouse(_Frozen):
    name: str = Field(pattern=NAME, max_length=64)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    substitute: str | None = Field(default=None, pattern=NAME, max_length=64)


class NetworkRoute(_Frozen):
    origin: str = Field(pattern=NAME, max_length=64)
    destination: str = Field(pattern=NAME, max_length=64)
    hours: float = Field(gt=0, allow_inf_nan=False)


class NetworkStock(_Frozen):
    warehouse: str = Field(pattern=NAME, max_length=64)
    sku: str = Field(pattern=SKU, max_length=64)
    opening: int = Field(ge=0)
    reorder_point: int = Field(ge=0)
    reorder_quantity: int = Field(gt=0)
    replenish_from: str | None = Field(default=None, pattern=NAME, max_length=64)


class CountCalendar(_Frozen):
    """The cycle counts of one warehouse: on day ``first_day`` of the run, then every ``every_days`` days.

    Day ``n`` is the midnight, in ``start_at``'s offset, ``n`` days after the run's start date; the
    first count of a run is on day 1.
    """

    warehouse: str = Field(pattern=NAME, max_length=64)
    every_days: int = Field(ge=1)
    first_day: int = Field(default=1, ge=1)

    def counts_on(self, day: int) -> bool:
        return day >= self.first_day and (day - self.first_day) % self.every_days == 0


DEFAULT_WAREHOUSES = (
    NetworkWarehouse(name="dc-north", country="BR", substitute="dc-south"),
    NetworkWarehouse(name="dc-south", country="BR", substitute="dc-north"),
    NetworkWarehouse(name="dc-west", country="CL"),
)
DEFAULT_ROUTES = (
    NetworkRoute(origin="dc-north", destination="dc-south", hours=20.0),
    NetworkRoute(origin="dc-south", destination="dc-north", hours=20.0),
)
# The storefront's default SKUs: dc-north is the supplied hub, dc-south is replenished
# from it, and dc-west, with no leg, by its own supplier.
DEFAULT_STOCK = tuple(
    line
    for sku in ("tee", "mug", "hoodie", "poster")
    for line in (
        NetworkStock(warehouse="dc-north", sku=sku, opening=40, reorder_point=15, reorder_quantity=40),
        NetworkStock(warehouse="dc-south", sku=sku, opening=20, reorder_point=8, reorder_quantity=15,
                     replenish_from="dc-north"),
        NetworkStock(warehouse="dc-west", sku=sku, opening=20, reorder_point=8, reorder_quantity=20),
    )
)


class WarehouseNetwork(_Frozen):
    """A network of warehouses, the legs between them and their stock by SKU."""

    warehouses: tuple[NetworkWarehouse, ...] = DEFAULT_WAREHOUSES
    routes: tuple[NetworkRoute, ...] = DEFAULT_ROUTES
    stock: tuple[NetworkStock, ...] = DEFAULT_STOCK
    supplier_lead_time_min: timedelta = Field(default=timedelta(hours=24), gt=timedelta(0))
    supplier_lead_time_max: timedelta = Field(default=timedelta(hours=72), gt=timedelta(0))
    adjustment_probability: float = Field(default=0.05, ge=0, le=1, allow_inf_nan=False)
    adjustment_max_units: int = Field(default=2, ge=1)
    purchasing: str | None = Field(default=None, min_length=1, max_length=128)
    count_calendars: tuple[CountCalendar, ...] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> WarehouseNetwork:
        names = _check_warehouses(self.warehouses)
        legs = _check_routes(self.routes, names)
        _check_stock(self.stock, names, legs)
        if self.count_calendars is not None:
            _check_calendars(self.count_calendars, {line.warehouse for line in self.stock})
        if self.supplier_lead_time_min > self.supplier_lead_time_max:
            raise ValueError("supplier_lead_time_min must not exceed supplier_lead_time_max")
        if self.purchasing is not None:
            for name in ("supplier_lead_time_min", "supplier_lead_time_max"):
                if getattr(self, name) != type(self).model_fields[name].default:
                    raise ValueError(f"purchasing={self.purchasing!r} ignores {name}: the purchase order's "
                                     "supplier contract sets the lead time")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_opt_ins(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in ("purchasing", "count_calendars"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data

    def counts_on(self, warehouse: str, day: int) -> bool:
        """Whether the positions of ``warehouse`` are counted on day ``day`` of the run."""
        calendar = next((c for c in self.count_calendars or () if c.warehouse == warehouse), None)
        return calendar is None or calendar.counts_on(day)

    def route(self, origin: str, destination: str) -> NetworkRoute:
        return next(r for r in self.routes if (r.origin, r.destination) == (origin, destination))


def _check_warehouses(warehouses: tuple[NetworkWarehouse, ...]) -> set[str]:
    names = [warehouse.name for warehouse in warehouses]
    if not names or len(set(names)) != len(names):
        raise ValueError("warehouses must be a non-empty set of unique names")
    for index, warehouse in enumerate(warehouses):
        if warehouse.substitute is not None and (
                warehouse.substitute == warehouse.name or warehouse.substitute not in names):
            raise ValueError(f"warehouses[{index}].substitute must name another warehouse of the network")
    return set(names)


def _check_routes(routes: tuple[NetworkRoute, ...], names: set[str]) -> set[tuple[str, str]]:
    legs = [(route.origin, route.destination) for route in routes]
    if len(set(legs)) != len(legs):
        raise ValueError("routes must not repeat a leg")
    for index, (origin, destination) in enumerate(legs):
        if origin == destination or not {origin, destination} <= names:
            raise ValueError(f"routes[{index}] must join two different warehouses of the network")
    return set(legs)


def _check_stock(stock: tuple[NetworkStock, ...], names: set[str], legs: set[tuple[str, str]]) -> None:
    positions = [(line.warehouse, line.sku) for line in stock]
    if not positions or len(set(positions)) != len(positions):
        raise ValueError("stock must be a non-empty set of unique (warehouse, sku) positions")
    for index, line in enumerate(stock):
        if line.warehouse not in names:
            raise ValueError(f"stock[{index}].warehouse is not a warehouse of the network")
        source = line.replenish_from
        if source is None:
            continue
        if (source, line.warehouse) not in legs:
            raise ValueError(f"stock[{index}].replenish_from needs a route {source} -> {line.warehouse}")
        if (source, line.sku) not in positions:
            raise ValueError(f"stock[{index}].replenish_from holds no {line.sku} position")


def _check_calendars(calendars: tuple[CountCalendar, ...], stocked: set[str]) -> None:
    if not calendars:
        raise ValueError("count_calendars must hold at least one calendar")
    names = [calendar.warehouse for calendar in calendars]
    for index, name in enumerate(names):
        if name in names[:index]:
            raise ValueError(f"count_calendars[{index}].warehouse repeats a warehouse already calendared")
        if name not in stocked:
            raise ValueError(f"count_calendars[{index}].warehouse holds no stock position of the network")
