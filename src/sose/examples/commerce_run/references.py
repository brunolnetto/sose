"""The referential check of an integrated commerce export, over the exported files alone (#1029).

The check of the declared ``commerce`` organization (#1078): the references and
rules of its five domains (``organizations/domains/``) and of its boundary
contracts (``organizations/contracts/``), collected by
:func:`~sose.examples.organization_run.admission.organization_checks`. It checks
four kinds of rule:

- **references**: each id column names a row of its target dataset in the same
  export (storefront order -> fulfillment -> logistics shipment -> WMS pick and
  movement -> P2P purchase order, campaign contacts -> orders, returns -> items,
  a route reading -> its cause, which is an earlier reading or the hand-over);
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

from ..organization_run import references as _generic
from ..organization_run.admission import organization_checks
from ..organization_run.references import (
    DanglingReferenceError,
    LastTick,
    Reference,
    Rows,
    load_entities,
)
from .config import ORGANIZATION

__all__ = ["REFERENCES", "DanglingReferenceError", "LastTick", "Reference", "check_references", "load_entities"]

REFERENCES, RULES = organization_checks(ORGANIZATION)


def check_references(rows: Rows, *, last_tick: LastTick | None = None, strict: bool = True) -> dict:
    """The report of every rule over ``rows`` (entity type -> exported rows).

    ``last_tick`` is the cut's last tick: a release or a reorder in it may not have
    reached its consumer yet; without it, none may. With ``strict``, raise
    :class:`DanglingReferenceError` when a rule fails.
    """
    return _generic.check_references(rows, references=REFERENCES, rules=RULES, last_tick=last_tick, strict=strict)
