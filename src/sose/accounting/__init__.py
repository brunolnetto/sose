"""Chart of accounts and idempotent multi-domain posting contract v1 (ADR-0017).

A versioned chart maps owner-qualified domain monetary effects to balanced
double-entry postings with deterministic identities. Postings are a derived
projection with provenance to the source event; Record to Report stays the
accounting authority for journals, reconciliation and period close. Pure: nothing
here reads persistence or writes files, except ``sose.accounting.durable``, which stores
entries through a SOSE persistence adapter and replays them, and
``sose.accounting.r2r``, which reads Record to Report's period state to gate new
postings, and ``read_period_states``, which reads it for publication. #740
consolidates postings into per-period statements and financial metrics
(``statements``, ``consolidate``, ``financial_metrics``, ``financial_report``);
#741 builds on the same models.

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
from sose.accounting.consolidate import (
    Consolidation,
    Issue,
    IssueKind,
    StatementKey,
    UnitStatement,
    consolidate,
)
from sose.accounting.durable import DurablePostingLedger, PostingRecord
from sose.accounting.effects import SourceEffect, ValueStatus, effect_id, to_minor_units
from sose.accounting.financial_metrics import (
    METRICS,
    Derivability,
    MetricClass,
    MetricDefinition,
    classify,
)
from sose.accounting.financial_report import (
    FigureStatus,
    FinancialReport,
    MetricValue,
    OpeningCash,
    PeriodsMoved,
    financial_report,
    read_books,
    read_period_states,
)
from sose.accounting.ledger import (
    AccountBalance,
    BalanceKey,
    PostingConflict,
    PostingLedger,
    RecordOutcome,
    check_conforms,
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
from sose.accounting.r2r import POSTABLE_PERIOD_STATES, PeriodNotPostable, R2RPeriodGate
from sose.accounting.reconcile import (
    EffectReconciliation,
    GroupTotal,
    ReconciliationReport,
    ReconciliationStatus,
    reconcile,
)
from sose.accounting.reference import REFERENCE_CHART
from sose.accounting.statements import (
    REFERENCE_STATEMENT_MAPPING,
    CashActivity,
    CashDirection,
    PnlLine,
    StatementMapping,
)

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "METRICS",
    "NORMAL_SIDE",
    "POSTABLE_PERIOD_STATES",
    "REFERENCE_CHART",
    "REFERENCE_STATEMENT_MAPPING",
    "Account",
    "AccountBalance",
    "AccountType",
    "AccountingContractError",
    "BalanceKey",
    "CashActivity",
    "CashDirection",
    "ChartOfAccounts",
    "Consolidation",
    "Derivability",
    "DurablePostingLedger",
    "EffectReconciliation",
    "FigureStatus",
    "FinancialReport",
    "GroupTotal",
    "Issue",
    "IssueKind",
    "MetricClass",
    "MetricDefinition",
    "MetricValue",
    "OpeningCash",
    "PeriodNotPostable",
    "PeriodsMoved",
    "PnlLine",
    "PostingConflict",
    "PostingEntry",
    "PostingLedger",
    "PostingLine",
    "PostingRecord",
    "PostingRule",
    "R2RPeriodGate",
    "ReconciliationReport",
    "ReconciliationStatus",
    "RecordOutcome",
    "Side",
    "SourceEffect",
    "SourceUnavailable",
    "StatementKey",
    "StatementMapping",
    "UnitStatement",
    "UnmappedEffect",
    "ValueStatus",
    "check_compatible",
    "check_conforms",
    "classify",
    "consolidate",
    "effect_id",
    "entry_id",
    "financial_report",
    "parse_chart",
    "post",
    "read_books",
    "read_period_states",
    "reconcile",
    "to_minor_units",
    "trial_balance",
]
