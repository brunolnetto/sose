"""Data fault injection on a copy of the canonical export (ADR-0015, TRD-0009, #707).

A versioned ``FaultProfile`` says which known defects to inject into a copy of
one exported dataset; ``apply_faults`` returns the faulted copy and a ledger of
every injected fault; ``measure`` and ``expected_counts`` give the data-quality
counts from the rows and from the ledger, and ``detect`` and ``expected_findings``
locate each defect. Nothing here reads persistence,
changes canonical files or runs inside a simulation.
"""

from .detect import Finding, detect, expected_findings
from .inject import (
    LEDGER,
    LEDGER_VERSION,
    FaultRecord,
    FaultResult,
    apply_faults,
    ledger_header,
    ledger_rows,
)
from .profile import (
    FAULTS,
    PROFILE,
    PROFILE_VERSION,
    VARIANTS,
    ColumnConstraint,
    FaultProfile,
    FaultProfileError,
    FaultRule,
    parse_profile,
)
from .score import (
    DENOMINATORS,
    DETECTS,
    METRICS,
    QualityCounts,
    Ratio,
    expected_counts,
    measure,
)

__all__ = [
    "DENOMINATORS",
    "DETECTS",
    "FAULTS",
    "LEDGER",
    "LEDGER_VERSION",
    "METRICS",
    "PROFILE",
    "PROFILE_VERSION",
    "VARIANTS",
    "ColumnConstraint",
    "FaultProfile",
    "FaultProfileError",
    "FaultRecord",
    "FaultResult",
    "FaultRule",
    "Finding",
    "QualityCounts",
    "Ratio",
    "apply_faults",
    "detect",
    "expected_counts",
    "expected_findings",
    "ledger_header",
    "ledger_rows",
    "measure",
    "parse_profile",
]
