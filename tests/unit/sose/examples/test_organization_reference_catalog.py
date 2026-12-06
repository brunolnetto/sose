"""Make the #796 organization reference catalog checkable.

docs/architecture/organization-reference-catalog.v1.json is a versioned, closed catalog
of the sources, concepts, archetypes, typed relations and evidence claims of the #779
organization reference models. It indexes what the #785-#794 documents declare; it is a
read model, never runtime authority. This module holds its validator and reader:

- the schema is closed: every record has exactly its declared fields, each of its type,
  ids follow the stable-id pattern and are unique across the catalog (retired ids are
  never reused);
- every reference resolves: catalog records, terms of the pinned SOSE documents (read
  through each source's locator) and `path::symbol` evidence (the #790 resolver);
- typed endpoints agree, and what a relation states exists in the document it cites
  (the quadrant is re-derived by the #788 reader from the #791-#794 primary assessment);
- versions are declared and agree with the files, the #785 registry and the catalog
  history; mirrored registry and candidate-case fields equal their origin;
- every relation and claim carries the provenance its evidence status requires, or is
  explicitly an assumption/hypothesis with a rationale, and no status claims more than its
  sources allow (gates recomputed by the #785 registry rule);
- a `proposed_archetype` is never admitted and never points to an OrganizationDefinition.

The catalog must validate with no violation and every counterexample must produce exactly
the one violation code it declares. Canonical serialization sorts every set-valued list,
so reordering sets never changes the fingerprint while any semantic change does.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from functools import cache
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_anchor_archetypes import (
    _apply,
    _step,
    evidence_resolves,
)
from tests.unit.sose.examples.test_organization_archetype_models import _primary
from tests.unit.sose.examples.test_organization_operating_model import reading
from tests.unit.sose.examples.test_organization_reference_frameworks import _expected_gate

ROOT = Path(__file__).resolve().parents[4]
CATALOG_JSON = ROOT / "docs/architecture/organization-reference-catalog.v1.json"
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})
SHAPE_CODES = ("unknown_field", "missing_field", "invalid_value", "invalid_id", "missing_version")
DERIVABLE = frozenset({"external_reference", "sose_executable", "observed", "inferable"})
CITABLE_GATE = "citavel_com_ressalva"
SUSTAINING = "sustenta_claim_com_ressalva"
VERIFIED = "verificado_na_fonte_primaria"
UNHASHED = ("fingerprint", "counterexamples")
# Where each pinned document keeps the terms of a reference group.
TERM_KEYS = {
    "785": {"source": "sources"},
    "786": {"concept": "concepts", "mapping": "mappings"},
    "787": {"relation_type": "relation_types"},
    "788": {"dimension": "dimensions", "archetype": "archetypes"},
    "789": {"role": "roles", "mode": "modes", "provider_role": "provider_roles"},
    "790": {"anchor": "archetypes"},
    "models": {"model": "models"},
    "matrix": {"domain": "domains", "organization": "organizations"},
}


@cache
def _catalog() -> dict:
    return json.loads(CATALOG_JSON.read_text(encoding="utf-8"))


@cache
def _load(relative: str) -> dict | None:
    path = ROOT / relative
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _pinned(source_id: str) -> dict:
    """A SOSE document as the committed catalog pins it."""
    return _load(next(s["locator"] for s in _catalog()["sources"] if s["id"] == source_id))


def _records_schema() -> dict[str, dict]:
    return _catalog()["schema"]["records"]


def _vocabulary(name: str) -> dict[str, object]:
    entries = _catalog()["vocabularies"][name]
    return {e: e for e in entries} if isinstance(entries[0], str) else {e["id"]: e for e in entries}


def _rank(confidence: str) -> int:
    return _catalog()["vocabularies"]["confidence_levels"].index(confidence)


def _term(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def _group(ref: str) -> str:
    return ref.rsplit(":", 1)[0]


# ------------------------------------------------------------------------ shape


def _set_errors(value: object, element_ok) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return ["invalid_value"]
    if len(value) != len(set(value)) or not all(element_ok(v) for v in value):
        return ["invalid_value"]
    return []


def _is_ref(value: object) -> bool:
    return isinstance(value, str) and value.count(":") == 2 and all(value.split(":"))


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def value_errors(ftype: str, value: object) -> list[str]:
    schema = _catalog()["schema"]
    if ftype.startswith("enum:"):
        return [] if isinstance(value, str) and value in _vocabulary(ftype[5:]) else ["invalid_value"]
    if ftype == "id":
        if not isinstance(value, str):
            return ["invalid_value"]
        return [] if re.fullmatch(schema["id_pattern"], value) else ["invalid_id"]
    if ftype == "version":
        if value is None or value == "":
            return ["missing_version"]
        return [] if _is_text(value) else ["invalid_value"]
    checks = {
        "text": _is_text,
        "nullable_text": lambda v: v is None or _is_text(v),
        "date": lambda v: isinstance(v, str) and bool(re.fullmatch(schema["date_pattern"], v)),
        "ref": _is_ref,
        "nullable_ref": lambda v: v is None or _is_ref(v),
    }
    if ftype in checks:
        return [] if checks[ftype](value) else ["invalid_value"]
    element = {"id_set": lambda v: bool(re.fullmatch(schema["id_pattern"], v)),
               "ref_set": _is_ref, "text_set": _is_text}[ftype]
    return _set_errors(value, element)


def _source_shape(source: dict) -> list[str]:
    external = source["kind"] == "external_framework"
    if external != (source["registry_entry"] is not None) or external == (
            source["version_key"] is not None):
        return ["invalid_value"]
    return []


def record_shape_errors(record: object, record_type: str) -> list[str]:
    if not isinstance(record, dict):
        return ["invalid_value"]
    fields = _records_schema()[record_type]["fields"]
    errors = ["unknown_field"] if set(record) - set(fields) else []
    if set(fields) - set(record):
        errors.append("missing_field")
    for name, ftype in fields.items():
        if name in record:
            errors += value_errors(ftype, record[name])
    if record_type == "source" and not errors:
        errors += _source_shape(record)
    return errors


def _lifecycle_errors(lifecycle: object) -> list[str]:
    expected = _catalog()["lifecycle"]
    if not isinstance(lifecycle, dict) or set(lifecycle) != set(expected):
        return ["unknown_field" if isinstance(lifecycle, dict) and set(lifecycle) - set(expected)
                else "missing_field"]
    errors = value_errors("enum:catalog_statuses", lifecycle["status"])
    errors += value_errors("id_set", lifecycle["retired_ids"])
    history = lifecycle["history"]
    if not isinstance(history, list) or not history:
        return [*errors, "missing_version"]
    for entry in history:
        if not isinstance(entry, dict) or set(entry) != {"version", "date", "change"}:
            errors.append("invalid_value")
            continue
        errors += value_errors("version", entry["version"]) + value_errors("date", entry["date"])
    return errors


def shape_errors(item: dict) -> list[str]:
    top = set(_catalog()) - {"counterexamples"}
    errors = ["unknown_field"] if set(item) - top - {"counterexamples"} else []
    if top - set(item):
        return [*errors, "missing_field"]
    version = item["catalog_version"]
    if version is None or version == "":
        errors.append("missing_version")
    elif not isinstance(version, str) or not re.fullmatch(_catalog()["schema"]["semver_pattern"],
                                                          version):
        errors.append("invalid_value")
    errors += _lifecycle_errors(item["lifecycle"])
    for record_type, spec in _records_schema().items():
        records = item[spec["collection"]]
        if not isinstance(records, list):
            errors.append("invalid_value")
            continue
        for record in records:
            errors += record_shape_errors(record, record_type)
    return errors


# -------------------------------------------------------------------- the index


def _collections(item: dict) -> dict[str, list[dict]]:
    return {name: item[spec["collection"]] for name, spec in _records_schema().items()}


def _index(item: dict) -> dict[str, dict[str, dict]]:
    return {name: {r["id"]: r for r in records} for name, records in _collections(item).items()}


def duplicate_errors(item: dict) -> list[str]:
    ids = [r["id"] for records in _collections(item).values() for r in records]
    reused = set(ids) & set(item["lifecycle"]["retired_ids"])
    return ["duplicate_id"] if len(ids) != len(set(ids)) or reused else []


def _document(item: dict, prefix: str) -> dict | None:
    """The pinned document of a reference prefix, read through its catalog source."""
    source_id = _catalog()["ref_grammar"][prefix]["document"]
    source = _index(item)["source"].get(source_id)
    if source is None or source["kind"] != "sose_document":
        return None
    return _load(source["locator"])


def _terms(item: dict, prefix: str, group: str) -> set[str]:
    document = _document(item, prefix)
    if document is None:
        return set()
    if (prefix, group) == ("787", "kind"):
        return {t["id"] for t in document["terms"] if t["term_type"] == "kind"}
    return {r["id"] for r in document.get(TERM_KEYS[prefix][group], [])}


def resolves(ref: str, item: dict) -> bool:
    """Whether a shape-valid reference names an existing catalog record or pinned term."""
    prefix, group, term = ref.split(":")
    grammar = _catalog()["ref_grammar"].get(prefix)
    if grammar is None or group not in grammar["groups"]:
        return False
    if prefix == "catalog":
        return term in _index(item)[group]
    return term in _terms(item, prefix, group)


def _record(item: dict, ref: str) -> dict:
    """The record a resolving catalog or pinned-document reference names."""
    prefix, group, term = ref.split(":")
    if prefix == "catalog":
        return _index(item)[group][term]
    document = _document(item, prefix)
    key = "terms" if (prefix, group) == ("787", "kind") else TERM_KEYS[prefix][group]
    return next(r for r in document[key] if r["id"] == term)


def _refs(item: dict) -> list[object]:
    index = _index(item)
    refs: list[object] = [c["term"] for c in index["concept"].values()]
    for a in index["archetype"].values():
        refs += [a["quadrant"], a["anchor"], a["reference_model"]]
        refs += [a["candidate_organization"]] if a["candidate_organization"] else []
    refs += [r for rel in index["relation"].values() for r in (rel["subject"], rel["object"])]
    for claim in index["claim"].values():
        refs += [claim["subject"], *claim["derived_from"]]
    refs += [g["subject"] for g in index["gap"].values() if g["subject"]]
    refs += [s["registry_entry"] for s in index["source"].values() if s["registry_entry"]]
    return refs


def _source_ids(item: dict) -> list[str]:
    index = _index(item)
    ids = [c["defined_in"] for c in index["concept"].values()]
    ids += [s for key in ("relation", "claim") for r in index[key].values() for s in r["sources"]]
    return ids + [g["document"] for g in _catalog()["ref_grammar"].values() if g["document"]]


def reference_errors(item: dict) -> list[str]:
    sources = _index(item)["source"]
    ok = all(resolves(r, item) for r in _refs(item)) and all(s in sources for s in _source_ids(item))
    evidence = [e for c in _index(item)["claim"].values() for e in c["evidence"]]
    ok = ok and all(evidence_resolves(e) for e in evidence)
    documents = [s for s in sources.values() if s["kind"] == "sose_document"]
    ok = ok and all(_load(s["locator"]) is not None and s["version_key"] in _load(s["locator"])
                    for s in documents)
    return [] if ok else ["unresolved_ref"]


# --------------------------------------------------------------- typed endpoints


def _endpoint_ok(item: dict, ref: str, expected: str) -> bool:
    """`archetype`, `concept:<kind>` or a literal `<prefix>:<group>`."""
    kind, _, concept_kind = expected.partition(":")
    if kind in ("archetype", "concept"):
        return _group(ref) == f"catalog:{kind}" and (
            not concept_kind or _record(item, ref)["kind"] == concept_kind)
    return _group(ref) == expected


def _concept_errors(item: dict, concept: dict) -> list[str]:
    if not resolves(concept["term"], item):
        return []
    kind = _vocabulary("concept_kinds")[concept["kind"]]
    prefix = concept["term"].split(":")[0]
    ok = _group(concept["term"]) in kind["groups"] and (
        _catalog()["ref_grammar"][prefix]["document"] == concept["defined_in"])
    return [] if ok else ["type_mismatch"]


def _reference_model(item: dict, archetype: dict) -> dict | None:
    ref = archetype["reference_model"]
    return _record(item, ref) if _group(ref) == "models:model" else None


def _archetype_resolves(item: dict, archetype: dict) -> bool:
    candidate = archetype["candidate_organization"]
    refs = [archetype["quadrant"], archetype["anchor"], archetype["reference_model"]]
    return all(resolves(r, item) for r in refs + ([candidate] if candidate else []))


def _archetype_errors(item: dict, archetype: dict) -> list[str]:
    candidate = archetype["candidate_organization"]
    if not _archetype_resolves(item, archetype):
        return []
    if not (_endpoint_ok(item, archetype["quadrant"], "concept:operating_model_archetype")
            and _group(archetype["anchor"]) == "790:anchor"
            and _group(archetype["reference_model"]) == "models:model"
            and (candidate is None or _group(candidate) == "matrix:organization")):
        return ["type_mismatch"]
    model = _record(item, archetype["reference_model"])
    ok = (_record(item, archetype["anchor"])["quadrant"] == _record(item, archetype["quadrant"])["term"]
          and model["anchor"] == archetype["anchor"])
    errors = [] if ok else ["type_mismatch"]
    case = model["candidate_case"]
    if (case["matrix_organization"], case["status"]) != (candidate, archetype["candidate_status"]):
        errors.append("mirror_mismatch")
    return errors


def _asserted(item: dict, relation: dict) -> bool:
    """What the relation states exists in the document behind its subject."""
    rtype = relation["type"]
    if rtype == "framework_mapping":
        return _record(item, relation["object"])["target"] == _record(item, relation["subject"])["term"]
    archetype = _record(item, relation["subject"])
    model = _reference_model(item, archetype)
    target = _record(item, relation["object"])
    if model is None:
        return False
    if rtype == "classified_as":
        return (archetype["quadrant"] == relation["object"]
                and f"788:archetype:{reading(_primary(model))}" == target["term"])
    if rtype == "distinct_from":
        return target["anchor"] in {d["versus"] for d in model["distinctions"]}
    reference = model["reference"]
    found = {
        "uses_domain": {c["domain"] for c in model["capabilities"]},
        "decision_allocation": {f"789:mode:{a['mode']}" for a in reference["allocations"]},
        "shared_service": {f"789:provider_role:{p['role']}" for p in reference["providers"]},
    }[rtype]
    return target["term"] in found


def _relation_type_errors(item: dict, relation: dict) -> list[str]:
    ends = (relation["subject"], relation["object"])
    if not all(resolves(r, item) for r in ends) or any(
            _group(r) == "catalog:archetype" and not _archetype_resolves(item, _record(item, r))
            for r in ends):
        return []
    spec = _vocabulary("relation_types")[relation["type"]]
    if not (_endpoint_ok(item, relation["subject"], spec["subject"])
            and _endpoint_ok(item, relation["object"], spec["object"])):
        return ["type_mismatch"]
    return [] if _asserted(item, relation) else ["type_mismatch"]


def _subject_errors(item: dict) -> list[str]:
    index = _index(item)
    subjects = [c["subject"] for c in index["claim"].values()]
    subjects += [g["subject"] for g in index["gap"].values() if g["subject"]]
    ok = all(s.startswith("catalog:") for s in subjects if resolves(s, item))
    return [] if ok else ["type_mismatch"]


def type_errors(item: dict) -> list[str]:
    index = _index(item)
    errors = [e for c in index["concept"].values() for e in _concept_errors(item, c)]
    errors += [e for a in index["archetype"].values() for e in _archetype_errors(item, a)]
    errors += [e for r in index["relation"].values() for e in _relation_type_errors(item, r)]
    sources = index["source"]
    if any(c["defined_in"] in sources and sources[c["defined_in"]]["kind"] != "sose_document"
           for c in index["concept"].values()):
        errors.append("type_mismatch")
    return errors + _subject_errors(item)


# ------------------------------------------------------------------- versions


@cache
def _registry_sources() -> dict[str, dict]:
    return {s["id"]: s for s in _pinned("sose_reference_frameworks")["sources"]}


def _mirror(source: dict) -> dict:
    """The catalog fields of an external source as the #785 registry states them."""
    entry = _registry_sources()[_term(source["registry_entry"])]
    registry = _pinned("sose_reference_frameworks")
    return {"title": entry["title"], "publisher": entry["publisher"], "date": entry["date"]["value"],
            "locator": entry["primary_url"]["value"], "use_constraints": entry["reproduction"],
            "recorded_on": registry["snapshot"]["recorded_on"],
            "verification": entry["edition"]["verification"]}


