"""Stock ledger of the opt-in warehouse network (#1027).

Every change of a position's on-hand units is one ``warehouse_stock_movement``
with its own logical instant (``moved_at``), warehouse, SKU, signed integer
``quantity``, ``kind`` and cause, numbered by the job's ``sequence``:

- ``receipt``: units of a supplier replenishment, at its due time (with
  ``purchasing``, at the receipt time P2P reports, ``network_purchases``);
- ``transfer_out`` / ``transfer_in``: units leaving a warehouse along a leg, and
  arriving ``hours`` later at the other end;
- ``pick``: units of a fulfillment shipment, at its ship time (``network_intake``);
- ``adjustment``: the difference a daily cycle count finds, at 00:00 UTC.

The position's ``opening_on_hand`` plus the sum of its movements up to an
instant is its on-hand stock at that instant, so a daily snapshot is a sum of
exported rows. A movement and the position it changes commit in one transaction
and on-hand never goes below zero. ``moved_at`` never decreases along
``sequence``: a fact older than the last movement is booked at that movement's
instant.

Draws are counter draws from ``random_seed``, keyed by the stream
``warehouse_management/network``, the position and an ordinal (the day of the
count, the position's replenishment number); they never depend on the tick or
on how the run was restarted.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sose.core.durable import DurableScheduledItem
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity

from .network_chart import (
    BIRTH,
    LEDGER_TYPE,
    MOVEMENT_TYPE,
    PENDING,
    POSITION_TYPE,
    REPLENISHMENT_TYPE,
    ROUTE_TYPE,
    SITE_TYPE,
    TRANSFER_TYPE,
)

KEY_PREFIX = "warehouse-network"
STREAM = "warehouse_management/network"
LEDGER_KEY = ("ledger",)


def network_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, KEY_PREFIX, *key)


def position_id(warehouse: str, sku: str) -> str:
    return network_id(POSITION_TYPE, "position", warehouse, sku)


def ledger_id() -> str:
    return network_id(LEDGER_TYPE, *LEDGER_KEY)


def uniform(seed: int, entity_id: tuple[object, ...], mechanism: str) -> float:
    return CounterRandomSource(root_seed=seed).uniform(stream=STREAM, entity_id=entity_id, mechanism=mechanism)


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def seed_network(context, network, *, start_at: datetime) -> list[Entity]:
    """The network's sites, legs, opening positions and ledger."""
    create = context.entities.create
    sites = {w.name: create(Entity, key=(KEY_PREFIX, "site", w.name), entity_type=SITE_TYPE,
                            state=PENDING,
                            attributes={"name": w.name, "country": w.country, "substitute": w.substitute})
             for w in network.warehouses}
    routes = [create(Entity, key=(KEY_PREFIX, "route", r.origin, r.destination), entity_type=ROUTE_TYPE,
                     state=PENDING, attributes={"origin": r.origin, "destination": r.destination,
                                               "origin_site_id": sites[r.origin].id,
                                               "destination_site_id": sites[r.destination].id,
                                               "hours": float(r.hours)})
              for r in network.routes]
    positions = [create(Entity, key=(KEY_PREFIX, "position", s.warehouse, s.sku), entity_type=POSITION_TYPE,
                        state=PENDING, attributes={
                            "warehouse": s.warehouse, "sku": s.sku, "site_id": sites[s.warehouse].id,
                            "opening_on_hand": s.opening, "on_hand": s.opening, "on_order": 0, "in_transit": 0,
                            "reorder_point": s.reorder_point, "reorder_quantity": s.reorder_quantity,
                            "replenish_from": s.replenish_from, "replenishments": 0, "transfers": 0})
                 for s in network.stock]
    records = [*sites.values(), *routes, *positions]
    ledger = create(Entity, key=(KEY_PREFIX, *LEDGER_KEY), entity_type=LEDGER_TYPE, state="open", attributes={
        "next_sequence": 1, "last_moved_at": start_at.isoformat(), "counted_through": start_at.isoformat(),
        "open_orders": [], "unannounced": [[record.entity_type, record.id] for record in records]})
    return [*records, ledger]


