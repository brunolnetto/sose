"""The minimal test organization of #1078 and its tiny run configuration.

Storefront -> Warehouse Fulfillment -> Logistics: two boundaries of existing
contracts, declared in ``tests/support/organizations/storefront_delivery.toml``.
Its configuration is the tiny commerce run's sections of those three jobs.
"""

from __future__ import annotations

from pathlib import Path

from tests.support.commerce_run import TINY

DECLARATION = Path(__file__).with_name("organizations") / "storefront_delivery.toml"
CONFIG = {"organization_id": "storefront_delivery", "root_seed": TINY["root_seed"], "cutoff": TINY["cutoff"],
          **{section: TINY[section] for section in ("storefront", "workload", "warehouse_fulfillment", "logistics")}}
