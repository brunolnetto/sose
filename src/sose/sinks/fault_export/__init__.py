"""Faulted copies of a published canonical export (#707 PR 2, ADR-0015, TRD-0009).

``inject_partition`` reads one published export partition, applies a fault
profile to a copy of every dataset and publishes the copy, its fault ledger and
its measured data-quality counts under ``<root>/sose_faults/v1/``, idempotently.
The canonical partition and operational persistence are never written.
"""

from .build import DOCUMENT, DOCUMENT_VERSION, MARKER, FaultDetectionError, build_faults
from .command import load_profile
from .publish import (
    FaultConflictError,
    FaultIsolationError,
    FaultPublishResult,
    fault_partition,
    inject_partition,
    publish_faults,
    tree_digest,
)

__all__ = [
    "DOCUMENT",
    "DOCUMENT_VERSION",
    "MARKER",
    "FaultConflictError",
    "FaultDetectionError",
    "FaultIsolationError",
    "FaultPublishResult",
    "build_faults",
    "fault_partition",
    "inject_partition",
    "load_profile",
    "publish_faults",
    "tree_digest",
]
