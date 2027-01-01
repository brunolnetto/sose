"""The referential check of an organization export, over the exported files alone (#1029, #1078).

It reads the ``entity.<type>`` datasets of every partition of the export and runs
the checks an organization collects from its declaration
(:func:`~sose.examples.organization_run.admission.admit`): the references and
rules of each job's domain, and those of each boundary's contract.

- a :class:`Reference` says that an id column names a row of its target dataset
  in the same export;
- a rule is a function of a :class:`Check`: it states facts that must hold
  (:meth:`Check.expect`), facts that may wait for the tick after the cut
  (:meth:`Check.expect_or_wait`, within the cut's :class:`LastTick`) and facts
  the run keeps on purpose, counted by name and never failures
  (:meth:`Check.limitation`).

Any failure is a dangling reference: :func:`check_references` reports it and the
export gets no manifest.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sose.export import ExportContractError, parse_manifest
from sose.sinks.canonical_export.writer import MANIFEST

__all__ = ["Check", "DanglingReferenceError", "LastTick", "Reference", "Rule", "check_references",
           "load_entities"]

Rows = Mapping[str, list[dict]]


class DanglingReferenceError(ExportContractError):
    """A cross-domain reference of the export does not resolve within it."""


@dataclass(frozen=True, slots=True)
class Reference:
    """``child.column`` names an ``entity_id`` of ``parent``; null only when ``nullable``.

    With ``many`` the column is a list, and each of its ids names a row of ``parent``.
    ``also`` lists ``(entity_type, column)`` pairs whose values the id may name instead.
    """

    child: str
    column: str
    parent: str
    nullable: bool = False
    many: bool = False
    also: tuple[tuple[str, str], ...] = ()

    @property
    def name(self) -> str:
        return f"{self.child}.{self.column}"


@dataclass(frozen=True, slots=True)
class LastTick:
    """The cut's last tick, ``(start, cut]``: the only facts that may wait for the next tick."""

    start: datetime
    cut: datetime

    def holds(self, instant: str | None) -> bool:
        return instant is not None and self.start < datetime.fromisoformat(instant) <= self.cut


def load_entities(partitions: Iterable[Path | str]) -> dict[str, list[dict]]:
    """The rows of every ``entity.<type>`` dataset of the partitions, by entity type."""
    rows: dict[str, list[dict]] = {}
    for directory in map(Path, partitions):
        manifest = parse_manifest(json.loads((directory / MANIFEST).read_text(encoding="utf-8")))
        for entry in manifest.datasets:
            if entry.schema.kind == "entity":
                lines = (directory / entry.path).read_text(encoding="utf-8").splitlines()
                rows.setdefault(entry.schema.entity_type, []).extend(json.loads(line) for line in lines)
    return rows


class Check:
    """The rows of one export, the failures of each rule by name, and the counted facts."""

    def __init__(self, rows: Rows, last_tick: LastTick | None) -> None:
        self.rows, self.last_tick = rows, last_tick
        self.waiting: dict[str, list[str]] = {}
        self.checked: dict[str, int] = defaultdict(int)
        self.failures: dict[str, list[str]] = defaultdict(list)
        self.limitations: dict[str, dict] = {}
        self._index: dict[str, dict[str, dict]] = {}

    def ids(self, entity_type: str) -> dict[str, dict]:
        """The rows of ``entity_type`` by ``entity_id``."""
        if entity_type not in self._index:
            self._index[entity_type] = {row["entity_id"]: row for row in self.rows.get(entity_type, ())}
        return self._index[entity_type]

    def values(self, entity_type: str, column: str) -> set:
        """Every value of ``column`` in the rows of ``entity_type``."""
        return {row[column] for row in self.rows.get(entity_type, ())}

    def ids_where(self, entity_type: str, holds: Callable[[dict], bool]) -> list[str]:
        """The sorted ids of the rows of ``entity_type`` for which ``holds``."""
        return sorted(row["entity_id"] for row in self.rows.get(entity_type, ()) if holds(row))

    def expect(self, rule: str, subject: str, holds: bool) -> None:
        """Count ``subject`` under ``rule``; a failure unless ``holds``."""
        self.checked[rule] += 1
        if not holds:
            self.failures[rule].append(subject)

    def may_wait(self, fact: str) -> None:
        """Report ``fact`` (facts of the last tick that wait for the next one), even when none waits."""
        self.waiting.setdefault(fact, [])

    def expect_or_wait(self, rule: str, fact: str, row: dict, holds: bool, instant: str | None) -> None:
        """``rule`` holds for ``row``, or its fact happened in the last tick and waits for the next one."""
        self.may_wait(fact)
        if not holds and self.last_tick is not None and self.last_tick.holds(instant):
            self.waiting[fact].append(row["entity_id"])
            return
        self.expect(rule, row["entity_id"], holds)

    def limitation(self, name: str, ids: list[str], *, issue: int | None = None) -> None:
        """A fact the run keeps on purpose: counted by name, never a failure."""
        self.limitations[name] = {**({"issue": issue} if issue is not None else {}),
                                  "count": len(ids), "ids": ids}

    def references(self, references: Iterable[Reference]) -> None:
        """Every id of each reference names a row of its parent (or of its ``also`` columns)."""
        for reference in references:
            parents = set(self.ids(reference.parent))
            for entity_type, column in reference.also:
                parents |= self.values(entity_type, column)
            for row in self.rows.get(reference.child, ()):
                value = row.get(reference.column)
                if value is None and reference.nullable:
                    continue
                for item in (value if reference.many else (value,)):
                    self.expect(reference.name, row["entity_id"], item in parents)

    def known_limitations(self) -> dict[str, dict]:
        window = None if self.last_tick is None else [self.last_tick.start.isoformat(), self.last_tick.cut.isoformat()]
        report = dict(self.limitations)
        for fact, ids in self.waiting.items():
            report[fact] = {"count": len(ids), "ids": sorted(ids), "window": window}
        return report


Rule = Callable[[Check], None]


def check_references(rows: Rows, *, references: Iterable[Reference], rules: Iterable[Rule] = (),
                     last_tick: LastTick | None = None, strict: bool = True) -> dict:
    """The report of every reference and rule over ``rows`` (entity type -> exported rows).

    ``last_tick`` is the cut's last tick: a fact in it may not have reached its
    consumer yet; without it, none may. With ``strict``, raise
    :class:`DanglingReferenceError` when a rule fails.
    """
    check = Check(rows, last_tick)
    check.references(references)
    for rule in rules:
        rule(check)
    dangling = sum(len(ids) for ids in check.failures.values())
    report = {
        "rules": {rule: {"checked": count, "dangling": sorted(check.failures.get(rule, ()))}
                  for rule, count in sorted(check.checked.items())},
        "checked": sum(check.checked.values()), "dangling": dangling,
        "known_limitations": check.known_limitations(),
    }
    if strict and dangling:
        failed = sorted(rule for rule in check.failures)
        raise DanglingReferenceError(f"{dangling} cross-domain references do not resolve: {', '.join(failed)}")
    return report
