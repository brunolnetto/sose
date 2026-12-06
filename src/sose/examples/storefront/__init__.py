"""Storefront reference domain (#737, child of #711).

An online store's demand side: a shopper's session, product views, a cart
with adds and removals, a checkout that reserves the sellable allocation of
each SKU and makes one payment authorization attempt, the order it places,
and what becomes of that order on the storefront's side: a cancellation
inside the cancellation window, or a return with a reason after delivery.
Fulfilment, capture and settlement stay with ``order_to_cash``,
``warehouse_fulfillment`` and ``cards_payments``. See
``docs/examples/storefront/specification.md``.
"""
