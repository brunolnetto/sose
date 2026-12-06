"""Declared anomaly profiles (#776): selection, independence, provenance, integrity.

The reference set mixes telemetry observations (#774) and fuel and toll transactions
(#767) of two real tenants (#771). Each profile test is built so that a plausible
wrong implementation gives another result; the independence tests compute the
selection a plausible bug would make (a shared stream, a stream keyed by the tenant,
a stream keyed by the position) and show that it differs.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sose.core.randomness import CounterRandomSource
from sose.domain.entity import Entity
from sose.examples.fleet_management import anomalies as a
from sose.examples.fleet_management import anomaly_records as r
from sose.examples.fleet_management import anomaly_variants as v
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.config import (
    ANOMALY_KIND_ORDER,
    ANOMALY_KINDS,
    FleetConfigError,
    load_fleet_config,
)
from sose.examples.fleet_management.factories import fixture_population
from sose.examples.fleet_management.telemetry import TelemetryObservation
from sose.examples.fleet_management.transactions import (
    FUEL_TRANSACTION_TYPE,
    TOLL_TRANSACTION_TYPE,
    FleetFuelTransaction,
    FleetTollTransaction,
    transaction_id,
    validate_transaction,
)
from sose.export import encode_row

ROOT = Path(__file__).parents[5]
DOC = ROOT / "docs/examples/fleet-management/anomalies.md"
CONFIG, POPULATION = fixture_population(776, tenants=2, vehicles_per_fleet=3)
T0 = CONFIG.start_at
MIN = timedelta(minutes=1)
TENANTS = [item.tenant.entity_id for item in POPULATION.tenants]
VEHICLES = {item.tenant.entity_id: [vehicle.entity_id for vehicle in item.vehicles]
            for item in POPULATION.tenants}
SOURCE = CounterRandomSource(776)
HOUR = timedelta(hours=1)


# --- builders -------------------------------------------------------------------------


def fuel(tenant: str, n: int, *, vehicle: int | None = 0, kind: str = "purchase",
         supersedes: str | None = None, source: str = "issuer-a", minutes: float = 0,
         amount: int = 21_040) -> FleetFuelTransaction:
    occurred = T0 + minutes * MIN
    declined = kind == "declined"
    external = f"F-{n}"
    attributes = {
        "tenant_id": tenant, "source": source, "external_id": external, "kind": kind,
        "supersedes": supersedes,
        "vehicle_id": None if vehicle is None else VEHICLES[tenant][vehicle],
        "driver_id": None, "card_ref": f"CARD-{n}", "station": "Station 1",
        "fuel_type": "diesel", "volume_ml": None if declined else 40_000,
        "amount_minor": None if declined else amount, "currency": "BRL",
        "occurred_at": occurred.isoformat(), "recorded_at": (occurred + 5 * MIN).isoformat(),
    }
    entity = FleetFuelTransaction(
        id=transaction_id(FUEL_TRANSACTION_TYPE, tenant, source, external),
        attributes=attributes, created_at=occurred + 10 * MIN, updated_at=occurred + 10 * MIN)
    return validate_transaction(entity)  # type: ignore[return-value]


def toll(tenant: str, n: int, *, vehicle: int = 0, source: str = "operator-a",
         minutes: float = 0) -> FleetTollTransaction:
    occurred = T0 + minutes * MIN
    external = f"T-{n}"
    attributes = {
        "tenant_id": tenant, "source": source, "external_id": external, "kind": "charge",
        "supersedes": None, "vehicle_id": VEHICLES[tenant][vehicle], "tag_ref": f"TAG-{n}",
        "toll_point": "Plaza 1", "amount_minor": 850, "currency": "BRL",
        "occurred_at": occurred.isoformat(), "posted_at": (occurred + MIN).isoformat(),
    }
    entity = FleetTollTransaction(
        id=transaction_id(TOLL_TRANSACTION_TYPE, tenant, source, external),
        attributes=attributes, created_at=occurred + 2 * MIN, updated_at=occurred + 2 * MIN)
    return validate_transaction(entity)  # type: ignore[return-value]


def observation(tenant: str, vehicle: int, ordinal: int, channel: str = "speed",
                delivery: int = 0) -> TelemetryObservation:
    vehicle_id = VEHICLES[tenant][vehicle]
    at = T0 + ordinal * 15 * MIN
    return TelemetryObservation(
        identity.telemetry_observation_id(vehicle_id, channel, ordinal), tenant, vehicle_id,
        channel, ordinal, at, at + delivery * MIN, 50.0, "trip", "assignment", 0, delivery,
        ("duplicate",) if delivery else ())


def mixed_reference() -> r.ReferenceSet:
    """Both tenants: telemetry (with a #774 redelivery), fuel, tolls and fuel chains."""
    records = []
    for tenant in TENANTS:
        for vehicle in range(3):
            records += [r.observation_record(observation(tenant, vehicle, k)) for k in range(40)]
        records.append(r.observation_record(observation(tenant, 0, 0, delivery=1)))
        records += [r.transaction_record(fuel(tenant, n, vehicle=n % 3, minutes=n,
                                              source=("issuer-a", "issuer-b")[n % 2]))
                    for n in range(60)]
        records += [r.transaction_record(toll(tenant, n, vehicle=n % 3, minutes=n))
                    for n in range(60)]
        original = fuel(tenant, 100)
        records += [r.transaction_record(original),
                    r.transaction_record(fuel(tenant, 101, kind="correction",
                                              supersedes=original.id, minutes=30,
                                              amount=20_000)),
                    r.transaction_record(fuel(tenant, 102, kind="declined")),
                    r.transaction_record(fuel(tenant, 103, vehicle=None))]
    return r.ReferenceSet.of(records)


def many_fuel(count: int, tenant: str | None = None) -> r.ReferenceSet:
    return r.ReferenceSet.of(
        r.transaction_record(fuel(tenant or TENANTS[n % 2], n, vehicle=n % 3, minutes=n))
        for n in range(count))


def profile(kind: str, rate: float = 1.0, **values) -> a.AnomalyProfile:
    return a.default_profile(kind, rate, **values)


def plan(*profiles: a.AnomalyProfile) -> a.AnomalyPlan:
    return a.AnomalyPlan(profiles)


def run(reference: r.ReferenceSet, *profiles: a.AnomalyProfile, source=SOURCE) -> v.AnomalyVariant:
    return v.generate_variant(reference, plan(*profiles), source)


def by_record(variant: v.AnomalyVariant) -> dict[str, list[dict]]:
    """Rows per original record id (a revision row under the record it supersedes)."""
    rows: dict[str, list[dict]] = {}
    for row in variant.rows:
        for mark in row[v.MARK_COLUMN] or [{"original_record_id": row.get("id")
                                            or row.get("observation_id")}]:
            rows.setdefault(mark["original_record_id"], []).append(row)
            break
    return rows


def strip(row) -> dict:
    return {name: value for name, value in row.items() if name != v.MARK_COLUMN}


def as_entity(row) -> Entity:
    attributes = {name: value for name, value in row.items()
                  if name not in ("id", "entity_type", "created_at", v.MARK_COLUMN)}
    created = datetime.fromisoformat(row["created_at"])
    return Entity(id=row["id"], entity_type=row["entity_type"], attributes=attributes,
                  created_at=created, updated_at=created)


def applied(variant: v.AnomalyVariant, kind: str) -> list[v.AnomalyEntry]:
    return [entry for entry in variant.ledger if entry.kind == kind and entry.status == "applied"]


# --- kinds, configuration, profiles and plan ------------------------------------------


def test_the_kinds_are_the_configuration_kinds_and_the_config_enables_them() -> None:
    assert set(ANOMALY_KIND_ORDER) == ANOMALY_KINDS == set(a.PARAMETERS)
    assert ANOMALY_KINDS == {"delay", "duplication", "absence", "association_ambiguity",
                             "revision", "resolution_inconsistency"}
    config = load_fleet_config({"seed": 1, "anomalies": {"delay": 0.1, "absence": 0.02}})
    built = a.plan_from_config(config)
    assert [(p.profile_id, p.kind, p.rate) for p in built.profiles] == [
        ("absence", "absence", 0.02), ("delay", "delay", 0.1)]
    assert built.profiles[1].max_delay == a.DEFAULT_MAX_DELAY["delay"]
    with pytest.raises(FleetConfigError, match="known anomalies: absence, association"):
        load_fleet_config({"seed": 1, "anomalies": {"clone_tag": 0.1}})


def test_enabling_an_anomaly_is_a_new_dataset_and_the_empty_config_is_unchanged() -> None:
    plain = load_fleet_config({"seed": 7})
    assert identity.config_sha256(plain) == \
        "44a0d4b1dda43a72b7dd4c4ef7186f66139e147d347354641ed343dce53fd37e"
    enabled = load_fleet_config({"seed": 7, "anomalies": {"delay": 0.1}})
    assert identity.fleet_dataset_id(enabled) != identity.fleet_dataset_id(plain)


@pytest.mark.parametrize(("call", "message"), [
    (lambda: a.AnomalyProfile("", "delay", 0.1), "profile_id"),
    (lambda: a.AnomalyProfile("x", "clone_tag", 0.1), "unknown anomaly kind"),
    (lambda: a.AnomalyProfile("x", "absence", 1.5), "rate must be a probability"),
    (lambda: a.AnomalyProfile("x", "absence", True), "rate must be a probability"),
    (lambda: a.AnomalyProfile("x", "delay", 0.1), "needs max_delay > 0"),
    (lambda: a.AnomalyProfile("x", "revision", 0.1, max_delay=HOUR, reversal_share=2),
     "reversal_share"),
    (lambda: a.AnomalyProfile("x", "revision", 0.1, max_delay=HOUR, max_adjustment=1.0),
     "max_adjustment"),
    (lambda: a.AnomalyProfile("x", "association_ambiguity", 0.1, candidates=1), "candidates"),
    (lambda: a.ScopedRate(a.AnomalyScope(), -0.1), "override rate"),
    (lambda: a.AnomalyScope(tenants="abc"), "not a string"),
    (lambda: a.AnomalyScope(sources=[""]), "non-empty names"),
    (lambda: a.AnomalyScope(start=T0.replace(tzinfo=None)), "timezone-aware"),
    (lambda: a.AnomalyScope(start=T0, end=T0), "end after it starts"),
    (lambda: plan(profile("delay"), a.AnomalyProfile("delay", "absence", 0.1)), "unique"),
    (lambda: plan(profile("delay"), profile("delay", profile_id="late")), "one profile"),
    (lambda: plan(profile("delay")).only("absence"), "no profile"),
])
def test_invalid_profiles_and_plans_are_refused(call, message: str) -> None:
    with pytest.raises(a.AnomalyError, match=message):
        call()


def test_scope_and_overrides_select_the_rate_of_a_record() -> None:
    reference = mixed_reference()
    late = T0 + 30 * MIN
    scoped = a.AnomalyProfile(
        "p", "absence", 0.1,
        scope=a.AnomalyScope(tenants={TENANTS[0]}, record_types={FUEL_TRANSACTION_TYPE},
                             end=T0 + 40 * MIN),
        overrides=(a.ScopedRate(a.AnomalyScope(sources={"issuer-b"}), 0.0),
                   a.ScopedRate(a.AnomalyScope(start=late), 0.7),
                   a.ScopedRate(a.AnomalyScope(entities={VEHICLES[TENANTS[0]][1]}), 0.9)))
    rates = {}
    for record in reference.records:
        rates[record.key] = scoped.rate_for(record)
        inside = (record.tenant_id == TENANTS[0] and record.record_type == FUEL_TRANSACTION_TYPE
                  and record.occurred_at < T0 + 40 * MIN)
        if not inside:
            assert rates[record.key] == 0.0
        elif record.source == "issuer-b":
            assert rates[record.key] == 0.0  # the first matching override wins
        elif record.occurred_at >= late:
            assert rates[record.key] == 0.7
        elif record.entity_id == VEHICLES[TENANTS[0]][1]:
            assert rates[record.key] == 0.9
        else:
            assert rates[record.key] == 0.1
    assert set(rates.values()) == {0.0, 0.1, 0.7, 0.9}
    # The period is half-open: a record exactly at its end is outside.
    at_end = r.transaction_record(fuel(TENANTS[0], 900, minutes=40))
    assert scoped.rate_for(at_end) == 0.0
    assert scoped.rate_for(r.transaction_record(fuel(TENANTS[0], 901, minutes=39))) == 0.7


def test_describe_records_only_the_parameters_of_the_kind_and_the_fingerprint_follows() -> None:
    delay = profile("delay", 0.25, scope=a.AnomalyScope(tenants={TENANTS[0]}, start=T0),
                    overrides=(a.ScopedRate(a.AnomalyScope(sources={"issuer-b"}), 0.0),))
    absence = profile("absence", 0.1, max_adjustment=0.5)
    described = plan(delay, absence).describe()
    assert described["model_version"] == a.ANOMALY_MODEL_VERSION
    assert described["stream"] == "anomaly"
    assert [p["profile_id"] for p in described["profiles"]] == ["absence", "delay"]
    assert "max_adjustment" not in described["profiles"][0]
    assert described["profiles"][1]["max_delay"] == 7200.0
    assert described["profiles"][1]["scope"]["start"] == T0.isoformat()
    assert described["profiles"][1]["scope"]["tenants"] == [TENANTS[0]]
    assert described["profiles"][1]["overrides"] == [
        {"rate": 0.0, "scope": {"tenants": [], "sources": ["issuer-b"], "entities": [],
                                "record_types": [], "start": None, "end": None}}]
    json.dumps(described)
    base = a.fingerprint(plan(delay, absence))
    assert base == a.fingerprint(plan(absence, delay))
    assert base != a.fingerprint(plan(profile("delay", 0.25, max_delay=3 * HOUR), absence))
    assert base != a.fingerprint(plan(delay))


# --- determinism and independence -------------------------------------------------------


ALL = (profile("absence", 0.05), profile("association_ambiguity", 0.1),
       profile("resolution_inconsistency", 0.1), profile("delay", 0.2),
       profile("duplication", 0.1), profile("revision", 0.1))


def test_same_seed_and_plan_reproduce_the_same_variant() -> None:
    first = run(mixed_reference(), *ALL)
    again = run(mixed_reference(), *ALL, source=CounterRandomSource(776))
    assert first.rows == again.rows and first.ledger == again.ledger
    assert first.sha256() == again.sha256()
    other = run(mixed_reference(), *ALL, source=CounterRandomSource(777))
    assert other.sha256() != first.sha256()


def test_adding_or_removing_a_profile_never_changes_another_profiles_selection() -> None:
    reference = mixed_reference()
    alone = {p.profile_id: v.selection(reference, plan(p), SOURCE)[p.profile_id] for p in ALL}
    together = v.selection(reference, plan(*ALL), SOURCE)
    assert together == alone
    assert all(alone.values())
    # ... and the combined variant applies (or suppresses) exactly those selections.
    combined = run(reference, *ALL)
    for item in ALL:
        assert tuple(e.record_key for e in combined.ledger
                     if e.profile_id == item.profile_id) == alone[item.profile_id]


def _select(source, rate, entity, mechanism):
    return source.bernoulli(rate, stream="anomaly", entity_id=entity, mechanism=mechanism)


def test_a_shared_stream_would_correlate_profiles_and_the_real_one_does_not() -> None:
    reference = many_fuel(2000)
    delay, duplication = profile("delay", 0.3), profile("duplication", 0.3)
    chosen = v.selection(reference, plan(delay, duplication), SOURCE)
    first, second = set(chosen["delay"]), set(chosen["duplication"])
    # Bug: one "select" mechanism for every profile selects the same records twice.
    shared = {rec.key for rec in reference.records if _select(SOURCE, 0.3, rec.key, "select")}
    assert first != shared or second != shared
    assert first != second
    overlap = len(first & second) / len(reference.records)
    assert abs(overlap - 0.09) < 4 * math.sqrt(0.09 * 0.91 / 2000)


def test_a_stream_keyed_by_the_tenant_would_select_all_or_nothing_of_it() -> None:
    reference = many_fuel(400, tenant=TENANTS[0])
    chosen = set(v.selection(reference, plan(profile("absence", 0.5)), SOURCE)["absence"])
    assert 0 < len(chosen) < len(reference.records)
    by_tenant = {rec.key for rec in reference.records
                 if _select(SOURCE, 0.5, rec.tenant_id, "absence:select")}
    assert by_tenant in (set(), {rec.key for rec in reference.records})
    assert chosen != by_tenant


def test_selection_is_keyed_by_the_record_not_by_its_position() -> None:
    reference = many_fuel(300)
    item = profile("delay", 0.4)
    chosen = set(v.selection(reference, plan(item), SOURCE)["delay"])
    shuffled = r.ReferenceSet.of(reversed(reference.records[50:]))
    assert set(v.selection(shuffled, plan(item), SOURCE)["delay"]) == \
        chosen - {rec.key for rec in reference.records[:50]}
    # Bug: keyed by the index, the same record is selected or not depending on position.
    by_index = {rec.key for index, rec in enumerate(reference.records)
                if _select(SOURCE, 0.4, index, "delay:select")}
    by_index_shuffled = {rec.key for index, rec in enumerate(shuffled.records)
                         if _select(SOURCE, 0.4, index, "delay:select")}
    assert by_index_shuffled != by_index - {rec.key for rec in reference.records[:50]}


def test_a_profile_draws_its_own_stream_not_the_telemetry_one() -> None:
    reference = many_fuel(500)
    chosen = set(v.selection(reference, plan(profile("absence", 0.3)), SOURCE)["absence"])
    telemetry = {rec.key for rec in reference.records
                 if SOURCE.bernoulli(0.3, stream="telemetry", entity_id=rec.key,
                                     mechanism="absence:select")}
    assert chosen != telemetry


# --- the reference set is never changed ----------------------------------------------


def test_generating_variants_leaves_the_reference_bytes_and_the_store_unchanged() -> None:
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    with store.transaction() as uow:
        for n in range(30):
            uow.save_entity(fuel(TENANTS[0], n, vehicle=n % 3, minutes=n))
            uow.save_entity(toll(TENANTS[0], n, vehicle=n % 3, minutes=n))
    before_store = sorted(encode_row({"id": e.id, "a": e.attributes, "v": e.version,
                                      "c": e.created_at.isoformat()}) for e in store.entities())
    reference = r.ReferenceSet.of([*r.transaction_records(store, TENANTS[0]),
                                   *mixed_reference().records[:121]])
    before = [encode_row(dict(rec.row)) for rec in reference.records]
    digest = reference.sha256()
    variants = {**v.profile_variants(reference, plan(*ALL), SOURCE),
                "combined": run(reference, *ALL)}
    for variant in variants.values():  # a consumer mutates its copy freely
        for row in variant.rows:
            row[v.MARK_COLUMN].append({"tampered": True})
            if "vehicle_id" in row:
                row["vehicle_id"] = "x"
    assert [encode_row(dict(rec.row)) for rec in reference.records] == before
    assert reference.sha256() == digest
    after_store = sorted(encode_row({"id": e.id, "a": e.attributes, "v": e.version,
                                     "c": e.created_at.isoformat()}) for e in store.entities())
    assert after_store == before_store
    assert all(variant.reference_sha256 == digest for variant in variants.values())
    with pytest.raises(TypeError):
        reference.records[0].row["id"] = "x"  # type: ignore[index]


def test_reference_records_are_checked() -> None:
    record = r.transaction_record(fuel(TENANTS[0], 1))
    with pytest.raises(a.AnomalyError, match="unique"):
        r.ReferenceSet.of([record, record])
    with pytest.raises(a.AnomalyError, match="unknown record type"):
        r.ReferenceRecord("trip", "i", "k", TENANTS[0], "s", None, T0, T0, {})
    with pytest.raises(a.AnomalyError, match="ingested before"):
        r.ReferenceRecord(r.TELEMETRY_TYPE, "i", "k", TENANTS[0], "s", None, T0, T0 - MIN, {})
    unsaved = fuel(TENANTS[0], 2)
    unsaved.created_at = None
    with pytest.raises(a.AnomalyError, match="no ingestion instant"):
        r.transaction_record(unsaved)
    telemetry = r.observation_record(observation(TENANTS[0], 0, 3, delivery=1))
    assert telemetry.key.endswith("#1") and telemetry.source == "telemetry:speed"
    assert telemetry.row["flags"] == ("duplicate",)


# --- each kind --------------------------------------------------------------------------


def test_delay_shifts_only_the_ingestion_instant_by_the_recorded_amount() -> None:
    reference = mixed_reference()
    variant = run(reference, profile("delay", 0.5, max_delay=3 * HOUR))
    entries = {entry.record_key: entry for entry in applied(variant, "delay")}
    assert entries and len(variant.rows) == len(reference.records)
    for record, row in zip(reference.records, variant.rows, strict=True):
        ingested = record.spec.ingested
        entry = entries.get(record.key)
        if entry is None:
            assert row == {**record.row, v.MARK_COLUMN: []}
            continue
        shifted = datetime.fromisoformat(row[ingested])
        assert MIN / 60_000_000 <= shifted - record.ingested_at <= 3 * HOUR
        assert (shifted - record.ingested_at).total_seconds() == entry.details["delay_seconds"]
        assert strip(row) == {**record.row, ingested: shifted.isoformat()}  # event time kept
        assert row[v.MARK_COLUMN] == [entry.mark()]
        assert entry.rule == "delay.ingested_later"


def test_duplication_redelivers_the_delivered_record_after_its_own_delay() -> None:
    reference = many_fuel(50)
    variant = run(reference, profile("delay", 1.0, max_delay=timedelta(days=10)),
                  profile("duplication", 1.0, max_delay=timedelta(seconds=1)))
    for record in reference.records:
        main, copy = by_record(variant)[record.record_id]
        assert main["id"] == copy["id"] == record.record_id
        assert [m["kind"] for m in main[v.MARK_COLUMN]] == ["delay"]
        assert [m["kind"] for m in copy[v.MARK_COLUMN]] == ["delay", "duplication"]
        # The copy follows the delayed delivery, not the reference ingestion.
        assert main["created_at"] < copy["created_at"]
        assert strip(copy) | {"created_at": main["created_at"]} == strip(main)


def test_absence_drops_the_record_but_never_one_another_record_supersedes() -> None:
    reference = mixed_reference()
    variant = run(reference, profile("absence", 1.0))
    ids = {row.get("id") or row.get("observation_id") for row in variant.rows}
    superseded = reference.superseded()
    assert superseded
    absent = {entry.original_record_id for entry in applied(variant, "absence")}
    assert absent == {rec.record_id for rec in reference.records} - superseded
    assert ids == superseded
    for row in variant.rows:
        assert row.get("supersedes") in (None, *ids)
    assert all(entry.rule == "absence.not_delivered" for entry in variant.ledger)


def test_association_ambiguity_clears_the_vehicle_and_lists_same_tenant_candidates() -> None:
    reference = mixed_reference()
    variant = run(reference, profile("association_ambiguity", 1.0, candidates=2))
    entries = applied(variant, "association_ambiguity")
    transactions = [rec for rec in reference.records if rec.spec.association]
    unresolved = [rec for rec in transactions if rec.entity_id is None]
    assert unresolved and len(entries) == len(transactions) - len(unresolved)
    for entry in entries:
        candidates = entry.details["candidates"]
        assert len(candidates) == 2 and entry.details["original_value"] in candidates
        assert set(candidates) <= set(VEHICLES[entry.tenant_id])
        assert entry.details["field"] == "vehicle_id"
    for row in variant.rows:
        if row.get("entity_type"):
            assert row["vehicle_id"] is None
    # Telemetry has no resolvable reference: none is selected, none changed.
    assert all(entry.record_type != r.TELEMETRY_TYPE for entry in variant.ledger)
    decoys = {tuple(e.details["candidates"]) for e in entries}
    assert len(decoys) > 4  # drawn per record, not one fixed decoy per tenant
    wide = run(reference, profile("association_ambiguity", 1.0, candidates=5))
    for entry in wide.ledger:  # never more candidates than the tenant has vehicles
        assert entry.details["candidates"] == sorted(VEHICLES[entry.tenant_id])


def test_resolution_inconsistency_reassigns_to_another_vehicle_of_the_same_tenant() -> None:
    reference = mixed_reference()
    variant = run(reference, profile("resolution_inconsistency", 1.0))
    entries = applied(variant, "resolution_inconsistency")
    assert entries
    rows = by_record(variant)
    for entry in entries:
        assigned = entry.details["assigned_value"]
        assert assigned != entry.details["original_value"]
        assert assigned in VEHICLES[entry.tenant_id]
        assert rows[entry.original_record_id][0]["vehicle_id"] == assigned
    assert len({e.details["assigned_value"] for e in entries if e.tenant_id == TENANTS[0]}) > 1


def test_a_tenant_with_one_vehicle_has_no_association_anomaly() -> None:
    reference = r.ReferenceSet.of([r.transaction_record(fuel(TENANTS[0], n)) for n in range(5)])
    variant = run(reference, profile("association_ambiguity", 1.0),
                  profile("resolution_inconsistency", 1.0))
    assert variant.ledger == ()


def test_revision_appends_a_valid_superseding_record_and_respects_the_chain() -> None:
    reference = mixed_reference()
    variant = run(reference, profile("revision", 1.0, reversal_share=0.5))
    entries = applied(variant, "revision")
    final_or_superseded = {rec.record_id for rec in reference.records
                           if rec.row.get("kind") in ("declined", "reversal")
                           or rec.record_id in reference.superseded()}
    assert final_or_superseded
    assert {e.original_record_id for e in entries}.isdisjoint(final_or_superseded)
    kinds = {e.details["revision_kind"] for e in entries}
    assert kinds == {"reversal", "correction"}
    originals = {rec.record_id: rec for rec in reference.records}
    for entry in entries:
        main, revision = by_record(variant)[entry.original_record_id]
        typed = validate_transaction(as_entity(revision))
        assert typed.id == entry.details["revision_record_id"]
        assert typed.supersedes == entry.original_record_id
        assert typed.reported_at >= originals[typed.supersedes].ingested_at - HOUR
        assert typed.ingested_at >= datetime.fromisoformat(main["created_at"])
        if typed.kind == "reversal":
            assert typed.amount_minor == main["amount_minor"]
            assert typed.occurred_at >= datetime.fromisoformat(main["occurred_at"])
        else:
            assert typed.amount_minor != main["amount_minor"]
            assert typed.amount_minor == entry.details["amount_minor"]
            assert abs(typed.amount_minor / main["amount_minor"] - 1) <= 0.2 + 1e-4
            assert typed.occurred_at == datetime.fromisoformat(main["occurred_at"])
    superseded = [row["supersedes"] for row in variant.rows if row.get("supersedes")]
    assert len(superseded) == len(set(superseded))  # TX-3: superseded at most once


def test_reversal_share_decides_the_revision_kind() -> None:
    reference = many_fuel(40)
    reversals = run(reference, profile("revision", 1.0, reversal_share=1.0))
    corrections = run(reference, profile("revision", 1.0, reversal_share=0.0))
    assert {e.rule for e in reversals.ledger} == {"revision.reversal"}
    assert {e.rule for e in corrections.ledger} == {"revision.correction"}


def test_a_correction_never_repeats_the_amount() -> None:
    reference = r.ReferenceSet.of([r.transaction_record(fuel(TENANTS[0], n, amount=1))
                                   for n in range(20)])
    variant = run(reference, profile("revision", 1.0, reversal_share=0.0,
                                     max_adjustment=0.01))
    assert {e.details["amount_minor"] for e in variant.ledger} == {2}


# --- rates, interaction, provenance and integrity --------------------------------------


@pytest.mark.parametrize("kind", ANOMALY_KIND_ORDER)
def test_configured_rates_are_met_on_a_large_sample(kind: str) -> None:
    reference = many_fuel(4000)
    item = profile(kind, 0.2, overrides=(a.ScopedRate(a.AnomalyScope(tenants={TENANTS[1]}),
                                                      0.05),))
    chosen = set(v.selection(reference, plan(item), SOURCE)[kind])
    for tenant, rate in ((TENANTS[0], 0.2), (TENANTS[1], 0.05)):
        eligible = [rec for rec in reference.records if rec.tenant_id == tenant]
        share = sum(rec.key in chosen for rec in eligible) / len(eligible)
        assert abs(share - rate) < 4 * math.sqrt(rate * (1 - rate) / len(eligible)), (tenant,
                                                                                    share)


def test_absence_suppresses_every_other_kind_and_ambiguity_suppresses_inconsistency() -> None:
    reference = many_fuel(300)
    everything = tuple(profile(kind, 1.0 if kind != "absence" else 0.3)
                       for kind in ANOMALY_KIND_ORDER)
    variant = run(reference, *everything)
    absent = {e.record_key for e in applied(variant, "absence")}
    assert 0 < len(absent) < 300
    for entry in variant.ledger:
        if entry.record_key in absent and entry.kind != "absence":
            assert (entry.status, entry.suppressed_by) == ("suppressed", "absence")
            assert entry.rule == f"{entry.kind}.suppressed"
        elif entry.kind == "resolution_inconsistency":
            assert (entry.status, entry.suppressed_by) == ("suppressed",
                                                           "association_ambiguity")
        else:
            assert entry.status == "applied"
    present = [rec for rec in reference.records if rec.key not in absent]
    assert len(variant.rows) == 3 * len(present)  # delivered row, redelivery, revision
    summary = variant.summary()
    assert summary["absence"] == {"applied": len(absent), "suppressed": 0}
    assert summary["resolution_inconsistency"] == {"applied": 0, "suppressed": 300}
    assert summary["delay"] == {"applied": len(present), "suppressed": len(absent)}


def test_every_deviation_from_the_reference_is_declared() -> None:
    reference = mixed_reference()
    variant = run(reference, *ALL)
    ledger = {entry.anomaly_id: entry for entry in variant.ledger}
    references = {rec.key: rec for rec in reference.records}
    seen_keys = set()
    for row in variant.rows:
        marks = row[v.MARK_COLUMN]
        for mark in marks:
            entry = ledger[mark["anomaly_id"]]
            assert entry.status == "applied" and entry.mark() == mark
        if not marks:
            key = row.get("id") or f"{row['observation_id']}#{row['delivery']}"
            assert strip(row) == references[key].row  # untouched: equal to its reference
            seen_keys.add(key)
    for rec in reference.records:
        declared = {e.kind for e in variant.ledger if e.record_key == rec.key
                    and e.status == "applied"}
        if rec.key not in seen_keys:
            assert declared - {"duplication", "revision"}, rec.key
    absent = {e.record_key for e in applied(variant, "absence")}
    delivered_keys = {
        row.get("id") or f"{row['observation_id']}#{row['delivery']}" for row in variant.rows
        if not any(m["kind"] in ("duplication", "revision") for m in row[v.MARK_COLUMN])}
    assert delivered_keys == set(references) - absent


def test_profiles_introduce_no_undeclared_integrity_violation() -> None:
    reference = mixed_reference()
    variant = run(reference, *(profile(kind, 0.3) for kind in ANOMALY_KIND_ORDER))
    ids, keys = set(), []
    for row in variant.rows:
        tenant = row["tenant_id"]
        vehicle = row.get("vehicle_id")
        assert vehicle is None or vehicle in VEHICLES[tenant]  # FLEET-R1
        if row.get("entity_type"):
            validate_transaction(as_entity(row))  # identity, kind, FLEET-T4, ingestion
            ids.add(row["id"])
            duplicate = any(m["kind"] == "duplication" for m in row[v.MARK_COLUMN])
            if not duplicate:
                keys.append(row["id"])
        else:
            assert row["ingested_at"] >= row["observed_at"]
    assert len(keys) == len(set(keys))  # a repeated id is always a declared redelivery
    for row in variant.rows:
        if row.get("supersedes"):
            assert row["supersedes"] in ids


def test_the_manifest_fragment_records_plan_reference_and_variants() -> None:
    reference = mixed_reference()
    config = load_fleet_config({"seed": 776, "anomalies": {"delay": 0.2, "revision": 0.1}})
    variants = v.config_variants(config, reference)
    assert sorted(variants) == ["combined", "delay", "revision"]
    built = a.plan_from_config(config)
    fragment = v.anomaly_manifest(reference, built, config.seed, variants)
    json.dumps(fragment)
    assert fragment["plan_fingerprint"] == a.fingerprint(built)
    assert fragment["reference_sha256"] == reference.sha256()
    assert [item["variant"] for item in fragment["variants"]] == ["combined", "delay",
                                                                 "revision"]
    combined = fragment["variants"][0]
    assert combined["profiles"] == ["delay", "revision"]
    assert combined["variant_sha256"] == variants["combined"].sha256()
    assert combined["rows"] == len(variants["combined"].rows)
    assert variants["delay"].manifest()["plan_fingerprint"] == a.fingerprint(built.only("delay"))
    assert variants["combined"].seed == 776
    assert variants["delay"].ledger == tuple(e for e in variants["combined"].ledger
                                             if e.profile_id == "delay")
    assert all(json.dumps(entry.as_row()) for entry in variants["combined"].ledger)


def test_the_document_states_the_contract() -> None:
    text = DOC.read_text()
    for kind in ANOMALY_KIND_ORDER:
        assert f"`{kind}`" in text
    for rule in ("delay.ingested_later", "duplication.redelivered", "absence.not_delivered",
                 "association_ambiguity.unresolved", "resolution_inconsistency.reassigned",
                 "revision.reversal", "revision.correction", "<kind>.suppressed"):
        assert f"`{rule}`" in text
    for heading in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7."):
        assert heading in text
    readme = (DOC.parent / "README.md").read_text()
    assert "[anomalies.md](anomalies.md) | #776" in readme
