"""Consumer document of exogenous inputs and input-dependent results (contract section 7).

``sose.exogenous_inputs`` v1 is published next to a canonical export (ADR-0013):
it names the export it accompanies by ``export_id``, ``run_id`` and the SHA-256
of ``manifest.json``, and carries every series version and every input-dependent
result, each labelled ``input_dependent`` with its series, version and content
hash. The canonical export and its bindings document are not changed: exogenous
values are not SOSE datasets. ``check_document`` re-validates every series,
recomputes every result from its operands and rebuilds the document; equal
inputs and versions always give equal bytes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass

from sose.export import ExportContractError, parse_manifest

from .contract import (
    DATA_ORIGIN,
    DERIVABILITY,
    GROUND_TRUTH,
    STATEMENT,
    InputSeries,
    canonical_json,
    is_sha256,
)
from .derive import InputDependentResult
from .errors import ExogenousInputError

DOCUMENT_CONTRACT = "sose.exogenous_inputs"
DOCUMENT_VERSION = "1.0"


@dataclass(frozen=True)
class ExportLink:
    """The canonical export this document accompanies."""

    export_id: str
    run_id: str
    manifest_sha256: str

    def __post_init__(self) -> None:
        if not self.export_id or not self.run_id or not is_sha256(self.manifest_sha256):
            raise ExogenousInputError("an export link needs export_id, run_id and manifest_sha256")


def link_export(manifest_raw: bytes) -> ExportLink:
    """Link to a published export from its ``manifest.json`` bytes (validated)."""
    try:
        manifest = parse_manifest(json.loads(manifest_raw))
    except (ExportContractError, ValueError) as exc:
        raise ExogenousInputError(f"not a canonical export manifest: {exc}") from exc
    return ExportLink(manifest.export_id, manifest.run.run_id,
                      hashlib.sha256(manifest_raw).hexdigest())


def _series_entries(series: Iterable[InputSeries]) -> dict[tuple[str, int], InputSeries]:
    entries: dict[tuple[str, int], InputSeries] = {}
    for item in series:
        key = (item.name, item.version)
        if key in entries:
            raise ExogenousInputError(f"series {item.name} v{item.version} is listed twice")
        entries[key] = item
    return dict(sorted(entries.items()))


def _check_inputs(result: InputDependentResult, entries: Mapping[tuple[str, int], InputSeries]):
    for ref in result.inputs:
        series = entries.get((ref.name, ref.version))
        if series is None or series.content_sha256 != ref.content_sha256:
            raise ExogenousInputError(
                f"{result.metric_id}: input {ref.name} v{ref.version} is not in the document "
                "with that content")


def build_document(series: Iterable[InputSeries], results: Iterable[InputDependentResult], *,
                   export: ExportLink | None = None) -> dict:
    """The document: series by name and version, results in canonical order."""
    entries = _series_entries(series)
    rows = []
    for result in results:
        _check_inputs(result, entries)
        rows.append(result.to_dict())
    keyed = sorted((canonical_json(row), row) for row in rows)
    if len({key for key, _ in keyed}) != len(keyed):
        raise ExogenousInputError("a result is listed twice")
    return {"contract": DOCUMENT_CONTRACT, "contract_version": DOCUMENT_VERSION,
            "data_origin": DATA_ORIGIN, "derivability": DERIVABILITY,
            "ground_truth": GROUND_TRUTH, "simulated_by_sose": False, "statement": STATEMENT,
            "export": None if export is None else asdict(export),
            "series": [item.to_dict() for item in entries.values()],
            "results": [row for _, row in keyed]}


def to_json(document: Mapping) -> bytes:
    """Document bytes: sorted keys, two-space indent, UTF-8, a final newline."""
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return (text + "\n").encode("utf-8")


def _parse(document: Mapping):
    try:
        export = document["export"]
        link = None if export is None else ExportLink(**dict(export))
        series = [InputSeries.from_dict(item) for item in document["series"]]
        results = [InputDependentResult.from_dict(item) for item in document["results"]]
    except ExogenousInputError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise ExogenousInputError(f"malformed {DOCUMENT_CONTRACT} document: {exc}") from exc
    return link, series, results


def check_document(document: Mapping, *, manifest_raw: bytes | None = None
                   ) -> tuple[tuple[InputSeries, ...], tuple[InputDependentResult, ...]]:
    """Fail unless ``document`` is exactly the document of its series and results.

    With ``manifest_raw`` the document must also link to that published export.
    """
    if not isinstance(document, Mapping) or (document.get("contract"), document.get(
            "contract_version")) != (DOCUMENT_CONTRACT, DOCUMENT_VERSION):
        raise ExogenousInputError(f"not a {DOCUMENT_CONTRACT} v{DOCUMENT_VERSION} document")
    link, series, results = _parse(document)
    if manifest_raw is not None and link != link_export(manifest_raw):
        raise ExogenousInputError("the document does not link to this export")
    if build_document(series, results, export=link) != dict(document):
        raise ExogenousInputError("the document does not recompute from its series and results")
    return tuple(series), tuple(results)
