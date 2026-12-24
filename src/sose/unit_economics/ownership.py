"""Revenue and workforce under one owner: the organization a composition admitted (#964).

A composed organization (#496) admits each component job under an immutable
``OrganizationJobAttestation`` (organization, admitted definition fingerprint,
config epoch, component, owner, domain) kept in the job's checkpoint. Two jobs
share an owner when both checkpoints attest the same organization under the same
admitted definition and epoch. That is the only owner revenue per employee
accepts: SOSE has no other cross-domain identity, and an owner is never inferred
from names or times.

What is enforced: ``OwnershipFacts`` are trusted only when ``ownership`` read them
from a store; facts built by hand or copied with ``dataclasses.replace`` are
refused. What is not: the revenue and workforce facts are matched to the bound
jobs by their ``SourceRef`` labels, which this module does not authenticate; read
them with the ``sources.py`` adapters from the same store.

- ``organization_binding``: the attestation of one job, read from its checkpoint
  (``job_state``, a method of the persistence core, so no capability is needed);
  ``None`` for a job that is not a component of an admitted organization. Its
  ``job_id`` is the owner the attestation names.
- ``ownership``: the bindings of the revenue job and the workforce job, sealed as
  read from the store.
- ``shared_owner``: the organization both sources belong to, or ``NotCalculable``
  naming why they do not share one.

The revenue job is the owner of the revenue source: the posting owner of
recognized revenue (``revenue_from_report``, whose source id is
``<owner>:<period>``), or the pipeline of bookings. Nothing here writes, and the
attestation is read as stored: canonical bytes are unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .facts import RevenueFigure, SourceRef, WorkforceFacts
from .results import NotCalculable

WORKFORCE_DOMAIN = "workforce_recruiting"
REVENUE_DOMAINS = {"recognized": "order_to_cash", "bookings": "sales_pipeline"}
"""The domain whose component must produce each revenue basis."""
ATTESTATION = "OrganizationJobAttestation of the job checkpoint (#496)"


@dataclass(frozen=True, slots=True)
class OrganizationBinding:
    """The admitted organization one component job writes for; ``organization_id`` is the owner."""

    job_id: str
    domain: str
    component_id: str
    organization_id: str
    definition_fingerprint: str
    config_epoch: int
    provenance: str = ATTESTATION

    def __post_init__(self) -> None:
        for name in ("job_id", "domain", "component_id", "organization_id",
                     "definition_fingerprint", "provenance"):
            if not getattr(self, name):
                raise ValueError(f"an organization binding names its {name}")

    @property
    def admission(self) -> tuple[str, str, int]:
        return self.organization_id, self.definition_fingerprint, self.config_epoch


@dataclass(frozen=True, slots=True)
class OwnershipFacts:
    """The bindings of the revenue and workforce jobs; ``None``: the job is not composed.

    Only ``ownership`` seals them; unsealed facts are never taken as an owner.
    """

    revenue_job_id: str
    workforce_job_id: str
    revenue: OrganizationBinding | None = None
    workforce: OrganizationBinding | None = None
    sealed: bool = field(default=False, init=False, repr=False, compare=False)


def organization_binding(persistence: Any, job_id: str) -> OrganizationBinding | None:
    state = persistence.job_state(job_id)
    attestation = None if state is None else state.organization_attestation
    if attestation is None:
        return None
    return OrganizationBinding(attestation.owner_id, attestation.domain_name,
                               attestation.component_id, attestation.organization_id,
                               attestation.definition_fingerprint, attestation.config_epoch)


def ownership(persistence: Any, *, revenue_job_id: str, workforce_job_id: str) -> OwnershipFacts:
    facts = OwnershipFacts(revenue_job_id, workforce_job_id,
                           organization_binding(persistence, revenue_job_id),
                           organization_binding(persistence, workforce_job_id))
    object.__setattr__(facts, "sealed", True)
    return facts


def _source_owner(ref: SourceRef) -> str:
    """The job that owns a revenue source: ``<owner>:<period>`` for the accounting report."""
    return ref.source_id.rsplit(":", 1)[0] if ref.domain == "accounting" else ref.source_id


def _bound(binding: OrganizationBinding | None, job_id: str, domain: str) -> OrganizationBinding:
    if binding is None:
        raise NotCalculable(f"job {job_id!r} is not a component of an admitted organization: "
                            "no composition binds revenue and workforce to one owner")
    if binding.job_id != job_id or binding.domain != domain:
        raise NotCalculable(f"job {job_id!r} is bound as {binding.domain!r} job "
                            f"{binding.job_id!r}, not as the {domain} source")
    return binding


def shared_owner(facts: OwnershipFacts, revenue: RevenueFigure,
                 workforce: WorkforceFacts) -> OrganizationBinding:
    """The workforce binding when both sources belong to one admitted organization."""
    if not facts.sealed:
        raise NotCalculable("ownership facts were not read from a store by ownership(): "
                            "an owner is never taken from facts built by hand")
    read = {"revenue": (_source_owner(revenue.source), facts.revenue_job_id),
            "workforce": (workforce.source.source_id, facts.workforce_job_id)}
    for side, (source, job_id) in read.items():
        if source != job_id:
            raise NotCalculable(f"the {side} source is {source!r}, but the owner binding is "
                                f"of job {job_id!r}")
    seller = _bound(facts.revenue, facts.revenue_job_id, REVENUE_DOMAINS[revenue.basis])
    people = _bound(facts.workforce, facts.workforce_job_id, WORKFORCE_DOMAIN)
    if seller.admission != people.admission:
        raise NotCalculable(f"revenue and workforce have different owners: {seller.admission} "
                            f"and {people.admission} (organization, definition, epoch)")
    return people
