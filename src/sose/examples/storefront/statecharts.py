"""StateCharts of the Storefront domain (#737).

The charts are the legal topology of the process. An event the current state
or a guard does not allow raises: a refused command changes neither the entity
nor the event log. No canonical chart takes a sampled transition; workload mode
samples only on its own visit chart (``workload_chart.py``).

Guards read event keywords, never other aggregates: the caller passes what it
observed (the SKU and quantity added, the checkout opened, the reason given).
Transitions that write attributes do so in their ``on`` action, so the write
and the transition event are one durable step.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

from .vocabulary import CANCEL_REASONS, DECLINE_REASONS, RETURN_REASONS, STOCK_REASONS


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


@probabilistic_transitions({}, excluded_events={"delist", "classify"})
class StorefrontSkuChart(StateChart):
    """A listing the storefront sells; a delisted SKU can no longer be reserved.

    ``classify`` records the catalog owner's brand and category of the listing
    (#1022). It runs once, at seeding, and only when the catalog is configured.
    """

    allow_event_without_transition = False

    listed = State(initial=True)
    delisted = State(final=True)

    delist = listed.to(delisted)
    classify = listed.to.itself(on="record_classification")

    def record_classification(self, brand: str | None = None, category_id: str | None = None,
                              **_kwargs: object) -> None:
        for name, value in (("brand", brand), ("category_id", category_id)):
            if value is not None:
                self.model.attributes[name] = value


@probabilistic_transitions({}, excluded_events={"publish"})
class StorefrontCategoryChart(StateChart):
    """A node of the catalog's category tree (#1022), published at seeding, parents first."""

    allow_event_without_transition = False

    drafted = State(initial=True)
    published = State(final=True)

    publish = drafted.to(published)


@probabilistic_transitions({}, excluded_events={"start", "view", "end"})
class StorefrontSessionChart(StateChart):
    """One visit: it starts, shows product pages, and ends when the shopper leaves."""

    allow_event_without_transition = False

    scheduled = State(initial=True)
    browsing = State()
    ended = State(final=True)

    start = scheduled.to(browsing)
    view = browsing.to.itself(cond="names_sku", on="record_view")
    end = browsing.to(ended)

    def names_sku(self, sku: object = None, **_kwargs: object) -> bool:
        return _text(sku)

    def record_view(self, sku: str, **_kwargs: object) -> None:
        self.model.attributes["views"] = [*self.model.attributes["views"], sku]
        self.model.attributes["last_viewed"] = sku


@probabilistic_transitions({}, excluded_events={
    "add_item", "remove_item", "begin_checkout", "resume", "convert", "abandon"})
class StorefrontCartChart(StateChart):
    """The cart of one session, created by its first add.

    ``lines`` is an ordered list of ``[sku, quantity]``; ``last_removal`` is the
    shopper step and SKU of the latest removal. A checkout freezes the
    cart (``checking_out``) until it ends: ``resume`` reopens it after a refused
    reservation or a declined payment, ``convert`` closes it with the order.
    """

    allow_event_without_transition = False

    open = State(initial=True)
    checking_out = State()
    converted = State(final=True)
    abandoned = State(final=True)

    add_item = open.to.itself(cond="is_addition", on="record_add")
    remove_item = open.to.itself(cond="holds_line", on="record_removal")
    begin_checkout = open.to(checking_out, cond=["has_lines", "names_checkout"], on="record_checkout")
    resume = checking_out.to(open, on="clear_checkout")
    convert = checking_out.to(converted, cond="names_order", on="record_order")
    abandon = open.to(abandoned) | checking_out.to(abandoned)

    def is_addition(self, sku: object = None, quantity: object = None, **_kwargs: object) -> bool:
        return _text(sku) and type(quantity) is int and quantity >= 1

    def record_add(self, sku: str, quantity: int, **_kwargs: object) -> None:
        lines = [list(line) for line in self.model.attributes["lines"]]
        for line in lines:
            if line[0] == sku:
                line[1] += quantity
                break
        else:
            lines.append([sku, quantity])
        self.model.attributes["lines"] = lines

    def holds_line(self, sku: object = None, **_kwargs: object) -> bool:
        return any(line[0] == sku for line in self.model.attributes["lines"])

    def record_removal(self, sku: str, at_step: object = None, **_kwargs: object) -> None:
        self.model.attributes["lines"] = [line for line in self.model.attributes["lines"] if line[0] != sku]
        self.model.attributes["last_removal"] = [at_step, sku]

    def has_lines(self, **_kwargs: object) -> bool:
        return bool(self.model.attributes["lines"])

    def names_checkout(self, checkout_id: object = None, **_kwargs: object) -> bool:
        return _text(checkout_id)

    def record_checkout(self, checkout_id: str, **_kwargs: object) -> None:
        self.model.attributes["open_checkout_id"] = checkout_id
        self.model.attributes["checkout_ids"] = [*self.model.attributes["checkout_ids"], checkout_id]

    def clear_checkout(self, **_kwargs: object) -> None:
        self.model.attributes["open_checkout_id"] = None

    def names_order(self, order_id: object = None, **_kwargs: object) -> bool:
        return _text(order_id)

    def record_order(self, order_id: str, **_kwargs: object) -> None:
        self.model.attributes["order_id"] = order_id


@probabilistic_transitions({}, excluded_events={"reserve", "reject", "complete", "decline", "abandon"})
class StorefrontCheckoutChart(StateChart):
    """One checkout attempt: reserve every line, then one payment attempt places the order."""

    allow_event_without_transition = False

    started = State(initial=True)
    awaiting_payment = State()
    completed = State(final=True)
    unavailable = State(final=True)
    declined = State(final=True)
    abandoned = State(final=True)

    reserve = started.to(awaiting_payment)
    reject = started.to(unavailable, cond="has_stock_reason", on="record_reason")
    complete = awaiting_payment.to(completed, cond="names_order", on="record_order")
    decline = awaiting_payment.to(declined, cond="has_decline_reason", on="record_reason")
    abandon = awaiting_payment.to(abandoned)

    def has_stock_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in STOCK_REASONS

    def has_decline_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in DECLINE_REASONS

    def record_reason(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["reason"] = reason

    def names_order(self, order_id: object = None, **_kwargs: object) -> bool:
        return _text(order_id)

    def record_order(self, order_id: str, **_kwargs: object) -> None:
        self.model.attributes["order_id"] = order_id


@probabilistic_transitions({}, excluded_events={"authorize", "decline"})
class StorefrontPaymentChart(StateChart):
    """One authorization request to the payment provider and its answer.

    Capture, settlement, chargebacks and refunds belong to ``cards_payments``.
    """

    allow_event_without_transition = False

    requested = State(initial=True)
    authorized = State(final=True)
    declined = State(final=True)

    authorize = requested.to(authorized)
    decline = requested.to(declined, cond="has_decline_reason", on="record_reason")

    def has_decline_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in DECLINE_REASONS

    def record_reason(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["reason"] = reason


@probabilistic_transitions({}, excluded_events={"commit", "release", "transfer"})
class StorefrontReservationChart(StateChart):
    """A soft hold of units of one SKU's sellable allocation for one checkout line.

    ``held`` during payment, ``committed`` to a placed order, ``transferred``
    when the order is handed to fulfilment, ``released`` back to the allocation.
    """

    allow_event_without_transition = False

    held = State(initial=True)
    committed = State()
    transferred = State(final=True)
    released = State(final=True)

    commit = held.to(committed)
    release = held.to(released) | committed.to(released)
    transfer = committed.to(transferred)


@probabilistic_transitions({}, excluded_events={
    "cancel", "release", "deliver", "request_return", "receive_return", "close"})
class StorefrontOrderChart(StateChart):
    """A placed order, from the storefront's side.

    ``release`` hands it to fulfilment (``order_to_cash``) when the cancellation
    window ends; ``deliver`` is the delivery notice fulfilment sends back.
    """

    allow_event_without_transition = False

    placed = State(initial=True)
    released = State()
    delivered = State()
    returning = State()
    cancelled = State(final=True)
    returned = State(final=True)
    closed = State(final=True)

    cancel = placed.to(cancelled, cond="has_cancel_reason", on="record_cancel_reason")
    release = placed.to(released)
    deliver = released.to(delivered)
    request_return = delivered.to(returning, cond="has_return_reason", on="record_return_reason")
    receive_return = returning.to(returned)
    close = delivered.to(closed)

    def has_cancel_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in CANCEL_REASONS

    def has_return_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in RETURN_REASONS

    def record_cancel_reason(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["cancel_reason"] = reason

    def record_return_reason(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["return_reason"] = reason
