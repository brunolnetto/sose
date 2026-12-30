"""``posting_entry`` dataset of one run (#1033; ADR-0017, ADR-0023; contract 1.3).

One row per line of each committed posting entry of the run, copied from the
``posting_ledger`` store. Each ``PostingRecord`` is decoded and re-validated by its
own ``entry()`` (balanced, identity recomputes, content hash agrees) before a row is
written, so this module needs no import of ``sose.accounting`` (ADR-0021).

Rules (issue #1033):

- an entry belongs to the run only by owner-qualified evidence: its source
  effect's ``owner_id`` is the job's. A source effect whose ``source_event_id``
  names an event that another owner wrote cannot be attributed and is refused;
- a reversal (a refund, a reversing rule) is its own entry, so it has its own
  rows; nothing is netted, summed or balanced here;
- money is the line's integer ``amount_minor`` with the entry's ``currency`` and
  ``currency_exponent``, read from the chart of the entry (``ExportSource.charts``),
  never assumed from ISO 4217. A run with an entry whose chart (same id and major)
  is not given, or does not declare the currency, is refused;
- the dataset exists only when the run has an entry: a run without postings, or
  a store without the capability, exports exactly what it exported before.
"""

from __future__ import annotations

from collections.abc import Iterator

from sose.core.capability import supports
from sose.export import Column, DatasetSchema, ExportContractError
from sose.persistence.base import PostingLedgerReads

from .attributes import export_value
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource

KIND = "posting_entry"
SOURCE = "accounting.posting_entry"
LINE_SOURCE = "accounting.posting_entry.lines"
EFFECT_SOURCE = "accounting.posting_entry.source"


def _column(name: str, column_type: str = "string", *, source: str = SOURCE,
            role: str = "authoritative", derivation: str | None = None) -> Column:
    return Column(name=name, type=column_type, nullable=False, role=role, source=source,
                  derivation=derivation)


COLUMNS = (
    RUN_ID,
    _column("entry_id", role="identity"),
    _column("line", "integer", source=LINE_SOURCE, role="identity"),
    _column("posting_id", role="derived",
            derivation="deterministic_id('accounting-posting', entry_id, line)"),
    _column("chart_id"),
    _column("chart_version"),
    _column("rule_id"),
    _column("content_hash"),
    _column("account", source=LINE_SOURCE),
    _column("side", source=LINE_SOURCE),
    _column("amount_minor", "integer", source=LINE_SOURCE),
    _column("currency", source=EFFECT_SOURCE),
    _column("currency_exponent", "integer", source="accounting.chart.currencies"),
    _column("owner_id", source=EFFECT_SOURCE),
    _column("component_id", source=EFFECT_SOURCE),
    _column("domain", source=EFFECT_SOURCE),
    _column("entity_type", source=EFFECT_SOURCE),
    _column("entity_id", source=EFFECT_SOURCE),
    _column("event", source=EFFECT_SOURCE),
    _column("source_event_id", source=EFFECT_SOURCE),
    _column("effect_id", source=EFFECT_SOURCE, role="derived",
            derivation="deterministic_id('accounting-source-effect', owner_id, component_id, "
                       "domain, entity_type, entity_id, event, source_event_id)"),
    _column("occurred_at", "timestamp", source=EFFECT_SOURCE),
    _column("period", source=EFFECT_SOURCE),
    _column("value_status", source=EFFECT_SOURCE),
    BATCH_ID,
)
_PRODUCED = frozenset({RUN_ID.name, BATCH_ID.name})


def _exponents(charts) -> dict[tuple[str, int], dict[str, int]]:
    exponents: dict[tuple[str, int], dict[str, int]] = {}
    for chart in charts:
        known = exponents.setdefault((chart.chart_id, chart.major), dict(chart.currencies))
        if any(known.get(code, value) != value for code, value in chart.currencies.items()):
            raise ExportContractError(
                f"charts {chart.chart_id} {chart.major}.x disagree on a currency exponent")
        known.update(chart.currencies)
    return exponents


def _exponent(exponents, entry) -> int:
    currencies = exponents.get((entry.chart_id, entry.chart_major))
    if currencies is None or entry.source.currency not in currencies:
        raise ExportContractError(
            f"posting entry {entry.entry_id} needs chart {entry.chart_id} "
            f"{entry.chart_major}.x with currency {entry.source.currency}: pass it in charts")
    return currencies[entry.source.currency]


def _entry_values(record, entry, exponent: int) -> dict[str, object]:
    source = entry.source
    return {"entry_id": entry.entry_id, "chart_id": entry.chart_id,
            "chart_version": entry.chart_version, "rule_id": entry.rule_id,
            "content_hash": record.content_hash, "currency": source.currency,
            "currency_exponent": exponent,
            "owner_id": source.owner_id, "component_id": source.component_id,
            "domain": source.domain, "entity_type": source.entity_type,
            "entity_id": source.entity_id, "event": source.event,
            "source_event_id": source.source_event_id, "effect_id": source.effect_id,
            "occurred_at": source.occurred_at, "period": source.period,
            "value_status": source.value_status.value}


def _rows(record, entry, exponent: int) -> Iterator[dict[str, object]]:
    shared = _entry_values(record, entry, exponent)
    for line in entry.lines:
        values = {**shared, "line": line.line, "posting_id": entry.posting_id(line),
                  "account": line.account, "side": line.side.value,
                  "amount_minor": line.amount_minor}
        label = f"{KIND}[{entry.entry_id}:{line.line}]"
        yield {column.name: export_value(f"{label}.{column.name}", column, values[column.name])
               for column in COLUMNS if column.name not in _PRODUCED}


def _refuse_foreign_sources(events, owner_id: str, entries: list) -> None:
    """A source event another owner wrote contradicts the entry's owner: it is refused."""
    claimed = {entry.source.source_event_id: entry for entry in entries}
    for event in events:
        entry = claimed.get(event.event_id)
        if entry is not None and event.owner_id != owner_id:
            raise ExportContractError(
                f"posting entry {entry.entry_id} names source event {event.event_id} of "
                f"owner {event.owner_id!r}; it cannot be attributed to run owner {owner_id!r}")


def owner_entries(persistence, owner_id: str) -> list[tuple]:
    """``(PostingRecord, PostingEntry)`` of the owner, each re-validated, in store order."""
    if not supports(persistence, PostingLedgerReads):
        return []
    owned = [(record, entry) for record in persistence.posting_entries()
             for entry in (record.entry(),) if entry.source.owner_id == owner_id]
    if owned:
        _refuse_foreign_sources(persistence.events(), owner_id, [entry for _, entry in owned])
    return owned


def posting_entry_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """The run's posting lines; no dataset when the run has no committed entry."""
    owned = owner_entries(source.persistence, source.records.owner_id)
    if not owned:
        return
    exponents = _exponents(source.charts)
    schema = DatasetSchema(name=KIND, kind=KIND, entity_type=None, schema_version=SCHEMA_VERSION,
                           row_key=("run_id", "entry_id", "line"), columns=COLUMNS)
    yield BuiltDataset(schema, tuple(row for record, entry in owned
                                     for row in _rows(record, entry, _exponent(exponents, entry))))
