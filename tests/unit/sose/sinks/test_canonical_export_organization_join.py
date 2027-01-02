"""Cross-export owner join: revenue and workforce exports of one admitted organization (#1035).

The real fixtures run the composed organization of #964 (``order_to_cash`` and
``workforce_recruiting`` of ``org:acme``) and a workforce of ``org:other`` in one store,
export each job with the canonical producer, and join the exports by reading
``manifest.json`` only. Adversarial cases edit one exported manifest.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.composition.organization import OrganizationDefinition, ProcessComponent, ScheduledJob
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.export import (
    Manifest,
    NotOneOrganization,
    SharedOrganization,
    parse_manifest,
    shared_organization,
)
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export.producer import export_run
from tests.support.unit_economics_organization import (
    ORGANIZATION,
    OTHER_PEOPLE,
    PEOPLE,
    SELLER,
    admission,
    run_organizations,
)

TWIN = "twin:people"


def _twin_definition() -> OrganizationDefinition:
    """Another organization that reuses the name ``org:acme``: a different definition."""
    return OrganizationDefinition(
        organization_id=ORGANIZATION, version=1,
        components=(ProcessComponent("people", "workforce_recruiting", TWIN, ("EmployeeChart",)),),
        jobs=(ScheduledJob(TWIN, "people", "trigger:people"),))


def _exported(store, job_id: str, root: Path, namespace: str | None = None) -> Manifest:
    """The job's manifest, read back from the published ``manifest.json`` only."""
    result = export_run(store, store, job_id=job_id, root=root / job_id, namespace=namespace)
    return parse_manifest(json.loads((result.path / "manifest.json").read_bytes()))


@pytest.fixture(scope="module")
def exports(tmp_path_factory) -> dict[str, Manifest]:
    store = MemoryPersistence()
    run_organizations(store)
    for job in build_attested_component_jobs(
            _twin_definition(), store, worker_id="worker-1",
            backend_factory=lambda at: SimPyBackend(origin=at), **admission()):
        job.initialize({})
    root = tmp_path_factory.mktemp("join")
    found = {job: _exported(store, job, root) for job in (SELLER, PEOPLE, OTHER_PEOPLE, TWIN)}
    # The same organization run again in a second store, exported as that store.
    again = MemoryPersistence()
    run_organizations(again)
    found["again"] = _exported(again, PEOPLE, root / "again", namespace="second-store")
    return found


def test_revenue_and_workforce_of_one_composed_organization_join(exports) -> None:
    shared = shared_organization([exports[SELLER], exports[PEOPLE]])
    assert isinstance(shared, SharedOrganization)
    assert (shared.store_namespace, shared.organization_id, shared.config_epoch) == (
        "sose", ORGANIZATION, 0)
    assert shared.definition_fingerprint == exports[SELLER].run.organization[
        "definition_fingerprint"]
    assert shared.components == ((SELLER, "o2c", "order_to_cash"),
                                 (PEOPLE, "people", "workforce_recruiting"))
    assert shared_organization([exports[PEOPLE], exports[SELLER]]) == shared


def _edited(manifest: Manifest, **organization) -> Manifest:
    run = manifest.run
    return dataclasses.replace(manifest, run=dataclasses.replace(
        run, organization=None if organization.get("drop") else {**run.organization,
                                                                  **organization}))


CASES = {
    "another organization": (lambda e: [e[SELLER], e[OTHER_PEOPLE]], "different owners"),
    "the same name, another definition": (lambda e: [e[SELLER], e[TWIN]], "different owners"),
    "a stale config epoch": (lambda e: [e[SELLER], _edited(e[PEOPLE], config_epoch=1)],
                             "different owners"),
    "another store": (lambda e: [e[SELLER], e["again"]], "different stores"),
    "an unattested run": (lambda e: [e[SELLER], _edited(e[PEOPLE], drop=True)],
                          "is not a component"),
    "one job twice": (lambda e: [e[PEOPLE], e[PEOPLE]], "one job is exported more"),
    "one component twice": (lambda e: [e[SELLER], _edited(e[PEOPLE], component_id="o2c")],
                            "one component is exported more"),
    "a single export": (lambda e: [e[SELLER]], "at least two components"),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_exports_without_one_admitted_organization_do_not_join(exports, case) -> None:
    manifests, reason = CASES[case]
    with pytest.raises(NotOneOrganization, match=reason):
        shared_organization(manifests(exports))


def test_one_name_alone_is_no_owner(exports) -> None:
    """The twin and acme share ``organization_id`` but not the admitted definition."""
    twin, acme = exports[TWIN].run.organization, exports[PEOPLE].run.organization
    assert twin["organization_id"] == acme["organization_id"]
    assert twin["definition_fingerprint"] != acme["definition_fingerprint"]
