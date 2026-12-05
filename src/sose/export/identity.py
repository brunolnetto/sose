"""Logical identities of the canonical export (contract section 4).

Every identity is a ``deterministic_id`` over logical parts only: store
namespace, job, domain, dataset name, schema major and cut. Never event-log
offsets, flush timing, attempts, sink names, file paths or wall-clock time.
"""

from __future__ import annotations

from sose.core.identity import deterministic_id

DEFAULT_STORE_NAMESPACE = "sose"


def store_namespace(persistence: object) -> str:
    """The logical namespace of a store: its ``namespace``, else ``"sose"``.

    PostgreSQL stores carry an explicit namespace. Other stores use the default,
    so exports from two such stores holding the same job and domain must be
    given distinct namespaces by the caller (contract decision 3).
    """
    namespace = getattr(persistence, "namespace", DEFAULT_STORE_NAMESPACE)
    if not isinstance(namespace, str) or not namespace:
        raise ValueError("store namespace must be a non-empty string")
    return namespace


def run_id(namespace: str, job_id: str, domain_name: str) -> str:
    return deterministic_id("sose.export.run", namespace, job_id, domain_name)


def export_id(run: str, contract_major: int, next_tick: int) -> str:
    return deterministic_id("sose.export", run, contract_major, next_tick)


def dataset_id(run: str, name: str, schema_major: int) -> str:
    return deterministic_id("sose.export.dataset", run, name, schema_major)


def batch_id(dataset: str, next_tick: int) -> str:
    return deterministic_id("sose.export.batch", dataset, next_tick)