def _source_version_errors(item: dict, source: dict) -> list[str]:
    if source["kind"] == "sose_document":
        document = _load(source["locator"])
        if document is None or source["version_key"] not in document:
            return []
        return [] if str(document[source["version_key"]]) == source["version"] else [
            "version_mismatch"]
    if not resolves(source["registry_entry"], item):
        return []
    entry = _registry_sources()[_term(source["registry_entry"])]
    errors = [] if entry["edition"]["value"] == source["version"] else ["version_mismatch"]
    if any(source[k] != v for k, v in _mirror(source).items()):
        errors.append("mirror_mismatch")
    return errors


def version_errors(item: dict) -> list[str]:
    lifecycle = item["lifecycle"]
    errors = [] if item["schema_version"] in SUPPORTED_SCHEMA_VERSIONS and item[
        "schema_version"] in lifecycle["reader_schema_versions"] else ["unsupported_schema"]
    history = [h["version"] for h in lifecycle["history"]]
    if history[-1] != item["catalog_version"] or len(history) != len(set(history)):
        errors.append("version_mismatch")
    index = _index(item)
    if any(r["since"] not in history for records in index.values() for r in records.values()):
        errors.append("version_mismatch")
    for source in index["source"].values():
        errors += _source_version_errors(item, source)
    return errors


