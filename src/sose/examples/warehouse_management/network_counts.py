"""Cycle counts of the opt-in warehouse network (#1027, #1062).

The count runs at midnight in ``start_at``'s offset (00:00 UTC for a UTC start).
Day ``n`` of the run is the midnight ``n`` days after its start date; the first count is on day 1. Without ``count_calendars``
every position is counted every day and only a difference leaves a fact: an
``adjustment`` movement without a cause.

With ``count_calendars`` (#1062) a warehouse is counted on the days of its
calendar (every day when it has none), and every count of a position is one
``warehouse_stock_count`` record, with or without a difference:

- ``counted_at``: the count's instant, the day's midnight or, when a later
  movement was already booked, that movement's instant (``moved_at`` never
  decreases);
- ``book_units``: the position's on-hand units before the count;
- ``counted_units``: the units the count found, its on-hand units after it;
- ``adjustment_movement_id``: the ``adjustment`` movement of the difference,
  null when there is none. That movement has the count as its cause and the
  count's instant;
- ``through_sequence``: the last movement of the job's ledger the count
  includes, so ``counted_units`` is the position's ``opening_on_hand`` plus its
  movements up to that sequence, from the export alone.

The draws (``adjustment``, ``adjustment_units``) are keyed by the position and
the day, so a calendar only skips days: a day it counts draws what a daily count
of that day would.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sose.domain.entity import Entity

from .network_chart import COUNT_TYPE, LEDGER_TYPE, MOVEMENT_TYPE, PENDING, POSITION_TYPE
from .network_stock import KEY_PREFIX, Book, _at, ledger_id, network_id, uniform


def count_days(persistence, now: datetime) -> list[datetime]:
    """The midnights, in ``start_at``'s offset, after the last cycle count, up to ``now``."""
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


def _record(engine, book: Book, position: Entity, difference: int, *, day: datetime, ordinal: int) -> None:
    """One recorded count of ``position``, and the adjustment of its difference."""
    values = position.attributes
    counted_at = max(day, _at(book.ledger.attributes["last_moved_at"]))
    count = engine.context.entities.create(
        Entity, key=(KEY_PREFIX, "count", values["warehouse"], values["sku"], ordinal), entity_type=COUNT_TYPE,
        state=PENDING, attributes={
            "position_id": position.id, "warehouse": values["warehouse"], "sku": values["sku"],
            "counted_at": counted_at.isoformat(), "book_units": int(values["on_hand"]),
            "counted_units": int(values["on_hand"]) + difference, "adjustment_movement_id": None,
            "through_sequence": None})
    book.created(count)
    if difference:
        sequence = int(book.ledger.attributes["next_sequence"])
        book.move(position, difference, kind="adjustment", at=day, cause=count)
        count.attributes["adjustment_movement_id"] = network_id(MOVEMENT_TYPE, "movement", sequence)
    count.attributes["through_sequence"] = int(book.ledger.attributes["next_sequence"]) - 1


def cycle_count(persistence, engine, config, day: datetime) -> None:
    """Book the counts of ``day`` and the differences they find, once."""
    network = config.network
    ordinal = (day.date() - config.start_at.date()).days
    with persistence.transaction() as uow:
        book = Book(engine, uow)
        if _at(book.ledger.attributes["counted_through"]) >= day:
            return
        for line in network.stock:
            if not network.counts_on(line.warehouse, ordinal):
                continue
            position = book.position(line.warehouse, line.sku)
            key = (POSITION_TYPE, line.warehouse, line.sku, ordinal)
            difference = _difference(network, config.random_seed, key, int(position.attributes["on_hand"]))
            if network.count_calendars is not None:
                _record(engine, book, position, difference, day=day, ordinal=ordinal)
            elif difference:
                book.move(position, difference, kind="adjustment", at=day, cause=None)
        book.ledger.attributes["counted_through"] = day.isoformat()
        book.save()
