"""Keep the #785 external reference-framework registry complete and in sync.

docs/architecture/organization-reference-frameworks.v1.json is the machine-readable
registry; the Markdown is its human-readable twin. These tests enforce the issue's
acceptance rules: every source declares edition/date/URL (or records the gap),
no normative status is invented, drafts and implementation documentation are never
citable as standards, categories stay separate, and the URLs are exactly those the
issue declared (no invented references).
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
REGISTRY_JSON = ROOT / "docs/architecture/organization-reference-frameworks.v1.json"
REGISTRY_MD = ROOT / "docs/architecture/organization-reference-frameworks.md"

# URLs stated in the body of issue #785. Adding a URL requires a verified source,
# so a new one must also flip its verification state (see the update policy).
ISSUE_785_URLS = {
    "https://cisr.mit.edu/publication/2005_12_3C_OperatingModels",
    "https://www.apqc.org/process-frameworks",
    "https://scor.ascm.org/",
    "https://www.isa.org/standards-and-publications/isa-standards/isa-95-standard",
    "https://www.tmforum.org/resources/collection/gb921-business-process-framework-etom-suite-v26-0/",
    "https://bian.org/deliverables/service-landscape/",
    "https://www.iso.org/standard/65036.html",
    (
        "https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/"
        "organization-administration/plan-organizational-hierarchy"
    ),
}
REQUIRED_TEXT = (
    "id", "title", "publisher", "authority_kind", "status", "category",
    "abstraction_level", "access", "reproduction", "sose_citation", "semantic_limits",
    "confidence", "confidence_rationale", "claim_gate",
)
REQUIRED_CATEGORIES = {
    "operating_model", "organizational_governance", "process_taxonomy",
    "industry_reference_architecture", "legal_entity_hierarchy",
}
VERIFIED = "verificado_na_fonte_primaria"


@cache
def _registry() -> dict:
    return json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))


def _sources() -> list[dict]:
    return _registry()["sources"]


def _markdown() -> str:
    return REGISTRY_MD.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    following = text.find("\n#", start + len(heading))
    return text[start:] if following == -1 else text[start:following]


def _expected_gate(source: dict) -> str:
    if source["status"] == "draft":
        return "somente_como_draft"
    if source["status"] == "documentacao_de_implementacao":
        return "somente_ilustrativo"
    if source["edition"]["value"] is None or source["date"]["value"] is None:
        return "bloqueado_ate_verificacao"
    return "citavel_com_ressalva"


def test_registry_header_and_traceability() -> None:
    registry = _registry()
    assert registry["schema_version"] == 1
    assert re.fullmatch(r"\d+\.\d+\.\d+", registry["registry_version"])
    assert registry["traceability"] == {
        "issue": 785, "parent": 780, "epic": 779, "related": [784, 786],
    }
    assert registry["governance"]["normative_for_sose"] is False
    assert registry["governance"]["no_content_copy"] is True
    assert f"`{registry['registry_version']}`" in _markdown()


def test_every_source_has_required_fields_and_known_vocabulary() -> None:
    registry = _registry()
    categories = {c["id"] for c in registry["categories"]}
    assert categories == REQUIRED_CATEGORIES
    ids = [s["id"] for s in _sources()]
    assert len(ids) == len(set(ids)) >= 12
    for source in _sources():
        for key in REQUIRED_TEXT:
            assert isinstance(source[key], str) and source[key].strip(), (source["id"], key)
        assert re.fullmatch(r"[a-z0-9_]+", source["id"])
        assert source["category"] in categories, source["id"]
        assert source["status"] in registry["statuses"], source["id"]
        assert source["claim_gate"] in registry["claim_gates"], source["id"]
        assert source["confidence"] in registry["confidence_levels"], source["id"]
        assert source["reference_for"] and source["not_for"], source["id"]
        assert source["superseded_by"] in {None, *ids}, source["id"]


def test_edition_date_and_url_are_declared_or_recorded_as_gaps() -> None:
    registry = _registry()
    states = registry["verification_states"]
    gapped = {g["source"] for g in registry["gaps"] if g["source"]}
    for source in _sources():
        for key in ("edition", "date", "primary_url"):
            entry = source[key]
            assert entry["verification"] in states, (source["id"], key)
            if entry["value"] is None:
                assert entry["verification"] == "ausente", (source["id"], key)
                assert source["id"] in gapped, (source["id"], key)
            else:
                assert entry["verification"] != "ausente", (source["id"], key)
            if entry["verification"] == VERIFIED:
                assert entry.get("verified_on") and entry.get("verification_note")


def test_no_invented_urls_and_no_unrecorded_verification() -> None:
    registry = _registry()
    urls = {s["primary_url"]["value"] for s in _sources()} - {None}
    assert urls == ISSUE_785_URLS
    assert all(
        s["primary_url"]["origin"] == ("issue_785" if s["primary_url"]["value"] else None)
        for s in _sources()
    )
    accessed = registry["snapshot"]["primary_sources_accessed"]
    for source in _sources():
        states = {source[key]["verification"] for key in ("edition", "date", "primary_url")}
        if not accessed:
            assert VERIFIED not in states, source["id"]
        # High confidence needs every identifying field checked against the primary source.
        if source["confidence"] == "alta":
            assert states == {VERIFIED}, source["id"]


def test_claim_gates_follow_status_and_completeness() -> None:
    for source in _sources():
        assert source["claim_gate"] == _expected_gate(source), source["id"]


def test_drafts_and_implementation_docs_are_never_standards() -> None:
    by_id = {s["id"]: s for s in _sources()}
    draft = by_id["iso_dis_37014"]
    assert draft["status"] == "draft"
    assert any("norma publicada" in item for item in draft["not_for"])
    erp = by_id["ms_d365_org_hierarchies"]
    assert erp["status"] == "documentacao_de_implementacao"
    assert any("ontologia normativa" in item for item in erp["not_for"])
    for source in _sources():
        if source["status"] == "draft":
            assert "DIS" in source["title"] or "draft" in source["title"].lower()


def test_categories_keep_frameworks_apart() -> None:
    by_id = {s["id"]: s["category"] for s in _sources()}
    assert by_id["mit_cisr_operating_models_2005"] == "operating_model"
    assert by_id["apqc_pcf_cross_industry_v8_0"] == "process_taxonomy"
    for sector in ("ascm_scor_ds", "isa_95_00_01_2025", "iec_62264",
                   "tmf_etom_gb921_v26_0", "bian_service_landscape_v14_0"):
        assert by_id[sector] == "industry_reference_architecture", sector
    for governance in ("iso_37000_2021", "iso_37004_2023", "iso_dis_37014"):
        assert by_id[governance] == "organizational_governance", governance
    legal = [s for s in _sources() if s["category"] == "legal_entity_hierarchy"]
    assert legal and all(s["claim_gate"] == "somente_ilustrativo" for s in legal)
    assert any("entidade jurídica" in g["gap"] for g in _registry()["gaps"])
    assert {s["category"] for s in _sources()} == REQUIRED_CATEGORIES


def _cell(value: str | None) -> str:
    return value if value is not None else "**a verificar**"


def test_markdown_tables_match_json() -> None:
    text = _markdown()
    categories = re.findall(r"^\| `(\w+)` \| ([^|]+) \| ", _section(text, "## 2."), re.MULTILINE)
    assert categories == [(c["id"], c["label"]) for c in _registry()["categories"]]
    rows = re.findall(r"^\| `(\w+)` \| (.+) \|$", _section(text, "## 4. Registro"), re.MULTILINE)
    assert [row_id for row_id, _ in rows] == [s["id"] for s in _sources()]
    for (row_id, rest), source in zip(rows, _sources(), strict=True):
        assert [c.strip() for c in rest.split(" | ")] == [
            source["publisher"], _cell(source["edition"]["value"]),
            _cell(source["date"]["value"]), f"`{source['category']}`",
            f"`{source['status']}`", f"`{source['claim_gate']}`",
            f"`{source['confidence']}`",
        ], row_id
    gaps = re.findall(r"^\| (G\d+) \| ([^|]+) \| (.+) \|$", _section(text, "## 6."), re.MULTILINE)
    assert gaps == [
        (g["id"], f"`{g['source']}`" if g["source"] else "todas", g["gap"])
        for g in _registry()["gaps"]
    ]


def test_markdown_source_cards_match_json() -> None:
    text = _markdown()
    assert re.findall(r"^### `(\w+)`$", text, re.MULTILINE) == [s["id"] for s in _sources()]
    for source in _sources():
        card = _section(text, f"### `{source['id']}`")
        url = source["primary_url"]["value"]
        expected = [
            f"- **Título:** {source['title']}",
            f"- **Publicador / autoridade:** {source['publisher']} — {source['authority_kind']}",
            (
                f"- **Edição/versão:** {_cell(source['edition']['value'])} "
                f"(`{source['edition']['verification']}`)"
            ),
            f"- **Data:** {_cell(source['date']['value'])} (`{source['date']['verification']}`)",
            f"- **URL primária:** {url}" if url else "- **URL primária:** **a verificar**",
            f"- **Gate de claim:** `{source['claim_gate']}`",
            f"- **Confiança:** `{source['confidence']}` — {source['confidence_rationale']}",
            f"- **Como SOSE cita:** {source['sose_citation']}",
            f"- **Limitações semânticas:** {source['semantic_limits']}",
        ]
        expected += [f"  - {item}" for item in source["reference_for"] + source["not_for"]]
        for line in expected:
            assert line in card, (source["id"], line)


def test_update_policy_is_published_in_both_forms() -> None:
    policy = _registry()["update_policy"]
    assert {"new_edition", "verification", "snapshot", "draft_publication"} <= set(policy)
    section = _section(_markdown(), "## 7.")
    for key, rule in policy.items():
        assert f"- **`{key}`:** {rule}" in section, key
