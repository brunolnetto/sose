"""The tiny integrated commerce run of the tests (#1029).

The bundled small profile with half-hour ticks and an eight-hour cutoff, fewer
shoppers who return half their orders, a compressed order lifecycle, low opening
stock and short supplier lead times, so
a short run still reaches every link of the chain: shipped orders delivered and
picked, reorders bought and received, returns by item, campaign contacts and
problems on the way of a shipment (#1058), some of which reach another shipment (#1059), and readings that reach the job late (#1060).
"""

from __future__ import annotations

import copy
import tomllib

from sose.examples.commerce_run import SMALL_PROFILE

SMALL = tomllib.loads(SMALL_PROFILE.read_text(encoding="utf-8"))


def _tiny() -> dict:
    config = copy.deepcopy(SMALL)
    config["cutoff"] = "PT8H"  # sixteen half-hour ticks
    config["storefront"].update(
        tick_step="PT30M", step_interval="PT30M", cancellation_window="PT30M", cancel_after="PT15M",
        delivery_lead_time="PT1H", return_window="PT4H", return_after="PT30M", return_transit="PT30M",
        item_returns={"second_return_after": "PT1H"})
    config["workload"]["arrival"]["rate"] = 6.0
    config["workload"]["horizon"]["until"] = "PT6H"
    config["workload"]["decisions"]["after_purchase"] = {"keep_order": 0.45, "cancel_order": 0.05,
                                                         "return_order": 0.5}
    # Most multi-unit lines split, and the back-ordered part still waits at the cut.
    config["warehouse_fulfillment"]["storefront_intake"].update(
        handling_time="PT30M", split_probability=0.9, backorder_delay_min="PT3H", backorder_delay_max="PT6H")
    for line in config["warehouse_management"]["network"]["stock"]:
        line.update(opening=max(2, line["opening"] // 6), reorder_point=max(1, line["reorder_point"] // 6))
    for contract in config["p2p"]["population"]["contracts"]:
        contract["lead_time"] = "PT2H"
    # #1058: half the legs are held up for minutes, not hours, and every held-up leg records
    # a problem on the way, so the short cut exports exception readings to the referential check.
    # #1059: half the problems reach another shipment at the same hub or with the same carrier.
    config["logistics"]["fulfillment_intake"].update(
        delay_probability=0.5, delay_min="PT10M", delay_max="PT20M",
        route_exceptions={"probability": 1.0, "spread": {"probability": 0.5, "within": "PT10M"}},
        # #1060: a third of the readings reach the job half an hour to two hours late.
        recording_lag={"probability": 0.35, "lag_min": "PT30M", "lag_max": "PT2H"})
    return config


TINY = _tiny()


SEED_MAP_TRIGGERS = 12  # shipments delivered and picked, reorders bought


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``): no export."""
    from sose.examples.commerce_organization import CommerceOrganization
    from sose.examples.commerce_run import load_config
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    organization = CommerceOrganization(store)
    organization.initialize(**load_config(TINY).initialize_kwargs())
    for index in range(SEED_MAP_TRIGGERS):
        organization.run_trigger(f"t{index}")
    return store
