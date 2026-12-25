"""Closed vocabularies of the Storefront domain (#737).

A reason is a label recorded by the transition that ends a record. No metric
derives a rate from a reason: rates count transitions, and reasons only split
an already counted population.
"""

from __future__ import annotations

# Why a checkout could not reserve its lines.
STOCK_REASONS = ("out_of_stock", "delisted")
# The authorization response of a declined payment attempt (an issuer's answer).
DECLINE_REASONS = ("insufficient_funds", "suspected_fraud", "card_expired")
# Why a shopper cancelled an order inside the cancellation window.
CANCEL_REASONS = ("changed_mind", "found_cheaper", "ordered_by_mistake")
# Why a shopper returned a delivered order.
RETURN_REASONS = ("wrong_size", "damaged", "not_as_described", "changed_mind")
# Default labels of the opt-in customer accounts (#1021): labels only, no behaviour.
REGIONS = ("north", "south", "east", "west")
SEGMENTS = ("consumer", "small_business", "corporate")