# ------------------------------------------------------- provenance and status


def _filled(record: dict, field: str) -> bool:
    return bool(record.get(field))


def _external_errors(item: dict, record: dict, sources: list[dict], is_claim: bool) -> list[str]:
    errors = []
    caveats = {f["id"]: f["caveat"] for f in _pinned("sose_framework_crosswalk")["frameworks"]}
    for source in sources:
        if source["kind"] != "external_framework" or not resolves(source["registry_entry"], item):
            continue
        entry = _registry_sources()[_term(source["registry_entry"])]
        if _expected_gate(entry) != CITABLE_GATE:
            errors.append("incompatible_status")
        if is_claim and entry["edition"]["verification"] != VERIFIED and caveats.get(
                entry["id"]) not in record["caveats"]:
            errors.append("incompatible_status")
    mapping_ref = None if is_claim else record["object"]
    if (not is_claim and record["type"] == "framework_mapping"
            and _group(mapping_ref) == "786:mapping" and resolves(mapping_ref, item)):
        mapping = _record(item, mapping_ref)
        framework = _record(item, f"786:concept:{mapping['concept']}")["framework"]
        if mapping["standing"] != SUSTAINING or framework not in {s["id"] for s in sources}:
            errors.append("incompatible_status")
    return errors


def _derivation_errors(item: dict, claim: dict) -> list[str]:
    claims = _index(item)["claim"]
    derived = [claims[_term(r)] for r in claim["derived_from"] if resolves(r, item)
               and _group(r) == "catalog:claim"]
    if any(d["evidence_status"] not in DERIVABLE for d in derived):
        return ["incompatible_status"]
    if derived and _rank(claim["confidence"]) > min(_rank(d["confidence"]) for d in derived):
        return ["incompatible_status"]
    seen, frontier = set(), list(derived)
    while frontier:
        current = frontier.pop()
        if current["id"] == claim["id"]:
            return ["incompatible_status"]
        if current["id"] not in seen:
            seen.add(current["id"])
            frontier += [claims[_term(r)] for r in current["derived_from"]
                         if resolves(r, item) and _group(r) == "catalog:claim"]
    return []


