"""Sources of the finance contracts (#1077): what Order to Cash hands their publishers.

``billing.payment_requested`` and ``ledger.postable_fact`` are producer-independent:
each producer names its own source. Order to Cash's read its amounts in the minor
units of the job's currency, so each is built from the producer job.
"""

from __future__ import annotations

from sose.examples.order_to_cash_finance import currency_exponent, finance_sources


def payment_requests(job):
    """The ``RequestSource`` of the Order to Cash job's card payment attempts."""
    return finance_sources(currency_exponent(job))[0]


def postable_facts(job):
    """The ``PostableSource`` of the job's invoices and collections."""
    return finance_sources(currency_exponent(job))[1]