class Book:
    """The movements of one transaction, with the ledger and the positions they change."""

    def __init__(self, engine, uow) -> None:
        self.engine, self.uow = engine, uow
        self.ledger = uow.get_entity(LEDGER_TYPE, ledger_id())
        self._entities: dict[str, Entity] = {self.ledger.id: self.ledger}

    def get(self, entity_type: str, entity_id: str) -> Entity | None:
        if entity_id not in self._entities:
            entity = self.uow.get_entity(entity_type, entity_id)
            if entity is None:
                return None
            self._entities[entity_id] = entity
        return self._entities[entity_id]

    def position(self, warehouse: str, sku: str) -> Entity | None:
        return self.get(POSITION_TYPE, position_id(warehouse, sku))

    def touch(self, *entities: Entity) -> None:
        for entity in entities:
            self._entities[entity.id] = entity

    def created(self, record: Entity) -> None:
        """A new record, announced once this transaction commits (``announce``)."""
        self.touch(record)
        attributes = self.ledger.attributes
        attributes["unannounced"] = [*attributes["unannounced"], [record.entity_type, record.id]]

    def move(self, position: Entity, quantity: int, *, kind: str, at: datetime,
             cause: Entity | None) -> datetime:
        """Book one signed movement of ``position``; return its instant."""
        balance = int(position.attributes["on_hand"]) + quantity
        if quantity == 0 or balance < 0:
            raise RuntimeError(f"movement of {quantity} would leave {position.id} at {balance}")
        attributes = self.ledger.attributes
        moved_at = max(at, _at(attributes["last_moved_at"]))
        sequence = int(attributes["next_sequence"])
        attributes.update(next_sequence=sequence + 1, last_moved_at=moved_at.isoformat())
        position.attributes["on_hand"] = balance
        movement = self.engine.context.entities.create(
            Entity, key=(KEY_PREFIX, "movement", sequence), entity_type=MOVEMENT_TYPE, state=PENDING,
            attributes={"sequence": sequence, "moved_at": moved_at.isoformat(), "kind": kind,
                        "position_id": position.id, "warehouse": position.attributes["warehouse"],
                        "sku": position.attributes["sku"], "quantity": quantity, "balance_after": balance,
                        "cause_type": None if cause is None else cause.entity_type,
                        "cause_id": None if cause is None else cause.id})
        self.touch(position)
        self.created(movement)
        return moved_at

    def save(self) -> None:
        for entity in self._entities.values():
            self.uow.save_entity(entity)


def _command(engine, target: Entity, event: str, due_at: datetime):
    return engine.context.commands.create(event, target=target, due_at=due_at, correlation_id=target.id,
                                          key=(KEY_PREFIX, target.id, event))


def apply_arrival(persistence, engine, entity_type: str, order_id: str) -> None:
    """Book the receipt of a received replenishment or an arrived transfer, once."""
    with persistence.transaction() as uow:
        book = Book(engine, uow)
        order = book.get(entity_type, order_id)
        if order.attributes["applied"]:
            return
        values = order.attributes
        warehouse = values["warehouse"]
        position = book.position(warehouse, values["sku"])
        quantity = int(values["quantity"])
        pending, kind, stamp = (("on_order", "receipt", "received_at") if entity_type == REPLENISHMENT_TYPE
                                else ("in_transit", "transfer_in", "arrived_at"))
        position.attributes[pending] = int(position.attributes[pending]) - quantity
        moved_at = book.move(position, quantity, kind=kind, at=_at(values["due_at"]), cause=order)
        values.update({"applied": True, stamp: moved_at.isoformat()})
        book.ledger.attributes["open_orders"] = [
            pair for pair in book.ledger.attributes["open_orders"] if pair[1] != order.id]
        book.save()


