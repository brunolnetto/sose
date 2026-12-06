"""Chart of accounts and idempotent multi-domain posting contract v1 (ADR-0017).

A versioned chart maps owner-qualified domain monetary effects to balanced
double-entry postings with deterministic identities. Postings are a derived
projection with provenance to the source event; Record to Report stays the
accounting authority for journals, reconciliation and period close. Pure: nothing
here reads persistence or writes files. #740 and #741 build on these models.

Provisional public API under ADR-0011 until it is re-exported by ``sose.api``.
"""

from sose.accounting.chart import (
    CONTRACT,
    CONTRACT_VERSION,
    NORMAL_SIDE,
    Account,
    AccountingContractError,
    AccountType,
    ChartOfAccounts,
    PostingRule,
    Side,
    check_compatible,
    parse_chart,
)
from sose.accounting.effects import SourceEffect, ValueStatus, effect_id, to_minor_units
from sose.accounting.ledger import (
    AccountBalance,
    BalanceKey,
    PostingConflict,
    PostingLedger,
    RecordOutcome,
    trial_balance,
)
from sose.accounting.posting import (
    PostingEntry,
    PostingLine,
    SourceUnavailable,
    UnmappedEffect,
    entry_id,
    post,
)
from sose.accounting.reconcile import (
    EffectReconciliation,
    GroupTotal,
    ReconciliationReport,
    ReconciliationStatus,
    reconcile,
)
from sose.accounting.reference import REFERENCE_CHART

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "NORMAL_SIDE",
    "REFERENCE_CHART",
    "Account",
    "AccountBalance",
    "AccountType",
    "AccountingContractError",
    "BalanceKey",
    "ChartOfAccounts",
    "EffectReconciliation",
    "GroupTotal",
    "PostingConflict",
    "PostingEntry",
    "PostingLedger",
    "PostingLine",
    "PostingRule",
    "ReconciliationReport",
    "ReconciliationStatus",
    "RecordOutcome",
    "Side",
    "SourceEffect",
    "SourceUnavailable",
    "UnmappedEffect",
    "ValueStatus",
    "check_compatible",
    "effect_id",
    "entry_id",
    "parse_chart",
    "post",
    "reconcile",
    "to_minor_units",
    "trial_balance",
]
