"""Structured diagnostics of the BPMN-SOSE conformance checks (#914, #922).

A diagnostic names its code, severity, the BPMN element it is about (``""`` for the
document itself), why, and the document section of the rule it applies. A report holds
every finding, deduplicated and in a deterministic order: unlike
``validate_organization_admission``, which raises on its first refusal, nothing here
stops at the first problem.

The epic #914 defines nine outcomes. ``VALID`` is the overall verdict that only the
registry-backed validator (#923) may give; the other eight are diagnostic codes. The
parser (#922) emits only ``INVALID_BPMN`` and ``UNSUPPORTED_CONSTRUCT``, the two that need
no SOSE registry.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

VALID = "VALID"
INVALID_BPMN = "INVALID_BPMN"
UNSUPPORTED_CONSTRUCT = "UNSUPPORTED_CONSTRUCT"
UNRESOLVED_COMPONENT = "UNRESOLVED_COMPONENT"
UNRESOLVED_CONTRACT = "UNRESOLVED_CONTRACT"
CONTRACT_MISMATCH = "CONTRACT_MISMATCH"
OWNERSHIP_VIOLATION = "OWNERSHIP_VIOLATION"
NOT_ADMITTED = "NOT_ADMITTED"
INCOMPLETE_EVIDENCE = "INCOMPLETE_EVIDENCE"
CODES = (
    INVALID_BPMN,
    UNSUPPORTED_CONSTRUCT,
    UNRESOLVED_COMPONENT,
    UNRESOLVED_CONTRACT,
    CONTRACT_MISMATCH,
    OWNERSHIP_VIOLATION,
    NOT_ADMITTED,
    INCOMPLETE_EVIDENCE,
)

ERROR = "error"
# Reserved for findings that do not make a file non-conforming, such as an ignored
# vendor extension or, under ADR-0011, a deprecated entry.
WARNING = "warning"
SEVERITIES = (ERROR, WARNING)

PROFILE_RULES = "docs/architecture/bpmn-sose-modeling-profile-v1.md §2"
EXTENSION_RULES = "docs/architecture/bpmn-sose-extension-v1.md §2"
IDENTITY_RULES = "docs/architecture/bpmn-sose-extension-v1.md §3"
PROFILE_LIMITS = "docs/architecture/bpmn-sose-extension-v1.md §4.2"
VERSION_RULES = "docs/architecture/bpmn-sose-extension-v1.md §5"
PARSING_RULES = "docs/architecture/bpmn-tooling-and-parsing-audit.md §5"
PARTICIPANT_RULES = "docs/architecture/bpmn-sose-mapping-contract-v1.md §1"
FLOW_RULES = "docs/architecture/bpmn-sose-mapping-contract-v1.md §2"
ALIAS_RULES = "docs/architecture/bpmn-sose-mapping-contract-v1.md §3 (E1)"
EVIDENCE_RULES = "docs/architecture/bpmn-sose-extension-v1.md §2.1"
TOPOLOGY_RULES = "docs/architecture/bpmn-sose-mapping-contract-v1.md §2 (M7, M8)"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One finding of ``code`` about ``element_id``, citing the rule at ``evidence_ref``."""

    code: str
    severity: str
    element_id: str
    message: str
    evidence_ref: str

    def __post_init__(self) -> None:
        if self.code not in CODES:
            raise ValueError(f"unknown diagnostic code: {self.code}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown diagnostic severity: {self.severity}")

    def key(self) -> tuple[str, ...]:
        """The deterministic report order: element, then code, then the rest."""
        return (self.element_id, self.code, self.severity, self.message, self.evidence_ref)

    def __str__(self) -> str:
        return f"{self.severity} {self.code} {self.element_id or '<document>'}: {self.message}"


def report(diagnostics: Iterable[Diagnostic]) -> tuple[Diagnostic, ...]:
    return tuple(sorted(set(diagnostics), key=Diagnostic.key))


def has_errors(diagnostics: Iterable[Diagnostic]) -> bool:
    return any(d.severity == ERROR for d in diagnostics)


def invalid(element_id: str, message: str, evidence_ref: str) -> Diagnostic:
    return Diagnostic(INVALID_BPMN, ERROR, element_id, message, evidence_ref)


def unsupported(
    element_id: str, message: str, evidence_ref: str, severity: str = ERROR
) -> Diagnostic:
    return Diagnostic(UNSUPPORTED_CONSTRUCT, severity, element_id, message, evidence_ref)


def finding(
    code: str, element_id: str, message: str, evidence_ref: str, severity: str = ERROR
) -> Diagnostic:
    return Diagnostic(code, severity, element_id, message, evidence_ref)