def status_errors(item: dict, record: dict, record_type: str) -> list[str]:
    status = _vocabulary("evidence_statuses")[record["evidence_status"]]
    if record_type not in status["applies_to"]:
        return ["incompatible_status"]
    errors = [] if all(_filled(record, f) for f in status["requires"]) else ["missing_provenance"]
    if any(_filled(record, f) for f in status["forbids"]):
        errors.append("incompatible_status")
    catalog_sources = _index(item)["source"]
    sources = [catalog_sources[s] for s in record["sources"] if s in catalog_sources]
    if any(s["kind"] not in status["source_kinds"] for s in sources):
        errors.append("incompatible_status")
    is_claim = record_type == "claim"
    if is_claim and _rank(record["confidence"]) > _rank(status["max_confidence"]):
        errors.append("incompatible_status")
    if status["id"] == "external_reference":
        errors += _external_errors(item, record, sources, is_claim)
    if status["id"] == "sose_executable" and record["evidence"] and not any(
            e.startswith("tests/") for e in record["evidence"]):
        errors.append("incompatible_status")
    if status["id"] == "inferable":
        errors += _derivation_errors(item, record)
    return errors


def provenance_errors(item: dict) -> list[str]:
    index = _index(item)
    errors = [e for r in index["relation"].values() for e in status_errors(item, r, "relation")]
    return errors + [e for c in index["claim"].values() for e in status_errors(item, c, "claim")]


