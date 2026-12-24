"""The persistence a job hands to domain code (#494, #978)."""

from __future__ import annotations

from sose.core.attestation_chain import AttributeAttestingPersistence
from sose.core.entity_reads import entity_reads_of
from sose.domain.storage import DomainPersistence


def job_persistence(persistence):
    """The job's persistence: unchanged, or with a core-only fallback for
    ``entity_reads`` that domain code relies on (ADR-0022)."""
    return entity_reads_of(persistence)


def domain_persistence(persistence, domain_warehouse, transition_authority, job_id):
    """The persistence handed to domain code; under an authority it attests
    attribute-only saves too (#494)."""
    if transition_authority is not None:
        return AttributeAttestingPersistence(
            persistence, authority=transition_authority, owner_id=job_id,
        )
    if domain_warehouse is not None:
        return DomainPersistence(persistence, domain_warehouse)
    return persistence
