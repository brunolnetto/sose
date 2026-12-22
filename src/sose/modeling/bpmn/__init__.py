"""Static reading of BPMN-SOSE profile files (ADR-0020, #922).

Not a BPMN engine: no file is executed, interpreted at runtime or turned into a
handler, capability, entity or StateChart.
"""

from sose.modeling.bpmn.admission import INVALID, ValidationResult, validate_collaboration
from sose.modeling.bpmn.diagnostics import (
    CODES,
    CONTRACT_MISMATCH,
    ERROR,
    INCOMPLETE_EVIDENCE,
    INVALID_BPMN,
    NOT_ADMITTED,
    OWNERSHIP_VIOLATION,
    SEVERITIES,
    UNRESOLVED_COMPONENT,
    UNRESOLVED_CONTRACT,
    UNSUPPORTED_CONSTRUCT,
    VALID,
    WARNING,
    Diagnostic,
)
from sose.modeling.bpmn.parser import ParseResult, parse_collaboration

__all__ = [
    "CODES",
    "CONTRACT_MISMATCH",
    "ERROR",
    "INCOMPLETE_EVIDENCE",
    "INVALID",
    "INVALID_BPMN",
    "NOT_ADMITTED",
    "OWNERSHIP_VIOLATION",
    "SEVERITIES",
    "UNRESOLVED_COMPONENT",
    "UNRESOLVED_CONTRACT",
    "UNSUPPORTED_CONSTRUCT",
    "VALID",
    "WARNING",
    "Diagnostic",
    "ParseResult",
    "ValidationResult",
    "parse_collaboration",
    "validate_collaboration",
]