# ----------------------------------------------------------------- admission


def implies_admission(archetype: dict) -> bool:
    """Whether the catalog alone makes the archetype an admitted organization: never."""
    status = _vocabulary("archetype_statuses")[archetype["status"]]
    return bool(status["admits_organization_definition"])


def admission_errors(item: dict) -> list[str]:
    errors = []
    for archetype in _index(item)["archetype"].values():
        if not implies_admission(archetype) and (archetype["admission"] != "not_admitted"
                                                 or archetype["organization_definition"] is not None):
            errors.append("proposed_as_admitted")
    return errors


# ------------------------------------------------------------------ validate


def validate(item: dict) -> set[str]:
    shape = shape_errors(item)
    if shape:
        return set(shape)
    duplicates = duplicate_errors(item)
    if duplicates:
        return set(duplicates)
    return set(
        reference_errors(item) + type_errors(item) + version_errors(item)
        + provenance_errors(item) + admission_errors(item)
    )


def _delete(item: dict, mutation: dict) -> None:
    *parents, last = mutation["path"]
    node = item
    for key in parents:
        node = _step(node, key)
    del node[last]


def materialize(counterexample: dict) -> dict:
    """Apply a counterexample's mutations to a deep copy of the catalog."""
    item = copy.deepcopy({k: v for k, v in _catalog().items() if k != "counterexamples"})
    for mutation in counterexample["mutations"]:
        if mutation["op"] == "delete":
            _delete(item, mutation)
        else:
            _apply(item, mutation)
    return item


