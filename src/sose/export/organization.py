"""Cross-export owner join: do these exports belong to one admitted organization? (#1035)

The in-process check of #964 (``sose.unit_economics.ownership``) reads two jobs'
``OrganizationJobAttestation`` from ONE store and requires the same organization,
admitted definition fingerprint and config epoch. Each manifest already carries that
attestation (``run.organization``, contract section 3) and the store it was read from
(``run.store_namespace``), so its shared-organization part needs no new dataset:

- every run is attested (``run.organization`` is not null);
- every run lives in one store (equal ``run.store_namespace``): the fingerprint names a
  definition, not an execution, so two stores running one definition attest equally;
- every run shares ``(organization_id, definition_fingerprint, config_epoch)``. The
  fingerprint hashes the whole admitted definition, its organization id, epoch and
  every component with its domain and owner, so two organizations with one name, a
  job left on a stale epoch or a partly re-attested organization all differ here;
- the runs are distinct components (no component or job counted twice).

Weaker than #964: the domain role of each run (revenue or workforce) is left to the
caller, which reads ``run.domain_name``, and the attestation's ``owner_id`` is not
exported (the runtime enforces ``owner_id == job_id`` at registration). A shared
namespace is taken as one execution (contract decision 3).

The check trusts the producer exactly as the in-process check trusts the store: a
manifest carries no signature, so a hand-edited ``run.organization`` is not detected.
Pure: it reads validated manifests only and computes no metric.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .manifest import Manifest


class NotOneOrganization(ValueError):
    """The exports do not prove one admitted organization; the message says why."""


@dataclass(frozen=True, slots=True)
class SharedOrganization:
    """The admitted organization the exports belong to, and its components by ``job_id``."""

    store_namespace: str
    organization_id: str
    definition_fingerprint: str
    config_epoch: int
    components: tuple[tuple[str, str, str], ...]
    """``(job_id, component_id, domain_name)`` of each run, sorted by ``job_id``."""


def _admission(manifest: Manifest) -> tuple[str, str, str, int]:
    run = manifest.run
    organization = run.organization
    if organization is None:
        raise NotOneOrganization(f"run {run.job_id!r} ({run.domain_name}) is not a component "
                                 "of an admitted organization: run.organization is null")
    return (run.store_namespace, organization["organization_id"],
            organization["definition_fingerprint"], organization["config_epoch"])


def _distinct(manifests: Sequence[Manifest]) -> tuple[tuple[str, str, str], ...]:
    components = sorted((m.run.job_id, m.run.organization["component_id"], m.run.domain_name)
                        for m in manifests)
    for label, index in (("job", 0), ("component", 1)):
        seen = [item[index] for item in components]
        if len(set(seen)) != len(seen):
            raise NotOneOrganization(f"one {label} is exported more than once: {sorted(seen)}")
    return tuple(components)


def shared_organization(manifests: Sequence[Manifest]) -> SharedOrganization:
    """The organization two or more exports of distinct components share, or raise why not."""
    if len(manifests) < 2:
        raise NotOneOrganization("an owner join needs the exports of at least two components")
    admissions = [_admission(manifest) for manifest in manifests]
    stores = sorted({admission[0] for admission in admissions})
    if len(stores) > 1:
        raise NotOneOrganization(f"the runs live in different stores {stores}: an attestation "
                                 "names a definition, not the execution that ran it")
    found = sorted({admission[1:] for admission in admissions}, key=repr)
    if len(found) > 1:
        raise NotOneOrganization(f"the runs have different owners: {found} "
                                 "(organization, definition, epoch)")
    store, (organization_id, fingerprint, epoch) = stores[0], found[0]
    return SharedOrganization(store, organization_id, fingerprint, epoch, _distinct(manifests))