def arrived_orders(persistence) -> list[tuple[datetime, str, str]]:
    """Open replenishments and transfers whose arrival has fired: (due_at, type, id)."""
    with persistence.transaction() as uow:
        ledger = uow.get_entity(LEDGER_TYPE, ledger_id())
        due = []
        for entity_type, order_id in ledger.attributes["open_orders"]:
            order = uow.get_entity(entity_type, order_id)
            if order.state in {"received", "arrived"} and not order.attributes["applied"]:
                due.append((_at(order.attributes["due_at"]), entity_type, order_id))
    return due


def count_days(persistence, now: datetime) -> list[datetime]:
    """The 00:00 UTC instants after the last cycle count, up to ``now``."""
    with persistence.transaction() as uow:
        counted = _at(uow.get_entity(LEDGER_TYPE, ledger_id()).attributes["counted_through"])
    day = datetime.combine(counted.date(), datetime.min.time(), tzinfo=counted.tzinfo) + timedelta(days=1)
    days = []
    while day <= now:
        days.append(day)
        day += timedelta(days=1)
    return days


def _difference(network, seed: int, key: tuple[object, ...], on_hand: int) -> int:
    if uniform(seed, key, "adjustment") >= network.adjustment_probability:
        return 0
    span = network.adjustment_max_units
    drawn = min(int(uniform(seed, key, "adjustment_units") * 2 * span), 2 * span - 1) - span
    units = drawn if drawn < 0 else drawn + 1
    return max(units, -on_hand)


def cycle_count(persistence, engine, config, day: datetime) -> None:
    """Book the differences the cycle count of ``day`` finds, once."""
    network = config.network
    ordinal = (day.date() - config.start_at.date()).days
    with persistence.transaction() as uow:
        book = Book(engine, uow)
        if _at(book.ledger.attributes["counted_through"]) >= day:
            return
        for line in network.stock:
            position = book.position(line.warehouse, line.sku)
            key = (POSITION_TYPE, line.warehouse, line.sku, ordinal)
            difference = _difference(network, config.random_seed, key, int(position.attributes["on_hand"]))
            if difference:
                book.move(position, difference, kind="adjustment", at=day, cause=None)
        book.ledger.attributes["counted_through"] = day.isoformat()
        book.save()


def _supplier_due_at(config, key: tuple[object, ...], now: datetime) -> str | None:
    """The receipt instant of a supplier order; None while P2P has not received it (#1028)."""
    network = config.network
    if network.purchasing is not None:
        return None
    lead = network.supplier_lead_time_min + (
        network.supplier_lead_time_max - network.supplier_lead_time_min) * uniform(config.random_seed, key,
                                                                                    "lead_time")
    return (now + lead).isoformat()


def _order_supplier(engine, book: Book, config, position: Entity) -> tuple[Entity, str | None]:
    values = position.attributes
    number = int(values["replenishments"])
    key = (REPLENISHMENT_TYPE, values["warehouse"], values["sku"], number)
    now = engine.context.clock.now
    due_at = _supplier_due_at(config, key, now)
    quantity = int(values["reorder_quantity"])
    order = engine.context.entities.create(
        Entity, key=(KEY_PREFIX, "replenishment", values["warehouse"], values["sku"], number),
        entity_type=REPLENISHMENT_TYPE, state=PENDING, attributes={
            "position_id": position.id, "warehouse": values["warehouse"], "sku": values["sku"],
            "quantity": quantity, "ordered_at": now.isoformat(), "due_at": due_at,
            "received_at": None, "applied": False})
    values.update(on_order=int(values["on_order"]) + quantity, replenishments=number + 1)
    # A purchased order is received when P2P reports it (network_purchases), not on a schedule.
    return order, None if due_at is None else "receive"


