"""Diagnostics of the Fleet batch validator (#775): one finding, its verdict and flags.

A diagnostic names the rule, the subject (its type and identity) and why. Its verdict
is one of:

- ``violation``: a hard rule is broken and nothing declares it; a generator bug.
- ``unresolved``: an association the domain allows to be unknown is unknown, for
  example a transaction whose vehicle reference did not resolve. Never a violation.
- ``flagged``: a violation whose subject carries a provenance flag that an
  ``Allowance`` declares for that rule: an intentional, labelled anomaly (#776).

``classify`` turns raw findings into the ordered diagnostics of a report. It only
relabels verdicts; it never changes, drops or repairs a record.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

VIOLATION = "violation"
UNRESOLVED = "unresolved"
FLAGGED = "flagged"
VERDICTS = (VIOLATION, UNRESOLVED, FLAGGED)
EVENT = "event"
TELEMETRY = "telemetry"
# Subject key (subject_type, subject_id) -> provenance flags declared outside the record.
Provenance = Mapping[tuple[str, str], Iterable[str]]


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One finding: ``rule`` broken (or unresolved) by ``subject_type`` ``subject_id``."""

    rule: str
    subject_type: str
    subject_id: str
    detail: str
    verdict: str = VIOLATION
    flags: tuple[str, ...] = ()

    def key(self) -> tuple[str, ...]:
        """The deterministic report order: subject, then rule, then detail."""
        return (self.subject_type, self.subject_id, self.rule, self.detail, self.verdict)

    def as_row(self) -> dict[str, Any]:
        row = {name: getattr(self, name) for name in self.__slots__}
        row["flags"] = list(self.flags)
        return row

    def __str__(self) -> str:
        return f"{self.verdict} {self.rule} {self.subject_type} {self.subject_id}: {self.detail}"


@dataclass(frozen=True, slots=True)
class Allowance:
    """A subject carrying provenance flag ``flag`` may break ``rules``.

    Its diagnostics of those rules are ``flagged``, not violations. The anomaly
    profiles of #776 declare one allowance per injected anomaly kind; a flag excuses
    only the rules it names, so an injected anomaly that breaks another rule is still
    a violation.
    """

    flag: str
    rules: frozenset[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "rules", frozenset(self.rules))
        if not self.flag or not self.rules:
            raise ValueError("an allowance names a flag and at least one rule")


def classify(findings: Iterable[Diagnostic], allowances: Iterable[Allowance] = (),
             provenance: Provenance | None = None) -> tuple[Diagnostic, ...]:
    """Attach declared flags, relabel allowed violations, order deterministically."""
    allowed: dict[str, set[str]] = {}
    for allowance in allowances:
        allowed.setdefault(allowance.flag, set()).update(allowance.rules)
    declared = provenance or {}
    result = []
    for finding in findings:
        flags = tuple(sorted({*finding.flags,
                              *declared.get((finding.subject_type, finding.subject_id), ())}))
        verdict = finding.verdict
        if verdict == VIOLATION and any(finding.rule in allowed.get(flag, ()) for flag in flags):
            verdict = FLAGGED
        result.append(replace(finding, verdict=verdict, flags=flags))
    return tuple(sorted(result, key=Diagnostic.key))
