"""Persistence and unit-of-work wrappers report their inner object's capabilities (#978).

A wrapper that delegates through ``__getattr__`` must neither claim a capability the
inner object lacks nor hide one it has. ``sose.core.capability.supports`` is the check
every caller uses; ``isinstance`` against a ``runtime_checkable`` protocol cannot see
``__getattr__`` (it looks attributes up statically) and is pinned here as the reason.
Wrappers that implement ``entity_reads`` themselves (``DomainPersistence``, ``job_persistence``,
``TransactionEntityReads``) are the declared exception: they add that one capability.
"""

from __future__ import annotations

import pytest

from sose.composition.o2c_postings import O2CPostingPersistence
from sose.core.attestation_chain import AttributeAttestingPersistence
from sose.core.capability import supports
from sose.core.entity_reads import TransactionEntityReads
from sose.domain.storage import DomainPersistence
from sose.jobs.domain_access import job_persistence
from sose.persistence import base
from sose.persistence.ownership import FencedEnginePersistence
from sose.persistence.registry import builtin_persistence_registry
from tests.support.core_only_persistence import CoreOnlyPersistence

PERSISTENCE_SIDE = (base.PostingLedgerReads, base.OccupancyHistoryReads, base.EntityReads, base.EventLogReads,
                    base.ReadSnapshot, base.OwnerEventCount)
UOW_SIDE = (base.PostingLedgerUnitOfWork, base.OccupancyHistoryUnitOfWork,
            base.SharedEntityReads, base.ScheduledSequenceQuery,
            base.BatchCommandExistence)


class _Lease:
    epoch = 1


def _wrappers():
    return {
        "attribute_attesting": lambda p: AttributeAttestingPersistence(
            p, authority=None, owner_id="o"),
        "domain": lambda p: DomainPersistence(p, warehouse=object()),
        "fenced": lambda p: FencedEnginePersistence(p, _Lease()),
        "o2c_postings": lambda p: O2CPostingPersistence(
            p, chart=None, period_source=lambda uow, entity: "p"),
        "job_persistence": job_persistence,
        "transaction_entity_reads": TransactionEntityReads,
    }


# Wrappers that implement entity_reads themselves.
ADDS_ENTITY_READS = {"domain", "job_persistence", "transaction_entity_reads"}
# Wrappers whose transaction() yields a wrapped unit of work.
UOW_WRAPPERS = {"attribute_attesting", "domain"}


def _stores(tmp_path):
    registry = builtin_persistence_registry()
    stores = {name: registry.create(name, base_dir=tmp_path / name)
              for name in ("memory", "sqlite", "sqlite_incremental", "jsonl")}
    stores["core_only"] = CoreOnlyPersistence()
    return stores


def _expected(name: str, protocol: type, inner: object) -> bool:
    if protocol is base.EntityReads and name in ADDS_ENTITY_READS:
        return True
    return supports(inner, protocol)


@pytest.mark.parametrize("wrapper", sorted(_wrappers()))
def test_a_wrapped_persistence_reports_its_inner_capabilities(wrapper, tmp_path) -> None:
    wrap = _wrappers()[wrapper]
    for store_name, inner in _stores(tmp_path).items():
        wrapped = wrap(inner)
        for protocol in PERSISTENCE_SIDE:
            assert supports(wrapped, protocol) == _expected(wrapper, protocol, inner), (
                store_name, protocol.__name__)
        getattr(inner, "close", lambda: None)()


@pytest.mark.parametrize("wrapper", sorted(UOW_WRAPPERS))
def test_a_wrapped_unit_of_work_reports_its_inner_capabilities(wrapper, tmp_path) -> None:
    wrap = _wrappers()[wrapper]
    for store_name, inner in _stores(tmp_path).items():
        with inner.transaction() as raw:
            raw_caps = {protocol: supports(raw, protocol) for protocol in UOW_SIDE}
        with wrap(inner).transaction() as uow:
            assert type(uow) is not type(raw)  # really wrapped
            for protocol in UOW_SIDE:
                assert supports(uow, protocol) == raw_caps[protocol], (
                    store_name, protocol.__name__)
        getattr(inner, "close", lambda: None)()


def test_isinstance_cannot_see_delegation_which_is_why_callers_use_supports(tmp_path) -> None:
    inner = builtin_persistence_registry().create("memory", base_dir=tmp_path)
    with AttributeAttestingPersistence(inner, authority=None, owner_id="o").transaction() as uow:
        assert supports(uow, base.OccupancyHistoryUnitOfWork)
        assert not isinstance(uow, base.OccupancyHistoryUnitOfWork)
