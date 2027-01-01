"""The example run of Order to Cash billed by card and journaled by Record to Report (#1077).

The run starts late on 31 August, so the invoice falls in 2026-08 and the
collection in 2026-09: the journal has one fact in each period.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sose.examples.order_to_cash_finance import OrderToCashFinance

START = datetime(2026, 8, 31, 20, 0, tzinfo=UTC)
O2C = {"start_at": START.isoformat()}
TRIGGERS = 12  # past the collection and its journal entry


def chain(store) -> OrderToCashFinance:
    return OrderToCashFinance(store)


# Declines take three attempts, each retried one to six hours later, then the case.
DECLINED_TRIGGERS = 30


def run(store, *, triggers: int = TRIGGERS, restart_with=None, decline_probability: float = 0.0,
        on_trigger=None) -> OrderToCashFinance:
    """Run the three jobs to the cut; ``restart_with(store)`` reopens the store before every trigger.

    ``on_trigger(current, trigger_id)`` runs each trigger instead of ``run_trigger``.
    """
    current = chain(store)
    current.initialize(o2c_config=O2C, cards_config={"payment_intake": {"decline_probability": decline_probability}})
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            current = chain(store)
        if on_trigger is None:
            current.run_trigger(f"t{index}")
        else:
            on_trigger(current, f"t{index}")
    return current


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``): one payment decided."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, decline_probability=0.05)
    return store


def seed_map_retry_run():
    """The declined chain run of the seed map: every decline draws the retry of the next attempt."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, triggers=DECLINED_TRIGGERS, decline_probability=1.0)
    return store
