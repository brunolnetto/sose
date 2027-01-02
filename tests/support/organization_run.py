"""The minimal test organization of #1078 and its tiny run configuration.

Storefront -> Warehouse Fulfillment -> Logistics: two boundaries of existing
contracts, declared in ``tests/support/organizations/storefront_delivery.toml``.
Its configuration is the tiny commerce run's sections of those three jobs.

:func:`declared_check` is the referential check of a statically declared
organization, for the exports of the compositions it declares (#1077).
"""

from __future__ import annotations

from functools import partial
from importlib import resources
from pathlib import Path

from sose.examples.organization_run import check_references, load_organization, organization_checks
from tests.support.commerce_run import TINY

DECLARATION = Path(__file__).with_name("organizations") / "storefront_delivery.toml"
CONFIG = {"organization_id": "storefront_delivery", "root_seed": TINY["root_seed"], "cutoff": TINY["cutoff"],
          **{section: TINY[section] for section in ("storefront", "workload", "warehouse_fulfillment", "logistics")}}

STATIC = Path(str(resources.files("sose.examples.organizations"))) / "static"


def declared_check(organization_id: str):
    """The referential check of a statically declared organization (``organizations/static/<id>.toml``)."""
    references, rules = organization_checks(load_organization(STATIC / f"{organization_id}.toml"))
    return partial(check_references, references=references, rules=rules)