# -------------------------------------------------- canonical serialization


def _canonical(value: object, path: str, sequences: frozenset[str]) -> object:
    if isinstance(value, dict):
        return {k: _canonical(v, f"{path}.{k}" if path else k, sequences)
                for k, v in sorted(value.items())}
    if isinstance(value, list):
        items = [_canonical(v, path, sequences) for v in value]
        if path in sequences:
            return items
        return sorted(items, key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    return value


def canonical_bytes(item: dict) -> bytes:
    """Sets sorted, keys sorted, declared sequences kept; fingerprint and tests excluded."""
    sequences = frozenset(item["schema"]["canonical_sequences"])
    content = {k: v for k, v in item.items() if k not in UNHASHED}
    return json.dumps(_canonical(content, "", sequences), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def fingerprint(item: dict) -> str:
    return hashlib.sha256(canonical_bytes(item)).hexdigest()


# -------------------------------------------------------------------- tests


def test_catalog_validates_without_violation() -> None:
    assert validate(_catalog()) == set()


@pytest.mark.parametrize(
    "counterexample", _catalog()["counterexamples"],
    ids=[c["id"] for c in _catalog()["counterexamples"]],
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["mutations"] and counterexample["description"]
    assert validate(materialize(counterexample)) == {counterexample["violates"]}


def test_mutations_never_touch_the_catalog() -> None:
    before = json.dumps(_catalog(), sort_keys=True)
    for counterexample in _catalog()["counterexamples"]:
        materialize(counterexample)
    assert json.dumps(_catalog(), sort_keys=True) == before


def test_every_invariant_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _catalog()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _catalog()["counterexamples"]} == set(codes)
    ids = [c["id"] for c in _catalog()["counterexamples"]]
    assert len(ids) == len(set(ids))


def test_issue_rejections_each_have_their_own_code() -> None:
    """Broken references, missing versions, claims without provenance, incompatible statuses."""
    by_code: dict[str, list[str]] = {}
    for counterexample in _catalog()["counterexamples"]:
        by_code.setdefault(counterexample["violates"], []).append(counterexample["id"])
    for code in ("unresolved_ref", "missing_version", "missing_provenance", "incompatible_status"):
        assert by_code[code], code
    claim_only = [c for c in _catalog()["counterexamples"] if c["violates"] == "missing_provenance"
                  and c["mutations"][0]["path"][0] == "claims"]
    assert claim_only


def test_schema_is_closed_and_covers_every_collection() -> None:
    schema = _catalog()["schema"]
    collections = {spec["collection"] for spec in schema["records"].values()}
    assert collections == {"sources", "concepts", "archetypes", "relations", "claims", "gaps"}
    declared = set(schema["field_types"]) - {"enum:<vocabulário>"}
    for spec in schema["records"].values():
        for ftype in spec["fields"].values():
            assert ftype in declared or ftype.removeprefix("enum:") in _catalog()["vocabularies"]
    for name, spec in schema["records"].items():
        for record in _catalog()[spec["collection"]]:
            assert list(record) == list(spec["fields"]), (name, record["id"])


@pytest.mark.parametrize(("ftype", "value", "expected"), [
    ("id", 3, ["invalid_value"]), ("id", "Bad Id", ["invalid_id"]), ("id", "ok_id", []),
    ("version", None, ["missing_version"]), ("version", "", ["missing_version"]),
    ("version", 1, ["invalid_value"]), ("text", " ", ["invalid_value"]),
    ("nullable_text", None, []), ("date", "2026-12", ["invalid_value"]),
    ("ref", "a:b", ["invalid_value"]), ("ref", "a::c", ["invalid_value"]),
    ("nullable_ref", None, []), ("id_set", "x", ["invalid_value"]),
    ("id_set", ["a", "a"], ["invalid_value"]), ("id_set", ["A"], ["invalid_value"]),
    ("ref_set", [1], ["invalid_value"]), ("text_set", ["a", "b"], []),
    ("enum:confidence_levels", "media", []), ("enum:confidence_levels", "certa", ["invalid_value"]),
    ("enum:source_kinds", None, ["invalid_value"]),
])
def test_field_types(ftype: str, value: object, expected: list[str]) -> None:
    assert value_errors(ftype, value) == expected


def test_malformed_containers_are_rejected_without_crashing() -> None:
    item = copy.deepcopy(_catalog())
    item["gaps"] = {"not": "a list"}
    assert validate(item) == {"invalid_value"}
    item = copy.deepcopy(_catalog())
    item["claims"].append("claim_as_text")
    assert validate(item) == {"invalid_value"}
    item = copy.deepcopy(_catalog())
    item["lifecycle"]["history"].append("1.1.0")
    assert validate(item) == {"invalid_value"}
    item = copy.deepcopy(_catalog())
    del item["lifecycle"]["retired_ids"]
    assert validate(item) == {"missing_field"}


def test_external_source_shape_depends_on_its_kind() -> None:
    source = copy.deepcopy(next(s for s in _catalog()["sources"] if s["registry_entry"]))
    assert record_shape_errors(source, "source") == []
    source["registry_entry"] = None
    assert record_shape_errors(source, "source") == ["invalid_value"]


@pytest.mark.parametrize("record_type", sorted(_catalog()["schema"]["records"]))
def test_an_extra_field_is_rejected_in_every_record_type(record_type: dict) -> None:
    spec = _records_schema()[record_type]
    record = copy.deepcopy(_catalog()[spec["collection"]][0])
    assert record_shape_errors(record, record_type) == []
    record["extra"] = "x"
    assert record_shape_errors(record, record_type) == ["unknown_field"]


def test_every_relation_and_claim_cites_a_source_or_is_a_marked_hypothesis() -> None:
    hypotheses = {"assumed", "proposed", "unknown"}
    for key in ("relations", "claims"):
        for record in _catalog()[key]:
            if record["evidence_status"] in hypotheses:
                assert record["rationale"], record["id"]
            elif record["evidence_status"] == "inferable":
                assert record["derived_from"], record["id"]
            else:
                assert record["sources"], record["id"]


def test_every_evidence_status_is_used() -> None:
    used = {r["evidence_status"] for key in ("relations", "claims") for r in _catalog()[key]}
    assert used == set(_vocabulary("evidence_statuses"))


def test_proposed_archetype_does_not_imply_an_admitted_organization_definition() -> None:
    statuses = _vocabulary("archetype_statuses")
    assert not any(s["admits_organization_definition"] for s in statuses.values())
    matrix = _pinned("sose_domain_matrix")
    assert matrix["governance"]["not_an_admission"] is True
    organizations = {o["id"]: o for o in matrix["organizations"]}
    archetypes = _catalog()["archetypes"]
    assert {a["status"] for a in archetypes} == {"proposed_archetype"}
    for archetype in archetypes:
        assert not implies_admission(archetype)
        assert archetype["admission"] == "not_admitted"
        assert archetype["organization_definition"] is None
        case = archetype["candidate_organization"]
        if case is not None:
            # The candidate is an unbound template: no owner, so no admissible definition.
            components = organizations[_term(case)]["process_components"]
            assert {c["owner_binding"] for c in components} == {"unbound_template"}


@pytest.mark.parametrize("archetype_id", [a["id"] for a in _catalog()["archetypes"]])
def test_admission_is_never_derived_from_any_archetype_field(archetype_id: str) -> None:
    item = copy.deepcopy(_catalog())
    archetype = next(a for a in item["archetypes"] if a["id"] == archetype_id)
    archetype["admission"] = "admitted"
    assert validate(item) == {"proposed_as_admitted"}
    archetype["admission"] = "not_admitted"
    archetype["organization_definition"] = "src/sose/composition/organization.py::OrganizationDefinition"
    assert validate(item) == {"proposed_as_admitted"}


def test_the_quadrant_is_re_derived_by_the_788_reader(tmp_path: Path) -> None:
    """Only the #788 reader catches a reference model whose assessment left its quadrant."""
    models = copy.deepcopy(_pinned("sose_archetype_models"))
    low = _pinned("sose_operating_model")["poles"]["integration"]["low"][0]
    model = next(m for m in models["models"] if m["id"] == "model_unification")
    primary = _primary(model)
    for value in primary["integration"].values():
        value["level"] = low
    assert reading(primary) != "unification"
    path = tmp_path / "organization-archetype-models.v1.json"
    path.write_text(json.dumps(models), encoding="utf-8")
    item = copy.deepcopy(_catalog())
    next(s for s in item["sources"] if s["id"] == "sose_archetype_models")["locator"] = str(path)
    assert validate(item) == {"type_mismatch"}


def test_catalog_is_a_non_executable_read_model() -> None:
    governance = _catalog()["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["executable"] is False
    assert governance["runtime_change_required"] is False
    assert governance["admits_organizations"] is False
    assert _catalog()["traceability"]["issue"] == 796


def test_the_issue_dependencies_are_the_pinned_documents() -> None:
    documents = {s["locator"] for s in _catalog()["sources"] if s["kind"] == "sose_document"}
    for name in ("organization-framework-crosswalk", "organization-structure-model",
                 "organization-operating-model", "organization-decision-rights-model",
                 "organization-anchor-archetypes", "organization-archetype-models"):
        assert f"docs/architecture/{name}.v1.json" in documents, name
    assert _catalog()["traceability"]["depends_on"] == list(range(786, 795))


def test_sources_without_edition_stay_out_of_the_catalog() -> None:
    catalogued = {_term(s["registry_entry"]) for s in _catalog()["sources"] if s["registry_entry"]}
    missing = {i for i, s in _registry_sources().items() if s["edition"]["value"] is None}
    assert missing and catalogued == set(_registry_sources()) - missing
    gap = next(g for g in _catalog()["gaps"] if g["id"] == "gap_missing_edition")
    assert all(f"`{i}`" in gap["gap"] for i in missing)


# ------------------------------------------------------------ fingerprint tests


def _naive(item: dict) -> str:
    content = {k: v for k, v in item.items() if k not in UNHASHED}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()


def test_recorded_fingerprint_matches_the_canonical_content() -> None:
    recorded = _catalog()["fingerprint"]
    assert recorded["algorithm"] == "sha256"
    assert recorded["value"] == fingerprint(_catalog())


def test_set_reordering_keeps_the_fingerprint_that_a_naive_digest_would_change() -> None:
    item = copy.deepcopy(_catalog())
    for key in ("sources", "concepts", "archetypes", "relations", "claims", "gaps"):
        item[key].reverse()
    for claim in item["claims"]:
        claim["evidence"].reverse()
        claim["derived_from"].reverse()
    item["traceability"]["depends_on"].reverse()
    item["vocabularies"]["evidence_statuses"].reverse()
    item["relations"][0] = dict(reversed(list(item["relations"][0].items())))
    assert _naive(item) != _naive(_catalog())
    assert fingerprint(item) == fingerprint(_catalog())


def test_a_reordered_set_inside_one_record_alone_keeps_the_fingerprint() -> None:
    item = copy.deepcopy(_catalog())
    claim = next(c for c in item["claims"] if len(c["sources"]) > 1)
    claim["sources"].reverse()
    assert _naive(item) != _naive(_catalog())
    assert fingerprint(item) == fingerprint(_catalog())


@pytest.mark.parametrize("change", ["confidence", "relation_object", "sequence", "since"])
def test_a_semantic_change_changes_the_fingerprint(change: str) -> None:
    item = copy.deepcopy(_catalog())
    if change == "confidence":
        item["claims"][0]["confidence"] = "baixa"
    elif change == "relation_object":
        item["relations"][0]["object"] = "catalog:concept:quadrant_coordination"
    elif change == "sequence":
        item["vocabularies"]["confidence_levels"].reverse()
    else:
        item["lifecycle"]["history"].append({"version": "1.1.0", "date": "2026-12-07",
                                             "change": "x"})
    assert fingerprint(item) != fingerprint(_catalog())


def test_canonical_bytes_are_deterministic_and_exclude_tests_and_digest() -> None:
    item = copy.deepcopy(_catalog())
    item["counterexamples"] = []
    item["fingerprint"] = {"algorithm": "sha256", "value": "0" * 64}
    assert canonical_bytes(item) == canonical_bytes(_catalog())
    assert canonical_bytes(json.loads(CATALOG_JSON.read_text(encoding="utf-8"))) == canonical_bytes(
        _catalog())
