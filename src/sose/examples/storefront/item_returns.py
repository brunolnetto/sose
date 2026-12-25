"""Opt-in returns by order item of workload mode (#1023).

With ``StorefrontConfig.item_returns`` set, a visit that decides ``return_order``
keeps its order on the ``keep`` path (released, delivered, closed when the
return window ends) and returns some of its items instead, in one or two
``storefront_return`` records. Without it nothing here runs, so canonical runs
and the other workload runs are unchanged.

- An order item is the pair (order id, ``line``): the 0-based position in the
  order's ``lines``, the identity the ``storefront.order_released`` contract
  carries (#1025). A ``storefront_return_line`` is keyed by its return and that
  line, and names the item by ``order_id`` and ``line``.
- Return ``n`` falls due a fixed time after the placement (the cancellation
  window, the delivery lead time, ``return_after`` and, for the second,
  ``second_return_after``). It is requested at the first planning boundary at or
  after that time, so it never precedes the delivery; it and its lines are
  received ``return_transit`` later.
- A return takes only units not yet returned: the units it returns are drawn
  when it is requested, from what the earlier return left. The refund due is at
  most the price of the returned units, and the reason may be missing (null).

Every draw is keyed by the visit's workload index and the return and line it
decides (``sose.workload.arrivals.draw``), never by tick or order of work. A
return and its lines are saved in one transaction, and saving or scheduling
again is a no-op, so a restarted run equals a continuous one.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from fractions import Fraction
from math import floor

from sose.core.entity_reads import entity_reads_of
from sose.workload.arrivals import draw
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id

from .accounts import choose
from .entities import StorefrontReturn, StorefrontReturnLine
from .foundation import (
    CART,
    NAMESPACE,
    ORDER,
    act,
    cart_id,
    entity_id,
    require,
    save_new,
    schedule,
    session_id,
)
from .return_chart import RETURN, RETURN_LINE
from .workload_chart import CASE_TYPE


def return_id(order_id: str, number: int) -> str:
    return entity_id(RETURN, order_id, number)


def return_line_id(return_id_: str, line: int) -> str:
    return entity_id(RETURN_LINE, return_id_, line)


def due_offsets(config) -> dict[int, timedelta]:
    """How long after its placement each return of an order falls due."""
    first = config.cancellation_window + config.delivery_lead_time + config.return_after
    return {1: first, 2: first + config.item_returns.second_return_after}


class _Draws:
    """The keyed draws of one visit."""

    def __init__(self, run, index: int) -> None:
        self.run, self.index = run, index

    def __call__(self, mechanism: str) -> float:
        return draw(self.run.spec, domain=self.run.domain, index=self.index, mechanism=mechanism)


def _arrived(case) -> datetime:
    return datetime.fromisoformat(case.attributes["arrived_at"])


class _Cases:
    """The workload cases of one job, by index, in arrival order."""

    def __init__(self, reads, engine, run) -> None:
        self.reads, self.engine, self.run = reads, engine, run
        cursor = reads.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
        self.created = 0 if cursor is None else int(cursor.attributes["next_index"])

    def at(self, index: int):
        run = self.run
        return self.reads.entity(CASE_TYPE, workload_case_id(self.engine.owner_id, run.domain, run.spec,
                                                             run.support, index))

    def _first_after(self, moment: datetime) -> int:
        low, high = 0, self.created
        while low < high:
            middle = (low + high) // 2
            if _arrived(self.at(middle)) <= moment:
                low = middle + 1
            else:
                high = middle
        return low

    def arrived_between(self, after: datetime, until: datetime):
        """The cases that arrived in ``(after, until]``."""
        index = self._first_after(after)
        while index < self.created:
            case = self.at(index)
            if _arrived(case) > until:
                return
            yield case
            index += 1


def _returned_order(reads, case):
    """The order of a visit that decided to return it, or ``None``."""
    if not any(event == "return_order" for _visit, event in case.attributes.get("choices", [])):
        return None
    # The decision is taken in the step that places the order, long before a return falls due.
    cart = require(reads, CART, cart_id(session_id(case.id)))
    return require(reads, ORDER, cart.attributes["order_id"])


def returned_units(reads, order, before: int) -> dict[int, int]:
    """Units of each order line returned by the order's returns numbered below ``before``."""
    units: dict[int, int] = {}
    for number in range(1, before):
        for line in range(len(order.attributes["lines"])):
            record = reads.entity(RETURN_LINE, return_line_id(return_id(order.id, number), line))
            if record is not None:
                units[line] = units.get(line, 0) + int(record.attributes["quantity"])
    return units


