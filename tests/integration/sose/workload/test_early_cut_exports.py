"""#1068: every reference domain exports at its first cuts, every opt-in on.

An undeclared attribute is typed from its values, so one that is null on every
entity of a cut (a cart before its first checkout) failed the export. The domains
declare such columns; these tests export each catalog domain's canonical,
workload and opt-in seed-map runs, and the integrated commerce chain, at every
one of their first cuts.
"""

from __future__ import annotations

import pytest

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support import seed_map
from tests.support.storefront import COMPRESSED, WORKLOAD, run

CUTS = 4


def _runs() -> list[tuple[str, str, dict | None, dict | None]]:
    runs = []
    for _, catalog in seed_map._catalogs():
        for name in catalog.names():
            runs.append((name, "canonical", None, None))
            if catalog.get(name).workload is not None:
                runs.append((name, "workload", {}, seed_map.WORKLOAD))
            runs.extend((name, mode, config, seed_map._opt_in_workload(name, mode))
                        for mode, config in seed_map.OPT_IN.get(name, {}).items())
    return runs


def _definition(name: str):
    return next(catalog.get(name) for _, catalog in seed_map._catalogs() if name in catalog.names())


@pytest.mark.parametrize(("name", "mode", "config", "workload"), _runs(),
                         ids=[f"{name}-{mode}" for name, mode, _, _ in _runs()])
def test_each_catalog_run_exports_at_its_first_cuts(name, mode, config, workload, tmp_path):
    job = SimulationJob(job_id=name, definition=_definition(name), persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    if workload is None:
        job.initialize({})
    else:
        job.initialize(config, workload=workload)
    for index in range(CUTS):
        job.run_trigger(trigger_id=f"t{index}")
        export_job(job, tmp_path / str(index))


def test_the_commerce_chain_exports_every_job_at_its_first_cuts(tmp_path):
    from sose.examples.commerce_organization import CommerceOrganization
    from sose.examples.commerce_run import load_config
    from tests.support.commerce_run import TINY

    organization = CommerceOrganization(MemoryPersistence())
    organization.initialize(**load_config(TINY).initialize_kwargs())
    for index in range(CUTS):
        organization.run_trigger(f"t{index}")
        for job in organization.jobs:
            export_job(job, tmp_path / f"{index}-{job.job_id}")


def test_a_storefront_workload_with_accounts_exports_at_ticks_one_to_three(tmp_path):
    """The reported cut: no cart has opened a checkout yet, so ``open_checkout_id`` is all null."""
    config = {**COMPRESSED, "accounts": {"size": 6, "change_probability": 0.5}}
    carts = {}
    for ticks in (1, 2, 3):
        current = run(MemoryPersistence(), config=config, ticks=ticks, workload=WORKLOAD)
        result = export_job(current, tmp_path / str(ticks))
        for entry in result.manifest.datasets:
            if entry.schema.name == "entity.storefront_cart":
                carts[ticks] = [column.name for column in entry.schema.columns]
    assert sorted(carts) == [2, 3]  # the first tick holds no cart yet
    assert all("open_checkout_id" in columns and "order_id" in columns for columns in carts.values())
