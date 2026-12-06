"""#710: the sose.exogenous_inputs document carries the input-dependent label to the consumer."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sose.exogenous import (
    DOCUMENT_CONTRACT,
    ExogenousInputError,
    ExportLink,
    bind,
    build_document,
    check_document,
    difference,
    link_export,
    to_json,
)
from tests.support.exogenous_series import market, market_share, revenue, target

DOCS = Path(__file__).parents[4] / "docs/architecture/examples"
FIXTURE = DOCS / "exogenous-input/v1/document.json"
MANIFEST = (DOCS / "canonical-export/v1/manifest.json").read_bytes()


def fixture_document() -> dict:
    """The published example: market share and a revenue target gap over a canonical export."""
    series_v2 = market(version=2, points=[{"period": "2026-01", "value": 400_000},
                                          {"period": "2026-02", "value": 450_000},
                                          {"period": "2026-03", "value": 500_000}],
                       provenance={"source": "Acme Market Research",
                                   "reference": "acme-br-retail-2026-q1-rev1",
                                   "as_of": "2026-04-15", "ingested_on": "2026-04-16"})
    results = [
        market_share(market(), "2026-01"), market_share(market(), "2026-02"),
        market_share(series_v2, "2026-02", 90_000),
        difference("strategy.revenue_target_gap", revenue(value=100_000),
                   bind(target(), "2026-01"), formula="sose revenue - exogenous target"),
    ]
    return build_document([series_v2, market(), target()], results,
                          export=link_export(MANIFEST))


def test_published_fixture_rebuilds_byte_identically():
    assert to_json(fixture_document()) == FIXTURE.read_bytes()


def test_fixture_is_checked_against_its_export_and_keeps_labels():
    document = json.loads(FIXTURE.read_bytes())
    series, _results = check_document(document, manifest_raw=MANIFEST)
    assert [(s.name, s.version) for s in series] == [
        ("br.retail.market_size", 1), ("br.retail.market_size", 2),
        ("strategy.revenue_target", 1)]
    assert {r["derivability"] for r in document["results"]} == {"input_dependent"}
    assert {r["simulated_by_sose"] for r in document["results"]} == {False}
    assert {s["data_origin"] for s in document["series"]} == {"exogenous"}
    assert document["simulated_by_sose"] is False and document["contract"] == DOCUMENT_CONTRACT
    manifest = json.loads(MANIFEST)
    assert document["export"]["export_id"] == manifest["export_id"]
    assert document["export"]["run_id"] == manifest["run"]["run_id"]


def test_version_update_keeps_both_results_with_their_own_version():
    document = fixture_document()
    february = [r for r in document["results"]
                if r["metric_id"] == "strategy.market_share" and r["period"] == "2026-02"]
    by_version = {r["inputs"][0]["version"]: r for r in february}
    assert by_version[1]["status"] == "missing_input" and by_version[1]["value"] is None
    assert by_version[2]["status"] == "published" and by_version[2]["value"] == 0.2
    assert by_version[1]["inputs"][0]["content_sha256"] != by_version[2]["inputs"][0][
        "content_sha256"]


def test_same_inputs_give_the_same_bytes_in_any_order():
    first = build_document([market(), target()], [market_share(), market_share(period="2026-03")])
    second = build_document([target(), market()], [market_share(period="2026-03"), market_share()])
    assert to_json(first) == to_json(second)
    assert check_document(json.loads(to_json(first)))[1][0] == market_share()


def test_result_must_reference_a_series_version_in_the_document():
    with pytest.raises(ExogenousInputError, match="not in the document"):
        build_document([target()], [market_share()])
    with pytest.raises(ExogenousInputError, match="not in the document"):
        build_document([market(version=2)], [market_share()])


def test_duplicates_are_refused():
    with pytest.raises(ExogenousInputError, match="listed twice"):
        build_document([market(), market()], [])
    with pytest.raises(ExogenousInputError, match="result is listed twice"):
        build_document([market()], [market_share(), market_share()])


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(derivability="computable"),
    lambda d: d.update(simulated_by_sose=True),
    lambda d: d["results"][0].update(value=0.9),
    lambda d: d["series"][0]["points"][0].update(value=1),
    lambda d: d["series"].pop(),
    lambda d: d["results"].reverse(),
    lambda d: d.update(export=None),
])
def test_tampered_document_is_refused(mutate):
    document = json.loads(FIXTURE.read_bytes())
    mutate(document)
    with pytest.raises(ExogenousInputError):
        check_document(document, manifest_raw=MANIFEST)


@pytest.mark.parametrize("document", [
    None, {}, {"contract": DOCUMENT_CONTRACT, "contract_version": "2.0"},
    {"contract": DOCUMENT_CONTRACT, "contract_version": "1.0"},
    {"contract": DOCUMENT_CONTRACT, "contract_version": "1.0", "export": [1], "series": [],
     "results": []},
])
def test_malformed_document_is_refused(document):
    with pytest.raises(ExogenousInputError):
        check_document(document)


def test_document_must_link_to_the_given_export():
    document = build_document([market()], [market_share()])
    with pytest.raises(ExogenousInputError, match="does not link"):
        check_document(document, manifest_raw=MANIFEST)
    linked = build_document([market()], [market_share()], export=link_export(MANIFEST))
    other = MANIFEST.replace(b'"producer"', b'"producer" ', 1)
    with pytest.raises(ExogenousInputError, match="does not link"):
        check_document(linked, manifest_raw=other)


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"contract": "sose.canonical_export"}'])
def test_link_export_needs_a_valid_manifest(raw):
    with pytest.raises(ExogenousInputError, match="not a canonical export manifest"):
        link_export(raw)


@pytest.mark.parametrize("fields", [("", "r", "a" * 64), ("e", "", "a" * 64), ("e", "r", "x")])
def test_export_link_is_validated(fields):
    with pytest.raises(ExogenousInputError):
        ExportLink(*fields)
