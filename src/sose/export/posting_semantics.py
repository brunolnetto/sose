"""Semantic bindings of the ``posting_entry`` dataset kind (#1033, ADR-0017, ADR-0023).

Plain data, which ``semantics.py`` turns into its registry entry. One row is one
line of one committed posting entry: the account, the side and the amount, with
the entry's chart, rule and owner-qualified source effect repeated on each line.
Every value is copied from the stored entry or recomputed by its declared
identity recipe, so every binding is ``exact``. Nothing here nets, sums or names
a metric: balances, statements and metrics are downstream (ADR-0023).
"""

from __future__ import annotations

DESCRIBES = "posting_line"
GRAIN = ("one row per line of each committed posting entry (ADR-0017) whose source effect "
         "the run's owner wrote; a reversal is its own entry with its own rows, never netted")
ABSENT_WHEN = ("the run's owner has no committed posting entry, or the store lacks the "
               "posting_ledger capability")

# Each money column: the columns of the same row that hold its currency code and
# its minor-unit exponent.
MONEY_COLUMNS = {"amount_minor": ("currency", "currency_exponent")}

_ENTRY = "the posting entry"
_SOURCE = "the source effect of the entry"

# Column name: (semantic id, value kind, meaning). The run_id and batch_id
# columns carry the semantics every kind shares.
COLUMNS: dict[str, tuple[str, str, str]] = {
    "entry_id": ("sose.posting.entry_id", "identifier",
                 (f"Idempotency key of {_ENTRY}: contract major, chart, chart major and the "
                  "source effect identity.")),
    "line": ("sose.posting.line", "ordinal", f"Number of the line within {_ENTRY}, from 1."),
    "posting_id": ("sose.posting.posting_id", "identifier",
                   "Deterministic identity of the line: its entry and line number."),
    "chart_id": ("sose.posting.chart_id", "identifier",
                 "Chart of accounts the entry was posted under."),
    "chart_version": ("sose.posting.chart_version", "category",
                      ("MAJOR.MINOR version of the chart when the entry was first recorded; "
                       "provenance, not identity.")),
    "rule_id": ("sose.posting.rule_id", "identifier",
                "Posting rule of the chart that mapped the source event."),
    "content_hash": ("sose.posting.content_hash", "identifier",
                     ("sha256 of the entry's content without chart_version; the same entry_id "
                      "with another hash is a conflict, never a second entry.")),
    "account": ("sose.posting.account", "category",
                "Key of the chart account the line posts to."),
    "side": ("sose.posting.side", "category", "'debit' or 'credit'."),
    "amount_minor": ("sose.posting.amount_minor", "money_minor",
                     ("Amount of the line in integer minor units of currency, always positive; "
                      "the side gives its direction. The value in currency units is "
                      "amount_minor / 10 ** currency_exponent of the same row.")),
    "currency": ("sose.posting.currency", "category",
                 "ISO 4217 code of the amount, declared in the chart."),
    "currency_exponent": ("sose.posting.currency_exponent", "count",
                          ("Minor-unit exponent of currency, as the chart of accounts of the "
                           "entry declares it; it is not assumed from ISO 4217.")),
    "owner_id": ("sose.run.owner_id", "identifier",
                 f"Owner of {_SOURCE}: the run's job."),
    "component_id": ("sose.posting.component_id", "identifier",
                     f"Organization component of {_SOURCE}."),
    "domain": ("sose.posting.source_domain", "category",
               f"Domain that recorded {_SOURCE}."),
    "entity_type": ("sose.posting.source_entity_type", "category",
                    f"Entity type of {_SOURCE}."),
    "entity_id": ("sose.entity.id", "identifier", f"Entity of {_SOURCE}."),
    "event": ("sose.posting.source_event", "category",
              f"StateChart event of {_SOURCE}, as the domain names it."),
    "source_event_id": ("sose.posting.source_event_id", "identifier",
                        ("Deterministic identity of the command or event that caused the "
                         "effect; retries of the same fact reuse it.")),
    "effect_id": ("sose.posting.effect_id", "identifier",
                  f"Deterministic identity of {_SOURCE}."),
    "occurred_at": ("sose.posting.occurred_at", "timestamp",
                    f"Logical time of {_SOURCE}."),
    "period": ("sose.posting.period", "category",
               ("Accounting period YYYY-MM the source assigned (the Record to Report period "
                "label), never inferred from a clock.")),
    "value_status": ("sose.posting.value_status", "category",
                     ("'observed' or 'assumed'; an assumed amount is never added to observed "
                      "amounts.")),
}