def _line(policy, reasons: dict[str, float], draws, number: int, item: tuple) -> dict[str, object]:
    line, sku, open_units, price = item
    key = f"{number}:{line}"
    quantity = min(1 + int(draws(f"return_quantity:{key}") * open_units), open_units)
    value = quantity * price
    partial = draws(f"refund_partial:{key}") < policy.partial_refund_probability
    missing = draws(f"return_reason_missing:{key}") < policy.reason_missing_probability
    return {"line": line, "sku": sku, "quantity": quantity, "unit_price_minor": price,
            "refund_due_minor": partial_refund(value, policy.partial_refund_share) if partial else value,
            "reason": None if missing else choose(draws(f"return_line_reason:{key}"), reasons)}


def partial_refund(value_minor: int, share: float) -> int:
    """``floor(share × value)`` in exact arithmetic, the share read through its shortest ``repr``."""
    return floor(Fraction(repr(share)) * value_minor)


def plan_lines(config, draws, order_lines: list, returned: dict[int, int], number: int) -> list[dict[str, object]]:
    """The items return ``number`` takes back; empty when it does not happen."""
    policy = config.item_returns
    if number > 1 and draws("item_return_second") >= policy.second_return_probability:
        return []
    open_items = [(line, sku, quantity - returned.get(line, 0), price)
                  for line, (sku, quantity, price) in enumerate(order_lines) if quantity > returned.get(line, 0)]
    if not open_items:
        return []
    chosen = [item for item in open_items if draws(f"return_line:{number}:{item[0]}") < policy.line_probability]
    if not chosen:
        pick = min(int(draws(f"return_pick:{number}") * len(open_items)), len(open_items) - 1)
        chosen = [open_items[pick]]
    return [_line(policy, config.return_reasons, draws, number, item) for item in chosen]


def _records(engine, order, number: int, lines: list[dict[str, object]]) -> list:
    rid = return_id(order.id, number)
    header = engine.context.entities.create(StorefrontReturn, key=(NAMESPACE, order.id, number),
                                            state="pending", attributes={
        "order_id": order.id, "return_number": number})
    return [header, *(engine.context.entities.create(
        StorefrontReturnLine, key=(NAMESPACE, rid, line["line"]), state="pending",
        attributes={"return_id": rid, "order_id": order.id, **line}) for line in lines)]


def _request(persistence, engine, config, draws, order, number: int) -> None:
    reads = entity_reads_of(persistence)
    rid = return_id(order.id, number)
    if reads.entity(RETURN, rid) is None:
        lines = plan_lines(config, draws, order.attributes["lines"], returned_units(reads, order, number), number)
        if not lines:
            return
        save_new(persistence, engine.owner_id, *_records(engine, order, number, lines))
    records = [require(reads, RETURN, rid), *(
        record for line in range(len(order.attributes["lines"]))
        if (record := reads.entity(RETURN_LINE, return_line_id(rid, line))) is not None)]
    received_at, session = engine.context.clock.now + config.return_transit, order.attributes["session_id"]
    for record in records:
        act(engine, record, "request", session=session, step=0)
        schedule(engine, record, "receive", received_at, session=session)


def request_due_returns(persistence, engine, config, run) -> None:
    """Request every item return that falls due at this planning boundary (idempotent)."""
    reads = entity_reads_of(persistence)
    now, step = engine.context.clock.now, config.tick_step
    # A visit places its order at most one session lifetime after its arrival.
    lifetime = step + (config.session_timeout_steps + 1) * config.step_interval
    cases = _Cases(reads, engine, run)
    for number, offset in due_offsets(config).items():
        for case in cases.arrived_between(now - offset - step - lifetime, now - offset):
            order = _returned_order(reads, case)
            if order is None:
                continue
            due = datetime.fromisoformat(order.attributes["placed_at"]) + offset
            if now - step < due <= now:
                _request(persistence, engine, config, _Draws(run, int(case.attributes["workload_index"])),
                         order, number)
