"""The referential check of an integrated commerce export, over the exported files alone (#1029).

It reads the ``entity.<type>`` datasets of every partition of the export and
checks four kinds of rule:

- **references**: each id column names a row of its target dataset in the same
  export (storefront order -> fulfillment -> logistics shipment -> WMS pick and
  movement -> P2P purchase order, campaign contacts -> orders, returns -> items,
  a route reading -> its cause, which is an earlier reading or the hand-over;
  and, for the producer-independent contracts of #1077, a P2P requisition ->
  the requester's demand and an MRO work order -> the owner's request and asset,
  whose target type is a column of the row, and a production order -> the
  requisition whose receipt or decline it consumed);
- **items**: an order item a shipment, a delivery, a pick or a return line
  names is an item (``line`` and SKU) of its storefront order;
- **agreement**: two paths to the same storefront order, or the same reorder,
  agree;
- **reach at the cut**: a producer and its consumer run in the same trigger, so
  a shipped shipment has reached the carrier and the network, a received
  purchase order has been booked, a released order has reached fulfillment and
  a reorder has been bought (and, within Logistics, a delivered delivery has its
  delivery reading). The consumer's first transition runs at the next tick, so a release or a reorder of the cut's last tick (:class:`LastTick`) may
  wait: it is counted with that window, never anywhere earlier.

Any failure is a dangling reference: :func:`check_references` reports it and
the export gets no commerce manifest. Two facts are kept on purpose and counted
by name, never failures: no fulfillment exception is fed back to the storefront
(#1054), so a short pick leaves the order as the storefront assumed it; and the
storefront does not consume the delivery notice, so its order can be delivered
before the carrier delivered every shipment.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sose.export import ExportContractError, parse_manifest
from sose.sinks.canonical_export.writer import MANIFEST

__all__ = ["REFERENCES", "TYPED_REFERENCES", "DanglingReferenceError", "LastTick", "Reference", "TypedReference",
           "check_references", "load_entities"]

Rows = Mapping[str, list[dict]]


class DanglingReferenceError(ExportContractError):
    """A cross-domain reference of the export does not resolve within it."""


@dataclass(frozen=True, slots=True)
class Reference:
    """``child.column`` names an ``entity_id`` of ``parent``; null only when ``nullable``.

    With ``many`` the column is a list, and each of its ids names a row of ``parent``.
    ``also`` lists ``(entity_type, column)`` pairs whose values the id may name instead.
    """

    child: str
    column: str
    parent: str
    nullable: bool = False
    many: bool = False
    also: tuple[tuple[str, str], ...] = ()

    @property
    def name(self) -> str:
        return f"{self.child}.{self.column}"


@dataclass(frozen=True, slots=True)
class TypedReference:
    """``child.column`` names an ``entity_id`` of the entity type in ``child.type_column`` (#1077).

    For a producer-independent contract, whose requester may be any domain.
    """

    child: str
    column: str
    type_column: str

    @property
    def name(self) -> str:
        return f"{self.child}.{self.column}"


@dataclass(frozen=True, slots=True)
class LastTick:
    """The cut's last tick, ``(start, cut]``: the only facts that may wait for the next tick."""

    start: datetime
    cut: datetime

    def holds(self, instant: str | None) -> bool:
        return instant is not None and self.start < datetime.fromisoformat(instant) <= self.cut


REFERENCES = (
    # Storefront: accounts, campaign contacts (#1024) and returns by item (#1023).
    Reference("storefront_order", "account_id", "storefront_account", nullable=True),
    Reference("storefront_session", "account_id", "storefront_account", nullable=True),
    Reference("storefront_session", "closed_account_id", "storefront_account", nullable=True),
    Reference("storefront_campaign_contact", "account_id", "storefront_account", nullable=True),
    Reference("storefront_account_revision", "account_id", "storefront_account"),
    Reference("storefront_order_contact", "order_id", "storefront_order"),
    Reference("storefront_order_contact", "contact_id", "storefront_campaign_contact"),
    Reference("storefront_return", "order_id", "storefront_order"),
    Reference("storefront_return_line", "return_id", "storefront_return"),
    Reference("storefront_return_line", "order_id", "storefront_order"),
    # Storefront -> Warehouse Fulfillment (#1025).
    Reference("warehouse_storefront_order", "storefront_order_id", "storefront_order"),
    Reference("warehouse_storefront_order", "shipment_ids", "warehouse_shipment", many=True),
    Reference("warehouse_shipment", "order_id", "warehouse_storefront_order"),
    Reference("warehouse_shipment", "storefront_order_id", "storefront_order"),
    # Warehouse Fulfillment -> Logistics (#1026).
    Reference("logistics_delivery", "warehouse_shipment_id", "warehouse_shipment"),
    Reference("logistics_delivery", "storefront_order_id", "storefront_order"),
    Reference("logistics_route_reading", "delivery_id", "logistics_delivery"),
    # A reading's cause: a reading, of its own delivery or, for a problem that spread,
    # of another one (#1059); the first reading's is the hand-over message.
    Reference("logistics_route_reading", "causation_id", "logistics_route_reading",
              also=(("logistics_delivery", "message_id"),)),
    Reference("logistics_freight_charge", "delivery_id", "logistics_delivery"),
    # Warehouse Fulfillment -> Warehouse Management (#1027).
    Reference("warehouse_stock_pick", "warehouse_shipment_id", "warehouse_shipment"),
    Reference("warehouse_stock_pick", "storefront_order_id", "storefront_order"),
    Reference("warehouse_stock_movement", "position_id", "warehouse_stock_position"),
    Reference("warehouse_replenishment", "position_id", "warehouse_stock_position"),
    Reference("warehouse_transfer", "position_id", "warehouse_stock_position"),
    Reference("warehouse_transfer", "source_position_id", "warehouse_stock_position"),
    # Recorded counts (#1062), with ``count_calendars``.
    Reference("warehouse_stock_count", "position_id", "warehouse_stock_position"),
    Reference("warehouse_stock_count", "adjustment_movement_id", "warehouse_stock_movement", nullable=True),
    # Warehouse Management -> P2P (#1028).
    Reference("p2p_purchase_order", "replenishment_id", "warehouse_replenishment"),
    Reference("p2p_purchase_order", "contract_id", "p2p_supply_contract", nullable=True),
    Reference("p2p_purchase_order", "supplier_id", "p2p_supplier", nullable=True),
    Reference("p2p_supply_contract", "supplier_id", "p2p_supplier"),
    # Any requester -> P2P material requisition (#1077).
    Reference("p2p_requisition", "contract_id", "p2p_supply_contract", nullable=True),
    Reference("p2p_requisition", "supplier_id", "p2p_supplier", nullable=True),
    # P2P -> Manufacturing: the requisition whose receipt or decline the order consumed (#1077).
    Reference("production_order", "material_requisition_id", "p2p_requisition", nullable=True),
)
# Order states a production order reaches before it requests material, or without it.
_BEFORE_MATERIAL = frozenset({"planned", "waiting_material", "cancelled"})
# A requisition's state for each outcome the production order consumed.
_SETTLED = {"received": "received", "declined": "unsourced"}
# References whose target type is a column of the row (#1077): the demand a
# requisition buys, and the request and asset an MRO work order answers.
TYPED_REFERENCES = (
    TypedReference("p2p_requisition", "demand_id", "demand_type"),
    TypedReference("mro_maintenance_order", "request_id", "request_type"),
    TypedReference("mro_maintenance_order", "asset_id", "asset_type"),
)
# Order states the storefront reaches only after the release.
_RELEASED = frozenset({"released", "delivered", "returning", "returned", "closed"})
_DELIVERED = _RELEASED - {"released"}


def load_entities(partitions: Iterable[Path | str]) -> dict[str, list[dict]]:
    """The rows of every ``entity.<type>`` dataset of the partitions, by entity type."""
    rows: dict[str, list[dict]] = {}
    for directory in map(Path, partitions):
        manifest = parse_manifest(json.loads((directory / MANIFEST).read_text(encoding="utf-8")))
        for entry in manifest.datasets:
            if entry.schema.kind == "entity":
                lines = (directory / entry.path).read_text(encoding="utf-8").splitlines()
                rows.setdefault(entry.schema.entity_type, []).extend(json.loads(line) for line in lines)
    return rows


def _settles(order: dict, requisition: dict) -> bool:
    """The order consumed its own requisition's outcome; a decline cancelled it."""
    outcome = order["material_outcome"]
    return (requisition["demand_id"] == order["entity_id"] and requisition["state"] == _SETTLED.get(outcome)
            and (outcome != "declined" or order["state"] == "cancelled"))


class _Check:
    """Collects the failures of each rule by name, and the counted facts."""

    def __init__(self, rows: Rows, last_tick: LastTick | None) -> None:
        self.rows, self.last_tick = rows, last_tick
        self.waiting: dict[str, list[str]] = defaultdict(list)
        self.checked: dict[str, int] = defaultdict(int)
        self.failures: dict[str, list[str]] = defaultdict(list)
        self._index: dict[str, dict[str, dict]] = {}

    def ids(self, entity_type: str) -> dict[str, dict]:
        """The rows of ``entity_type`` by ``entity_id``."""
        if entity_type not in self._index:
            self._index[entity_type] = {row["entity_id"]: row for row in self.rows.get(entity_type, ())}
        return self._index[entity_type]

    def expect(self, rule: str, subject: str, holds: bool) -> None:
        self.checked[rule] += 1
        if not holds:
            self.failures[rule].append(subject)

    def _targets(self, reference: Reference) -> set:
        targets = set(self.ids(reference.parent))
        for entity_type, column in reference.also:
            targets |= self._values(entity_type, column)
        return targets

    def references(self) -> None:
        for reference in REFERENCES:
            parents = self._targets(reference)
            for row in self.rows.get(reference.child, ()):
                value = row.get(reference.column)
                if value is None and reference.nullable:
                    continue
                for item in (value if reference.many else (value,)):
                    self.expect(reference.name, row["entity_id"], item in parents)
        for typed in TYPED_REFERENCES:
            for row in self.rows.get(typed.child, ()):
                self.expect(typed.name, row["entity_id"], row[typed.column] in self.ids(row[typed.type_column]))
        self._movement_causes()
        self._reading_causes()
        self._material_settlements()

    def _material_settlements(self) -> None:
        """A production order consumed the outcome of its own requisition, and left waiting only with a receipt (#1077)."""
        requisitions, orders = self.ids("p2p_requisition"), self.ids("production_order")
        for row in orders.values():
            requisition = requisitions.get(row.get("material_requisition_id"))
            if requisition is not None:
                self.expect("production_order material outcome is its requisition's", row["entity_id"],
                            _settles(row, requisition))
        for requisition in requisitions.values():
            order = orders.get(requisition["demand_id"]) if requisition["demand_type"] == "production_order" else None
            if order is not None and order["state"] not in _BEFORE_MATERIAL:
                self.expect("production_order left waiting with its receipt", order["entity_id"],
                            order.get("material_requisition_id") == requisition["entity_id"]
                            and order.get("material_outcome") == "received")

    def _reading_causes(self) -> None:
        """A reading's cause is an earlier reading, or the hand-over message of its own delivery."""
        readings, deliveries = self.ids("logistics_route_reading"), self.ids("logistics_delivery")
        for row in self.rows.get("logistics_route_reading", ()):
            cause = readings.get(row["causation_id"])
            if cause is None:
                message = deliveries.get(row["delivery_id"], {}).get("message_id")
                holds = row["sequence"] == 1 and row["causation_id"] == message
            else:
                holds = datetime.fromisoformat(cause["observed_at"]) < datetime.fromisoformat(row["observed_at"])
            self.expect("logistics_route_reading.causation_id earlier", row["entity_id"], holds)

    def _movement_causes(self) -> None:
        """A movement's ``cause_id`` names a row of its ``cause_type``; an adjustment has none, or its count (#1062)."""
        for row in self.rows.get("warehouse_stock_movement", ()):
            if row["cause_type"] is None:
                self.expect("warehouse_stock_movement.cause_id", row["entity_id"], row["cause_id"] is None)
                continue
            self.expect("warehouse_stock_movement.cause_id", row["entity_id"],
                        row["cause_id"] in self.ids(row["cause_type"]))

    def items(self) -> None:
        orders = self.ids("storefront_order")

        def is_item(order_id: str, line: int, sku: str) -> bool:
            lines = orders.get(order_id, {}).get("lines") or []
            return 0 <= line < len(lines) and lines[line][0] == sku

        for entity_type, field in (("warehouse_shipment", "items"), ("logistics_delivery", "items"),
                                   ("warehouse_stock_pick", "lines")):
            for row in self.rows.get(entity_type, ()):
                for item in row[field]:
                    self.expect(f"{entity_type}.{field}", row["entity_id"],
                                is_item(row["storefront_order_id"], item["line"], item["sku"]))
        for row in self.rows.get("storefront_return_line", ()):
            self.expect("storefront_return_line.line", row["entity_id"],
                        is_item(row["order_id"], row["line"], row["sku"]))

    def agreement(self) -> None:
        shipments = self.ids("warehouse_shipment")
        for entity_type in ("logistics_delivery", "warehouse_stock_pick"):
            for row in self.rows.get(entity_type, ()):
                shipment = shipments.get(row["warehouse_shipment_id"], {})
                self.expect(f"{entity_type}.storefront_order_id=shipment", row["entity_id"],
                            shipment.get("storefront_order_id") == row["storefront_order_id"])
        returns = self.ids("storefront_return")
        for row in self.rows.get("storefront_return_line", ()):
            self.expect("storefront_return_line.order_id=return", row["entity_id"],
                        returns.get(row["return_id"], {}).get("order_id") == row["order_id"])
        reorders = self.ids("warehouse_replenishment")
        for row in self.rows.get("p2p_purchase_order", ()):
            reorder = reorders.get(row["replenishment_id"], {})
            self.expect("p2p_purchase_order=replenishment", row["entity_id"],
                        (reorder.get("warehouse"), reorder.get("sku")) == (row["warehouse"], row["sku"]))

    def reach(self) -> None:
        delivered = {row["warehouse_shipment_id"] for row in self.rows.get("logistics_delivery", ())}
        picked = {row["warehouse_shipment_id"] for row in self.rows.get("warehouse_stock_pick", ())}
        for row in self.rows.get("warehouse_shipment", ()):
            if row["state"] == "shipped":
                self.expect("shipped warehouse_shipment reached logistics", row["entity_id"],
                            row["entity_id"] in delivered)
                self.expect("shipped warehouse_shipment reached the network", row["entity_id"],
                            row["entity_id"] in picked)
        self._reach_with_last_tick()
        self._delivered_readings()
        booked = {row["cause_id"] for row in self.rows.get("warehouse_stock_movement", ())
                  if row["kind"] == "receipt"}
        for row in self.rows.get("p2p_purchase_order", ()):
            if row["state"] == "received":
                self.expect("received p2p_purchase_order booked by the network", row["entity_id"],
                            row["replenishment_id"] in booked)

    def _delivered_readings(self) -> None:
        """A delivery is delivered only with its delivery reading in the export (#1060)."""
        read = {row["delivery_id"] for row in self.rows.get("logistics_route_reading", ()) if row["kind"] == "delivered"}
        for row in self.rows.get("logistics_delivery", ()):
            if row["state"] == "delivered":
                self.expect("delivered logistics_delivery has its delivered reading", row["entity_id"],
                            row["entity_id"] in read)

    def _expect_or_wait(self, rule: str, fact: str, row: dict, holds: bool, instant: str | None) -> None:
        """``rule`` holds for ``row``, or its fact happened in the last tick and waits for the next one."""
        if not holds and self.last_tick is not None and self.last_tick.holds(instant):
            self.waiting[fact].append(row["entity_id"])
            return
        self.expect(rule, row["entity_id"], holds)

    def _reach_with_last_tick(self) -> None:
        """A released order reached fulfillment, and a reorder was bought, unless placed in the last tick."""
        intake = self._values("warehouse_storefront_order", "storefront_order_id")
        for row in self.rows.get("storefront_order", ()):
            if row["state"] in _RELEASED:
                released_at = row["updated_at"] if row["state"] == "released" else None
                self._expect_or_wait("released storefront_order reached fulfillment", "released_in_the_last_tick",
                                     row, row["entity_id"] in intake, released_at)
        purchased = self._values("p2p_purchase_order", "replenishment_id")
        for row in self.rows.get("warehouse_replenishment", ()):
            self._expect_or_wait("warehouse_replenishment bought by p2p", "reordered_in_the_last_tick",
                                 row, row["entity_id"] in purchased, row["ordered_at"])

    def _ids_where(self, entity_type: str, holds) -> list[str]:
        return sorted(row["entity_id"] for row in self.rows.get(entity_type, ()) if holds(row))

    def _values(self, entity_type: str, column: str) -> set:
        return {row[column] for row in self.rows.get(entity_type, ())}

    def _ahead_of_carrier(self) -> list[str]:
        """Orders the storefront delivered with fewer units delivered by the carrier."""
        settled: dict[str, int] = defaultdict(int)
        for row in self.rows.get("logistics_delivery", ()):
            if row["state"] == "delivered":
                settled[row["storefront_order_id"]] += int(row["units"])
        return self._ids_where("storefront_order", lambda row: row["state"] in _DELIVERED
                               and settled[row["entity_id"]] < int(row["units"]))

    def known_limitations(self) -> dict[str, dict]:
        """Facts the run keeps on purpose, counted, never failures."""
        facts = {
            "short_pick_not_fed_back": self._ids_where("warehouse_stock_pick", lambda row: row["units_short"]),
            "storefront_delivered_before_carrier": self._ahead_of_carrier(),
        }
        report = {name: {"count": len(ids), "ids": ids} for name, ids in facts.items()}
        report["short_pick_not_fed_back"] = {"issue": 1054, **report["short_pick_not_fed_back"]}
        window = None if self.last_tick is None else [self.last_tick.start.isoformat(), self.last_tick.cut.isoformat()]
        for fact in ("released_in_the_last_tick", "reordered_in_the_last_tick"):
            ids = sorted(self.waiting.get(fact, ()))
            report[fact] = {"count": len(ids), "ids": ids, "window": window}
        return report


def check_references(rows: Rows, *, last_tick: LastTick | None = None, strict: bool = True) -> dict:
    """The report of every rule over ``rows`` (entity type -> exported rows).

    ``last_tick`` is the cut's last tick: a release or a reorder in it may not have
    reached its consumer yet; without it, none may. With ``strict``, raise
    :class:`DanglingReferenceError` when a rule fails.
    """
    check = _Check(rows, last_tick)
    check.references()
    check.items()
    check.agreement()
    check.reach()
    dangling = sum(len(ids) for ids in check.failures.values())
    report = {
        "rules": {rule: {"checked": count, "dangling": sorted(check.failures.get(rule, ()))}
                  for rule, count in sorted(check.checked.items())},
        "checked": sum(check.checked.values()), "dangling": dangling,
        "known_limitations": check.known_limitations(),
    }
    if strict and dangling:
        failed = sorted(rule for rule in check.failures)
        raise DanglingReferenceError(f"{dangling} cross-domain references do not resolve: {', '.join(failed)}")
    return report