def _order_transfer(engine, book: Book, config, position: Entity) -> tuple[Entity, str] | None:
    values = position.attributes
    source = book.position(values["replenish_from"], values["sku"])
    quantity = min(int(values["reorder_quantity"]), int(source.attributes["on_hand"]))
    if quantity <= 0:
        return None
    number = int(values["transfers"])
    route = config.network.route(values["replenish_from"], values["warehouse"])
    order = engine.context.entities.create(
        Entity, key=(KEY_PREFIX, "transfer", values["warehouse"], values["sku"], number),
        entity_type=TRANSFER_TYPE, state=PENDING, attributes={
            "position_id": position.id, "source_position_id": source.id,
            "route_id": network_id(ROUTE_TYPE, "route", route.origin, route.destination),
            "source_warehouse": route.origin, "warehouse": values["warehouse"], "sku": values["sku"],
            "quantity": quantity, "departed_at": None, "due_at": None, "arrived_at": None, "applied": False})
    departed = book.move(source, -quantity, kind="transfer_out", at=engine.context.clock.now, cause=order)
    order.attributes.update(departed_at=departed.isoformat(),
                            due_at=(departed + timedelta(hours=route.hours)).isoformat())
    values.update(in_transit=int(values["in_transit"]) + quantity, transfers=number + 1)
    return order, "arrive"


def _held(book: Book, position: Entity, now: datetime) -> bool:
    """Whether P2P declined the position's last purchase and no contract has started since (#1028).

    The ledger keeps the hold (``network_purchases``): the decline's ``retry_at``, or
    null when no contract for the SKU starts later, which holds the position for good.
    An expired hold is released by the order it lets through.
    """
    holds = book.ledger.attributes.get("held")
    if not holds or position.id not in holds:
        return False
    retry_at = holds[position.id]
    if retry_at is None or now < _at(retry_at):
        return True
    book.ledger.attributes["held"] = {key: value for key, value in holds.items() if key != position.id}
    return False


def _place(persistence, engine, config, line):
    """Place one order when the position needs it; return its scheduled announcement, if any."""
    with persistence.transaction() as uow:
        book = Book(engine, uow)
        position = book.position(line.warehouse, line.sku)
        values = position.attributes
        if int(values["on_hand"]) + int(values["on_order"]) + int(values["in_transit"]) > int(
                values["reorder_point"]):
            return None
        if line.replenish_from is None and _held(book, position, engine.context.clock.now):
            return None
        placed = (_order_supplier(engine, book, config, position) if line.replenish_from is None
                  else _order_transfer(engine, book, config, position))
        if placed is None:
            return None
        order, event = placed
        book.touch(position, order)
        book.ledger.attributes["open_orders"] = [*book.ledger.attributes["open_orders"],
                                                 [order.entity_type, order.id]]
        book.save()
        birth = _command(engine, order, BIRTH[order.entity_type], engine.context.clock.now)
        arrival = () if event is None else (_command(engine, order, event, _at(order.attributes["due_at"])),)
        works = engine.scheduler.schedule_in(uow, (birth, *arrival))
    return DurableScheduledItem(work=works[0], command=birth)


def reorder(persistence, engine, config, line) -> None:
    """Replenish one position whose stock, on order and in transit is at or below its reorder point.

    The order's announcement is durable work scheduled at the reorder instant in the
    order's own transaction, ahead of its arrival, and run at once after the commit.
    After a crash in between, the recovered tick runs it at the same instant, before
    anything else: the history is that of an uncrashed run.
    """
    announcement = _place(persistence, engine, config, line)
    if announcement is not None:
        engine.dispatch_scheduled(announcement)


def announce(persistence, engine) -> None:
    """Give every committed record not yet announced its first transition, once.

    Idempotent: a record already announced (a crash after its transition) is
    skipped, and the ledger forgets only what is announced.
    """
    with persistence.transaction() as uow:
        unannounced = [tuple(pair) for pair in uow.get_entity(LEDGER_TYPE, ledger_id()).attributes["unannounced"]]
    for entity_type, entity_id in unannounced:
        with persistence.transaction() as uow:
            record = uow.get_entity(entity_type, entity_id)
        if record.state == PENDING:
            engine.dispatch(_command(engine, record, BIRTH[entity_type], None))
    if unannounced:
        done = set(unannounced)
        with persistence.transaction() as uow:
            ledger = uow.get_entity(LEDGER_TYPE, ledger_id())
            ledger.attributes["unannounced"] = [pair for pair in ledger.attributes["unannounced"]
                                                if tuple(pair) not in done]
            uow.save_entity(ledger)
