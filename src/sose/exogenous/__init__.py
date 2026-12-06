"""Exogenous input series contract v1 (#710).

Typed, versioned series of values SOSE does not simulate (market size,
competitor share, wallet size, search volume, KPI targets, external forecasts,
other configured values), with unit, calendar period, dimensions and
provenance; their temporal binding; results that combine them with SOSE
measures, labelled ``input_dependent``; a durable registry of immutable
versions; and the ``sose.exogenous_inputs`` consumer document that accompanies
a canonical export. Normative text: ``docs/architecture/exogenous-input-contract.md``.
Nothing in the runtime calls this package unless a caller opts in.
"""

from .contract import (
    CONTRACT,
    CONTRACT_VERSION,
    DATA_ORIGIN,
    DERIVABILITY,
    GROUND_TRUTH,
    KIND_RULES,
    RATIO,
    STATEMENT,
    Dimension,
    InputSeries,
    MissingPolicy,
    Point,
    Provenance,
    SeriesKind,
    Unit,
    series_id,
)
from .derive import (
    InputDependentResult,
    InputRef,
    Operand,
    Operation,
    ResultStatus,
    bind,
    bind_at,
    check_same_basis,
    difference,
    ratio,
    sose_measure,
)
from .document import (
    DOCUMENT_CONTRACT,
    DOCUMENT_VERSION,
    ExportLink,
    build_document,
    check_document,
    link_export,
    to_json,
)
from .errors import ExogenousConflictError, ExogenousInputError, IncompatibleInputError
from .periods import Granularity, ordinal, period_of, span
from .registry import (
    SERIES_TYPE,
    get,
    latest,
    record,
    register_exogenous_types,
    version_id,
    versions,
)

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "DATA_ORIGIN",
    "DERIVABILITY",
    "DOCUMENT_CONTRACT",
    "DOCUMENT_VERSION",
    "GROUND_TRUTH",
    "KIND_RULES",
    "RATIO",
    "SERIES_TYPE",
    "STATEMENT",
    "Dimension",
    "ExogenousConflictError",
    "ExogenousInputError",
    "ExportLink",
    "Granularity",
    "IncompatibleInputError",
    "InputDependentResult",
    "InputRef",
    "InputSeries",
    "MissingPolicy",
    "Operand",
    "Operation",
    "Point",
    "Provenance",
    "ResultStatus",
    "SeriesKind",
    "Unit",
    "bind",
    "bind_at",
    "build_document",
    "check_document",
    "check_same_basis",
    "difference",
    "get",
    "latest",
    "link_export",
    "ordinal",
    "period_of",
    "ratio",
    "record",
    "register_exogenous_types",
    "series_id",
    "sose_measure",
    "span",
    "to_json",
    "version_id",
    "versions",
]
