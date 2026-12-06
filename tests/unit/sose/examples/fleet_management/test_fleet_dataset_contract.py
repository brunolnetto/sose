"""Fleet dataset configuration, identity and manifest contract (#770)."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from sose.core.identity import deterministic_id
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.config import (
    PROFILES,
    FleetConfigError,
    FleetDatasetConfig,
    load_fleet_config,
)
from sose.examples.fleet_management.dataset import (
    FleetManifestError,
    build_fleet_manifest,
    export_path,
    parse_fleet_manifest,
    verify_fleet_dataset,
)
from sose.export import run_id

V1 = Path(__file__).resolve().parents[5] / "docs/examples/fleet-management/dataset-v1"


def _doc() -> dict:
    return json.loads((V1 / "fleet_manifest.json").read_text(encoding="utf-8"))


def _read(path: str) -> bytes:
    return (V1 / path).read_bytes()


def _error(data: dict) -> str:
    with pytest.raises(FleetConfigError) as info:
        load_fleet_config(data)
    return str(info.value)


# --- configuration ------------------------------------------------------------------


def test_the_default_configuration_is_the_small_test_profile() -> None:
    config = FleetDatasetConfig(seed=7)
    assert config.scale() == PROFILES["test"]
    assert config.population.vehicles == 2
    assert config.end_at - config.start_at == timedelta(days=1)


def test_the_seed_is_required() -> None:
    assert "seed: Field required" in _error({})


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"seed": -1}, "seed: Input should be greater than or equal to 0"),
        ({"seed": 1, "profile": "huge"}, "unknown profile 'huge'"),
        ({"seed": 1, "profile": 3}, "unknown profile 3"),
        ({"seed": 1, "start_at": "2026-01-05T00:00:00"}, "start_at: Input should have timezone"),
        ({"seed": 1, "generator_version": 2}, "generator_version 2 is not supported"),
        ({"seed": 1, "schema_version": "2.0"}, "schema_version '2.0' is not supported"),
        ({"seed": 1, "duration": "P400D"}, "duration must be > 0 and at most 366 days"),
        ({"seed": 1, "duration": "PT0S"}, "duration must be > 0"),
        ({"seed": 1, "telemetry": {"sample_interval": "P2D"}}, "shorter than duration"),
        ({"seed": 1, "telemetry": {"sample_interval": "PT0.5S"}}, "telemetry.sample_interval"),
        ({"seed": 1, "anomalies": {"clone_tag": 0.1}}, "unknown anomalies ['clone_tag']"),
        ({"seed": 1, "anomalies": {"x": 0.0}}, "anomalies.x: Input should be greater than 0"),
        ({"seed": 1, "colour": "red"}, "colour: Extra inputs are not permitted"),
        ({"seed": 1, "population": {"tenants": 0, "fleets_per_tenant": 1,
                                    "vehicles_per_fleet": 1, "drivers_per_fleet": 1}},
         "population.tenants: Input should be greater than or equal to 1"),
        ({"seed": 1, "population": {"tenants": 1000, "fleets_per_tenant": 100,
                                    "vehicles_per_fleet": 100, "drivers_per_fleet": 1}},
         "10000000 vehicles; the v1 contract allows at most 1000000"),
    ],
)
def test_invalid_configuration_fails_early_with_a_clear_message(data: dict, message: str) -> None:
    error = _error(data)
    assert error.startswith("invalid Fleet dataset configuration: ")
    assert message in error


def test_every_bad_field_is_reported_at_once() -> None:
    error = _error({"seed": -1, "colour": "red"})
    assert "seed:" in error and "colour:" in error


def test_a_non_mapping_is_rejected() -> None:
    with pytest.raises(ValueError):
        FleetDatasetConfig.model_validate("seed=1")


def test_explicit_scale_overrides_the_profile() -> None:
    population = {"tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 3,
                  "drivers_per_fleet": 3}
    config = load_fleet_config({"seed": 1, "profile": "small", "population": population})
    assert config.population.vehicles == 6
    assert config.duration == PROFILES["small"].duration


def test_start_at_is_normalized_to_utc() -> None:
    local = load_fleet_config({"seed": 1, "start_at": "2026-01-05T02:00:00+02:00"})
    assert local == load_fleet_config({"seed": 1, "start_at": "2026-01-05T00:00:00+00:00"})


@pytest.mark.parametrize("name", sorted(PROFILES))
def test_profiles_change_scale_never_process_parameters(name: str) -> None:
    config = load_fleet_config({"seed": 11, "profile": name})
    assert config.scale() == PROFILES[name]
    baseline = load_fleet_config({"seed": 11}).process_parameters()
    assert config.process_parameters() == baseline
    assert set(baseline) == {"version", "generator_version", "schema_version", "seed",
                             "start_at", "anomalies"}


def test_a_profile_cannot_carry_process_parameters() -> None:
    profile = PROFILES["test"].model_dump()
    with pytest.raises(ValueError, match="Extra inputs"):
        type(PROFILES["test"]).model_validate({**profile, "seed": 3})


def test_the_reference_profile_is_the_300_customer_preset() -> None:
    reference = PROFILES["reference_300"]
    assert reference.population.tenants == 300
    samples_per_channel_per_day = reference.population.vehicles * (
        timedelta(days=1) // reference.telemetry.sample_interval
    )
    assert samples_per_channel_per_day == 21_600_000


# --- identity -----------------------------------------------------------------------


def test_identities_follow_the_documented_recipes() -> None:
    config = FleetDatasetConfig(seed=7)
    digest = hashlib.sha256(identity.canonical_config_json(config).encode()).hexdigest()
    dataset = deterministic_id("sose.fleet.dataset", 1, digest)
    job = deterministic_id("sose.fleet.job", dataset, 0)
    assert identity.config_sha256(config) == digest
    assert identity.fleet_dataset_id(config) == dataset
    assert identity.fleet_job_id(dataset, 0) == job
    assert identity.fleet_run_id("sose", job) == run_id("sose", job, "fleet_management")
    assert identity.tenant_id(dataset, 0) == deterministic_id("sose.fleet.tenant", dataset, 0)


def test_the_canonical_config_json_is_sorted_and_compact() -> None:
    text = identity.canonical_config_json(FleetDatasetConfig(seed=7))
    assert text == json.dumps(json.loads(text), sort_keys=True, separators=(",", ":"))


@pytest.mark.parametrize(
    "change", [{"seed": 8}, {"profile": "small"}, {"start_at": "2026-02-01T00:00:00Z"},
               {"duration": "PT12H"}],
)
def test_any_configuration_change_is_a_new_dataset(change: dict) -> None:
    base = load_fleet_config({"seed": 7})
    assert identity.fleet_dataset_id(load_fleet_config({"seed": 7, **change})) != (
        identity.fleet_dataset_id(base)
    )


def test_equal_configurations_have_equal_identities() -> None:
    explicit = load_fleet_config({"seed": 7, **PROFILES["test"].model_dump(mode="json")})
    assert identity.fleet_dataset_id(explicit) == identity.fleet_dataset_id(
        FleetDatasetConfig(seed=7)
    )


def test_shards_and_tenants_are_distinct_and_indices_are_checked() -> None:
    dataset = identity.fleet_dataset_id(FleetDatasetConfig(seed=7))
    assert identity.fleet_job_id(dataset, 0) != identity.fleet_job_id(dataset, 1)
    assert identity.tenant_id(dataset, 0) != identity.tenant_id(dataset, 1)
    with pytest.raises(ValueError, match="shard"):
        identity.fleet_job_id(dataset, -1)
    with pytest.raises(ValueError, match="tenant_index"):
        identity.tenant_id(dataset, -1)


# --- manifest -----------------------------------------------------------------------


def test_the_fixture_configuration_matches_the_manifest() -> None:
    config = load_fleet_config(json.loads(_read("config.json")))
    manifest = parse_fleet_manifest(_doc())
    assert manifest.config == config
    assert manifest.seed == 7 and manifest.anomalies == ()


def test_the_fixture_manifest_round_trips_and_verifies() -> None:
    manifest = parse_fleet_manifest(_doc())
    assert manifest.to_dict() == _doc()
    verify_fleet_dataset(manifest, _read)


def test_build_reproduces_the_fixture_manifest() -> None:
    parsed = parse_fleet_manifest(_doc())
    built = build_fleet_manifest(parsed.config, parsed.exports, parsed.counts, parsed.producer)
    assert built == parsed


def _mutated(path: tuple, value: object) -> dict:
    doc = copy.deepcopy(_doc())
    target = doc
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return doc


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("contract",), "other", "contract must be"),
        (("contract_version",), "2.0", "unsupported contract_version"),
        (("contract_version",), "one", "malformed Fleet manifest"),
        (("fleet_dataset_id",), "0" * 36, "fleet_dataset_id does not recompute"),
        (("config_sha256",), "0" * 64, "config_sha256 does not match"),
        (("seed",), 8, "differ from the configuration"),
        (("schema_version",), "1.1", "differ from the configuration"),
        (("generator", "rng_mode"), "legacy", "differ from the configuration"),
        (("anomalies",), ["clone_tag"], "differ from the configuration"),
        (("config", "seed"), -1, "malformed Fleet manifest"),
        (("exports",), [], "shards 0..N-1"),
        (("exports", 0, "shard"), 1, "shards 0..N-1"),
        (("exports", 0, "job_id"), "job", "job_id does not recompute"),
        (("exports", 0, "run_id"), "run", "run_id does not recompute"),
        (("exports", 0, "path"), "/abs/manifest.json", "path must follow"),
        (("exports", 0, "manifest_sha256"), "x", "must be a SHA-256"),
        (("exports", 0, "unknown"), 1, "malformed Fleet manifest"),
        (("counts", "entity.fleet_vehicle"), -1, "non-negative"),
        (("producer", "exported_at"), "2026-12-06", "no wall-clock field"),
    ],
)
def test_an_invalid_manifest_is_refused(path: tuple, value: object, message: str) -> None:
    with pytest.raises(FleetManifestError, match=message.replace(".", r"\.")):
        parse_fleet_manifest(_mutated(path, value))


def test_a_missing_field_is_refused() -> None:
    doc = _doc()
    del doc["counts"]
    with pytest.raises(FleetManifestError, match="malformed"):
        parse_fleet_manifest(doc)


def _verify_with(manifest_doc: dict, files: dict[str, bytes]) -> None:
    manifest = parse_fleet_manifest(manifest_doc)
    verify_fleet_dataset(manifest, lambda path: files.get(path) or _read(path))


def _export_files(edit) -> tuple[dict, dict[str, bytes]]:
    doc = _doc()
    ref = doc["exports"][0]
    export = json.loads(_read(ref["path"]))
    edit(export)
    raw = (json.dumps(export, indent=2) + "\n").encode()
    ref["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    return doc, {ref["path"]: raw}


def test_verification_refuses_a_changed_export_manifest() -> None:
    doc = _doc()
    raw = _read(doc["exports"][0]["path"]) + b" "
    with pytest.raises(FleetManifestError, match="manifest_sha256 does not match"):
        _verify_with(doc, {doc["exports"][0]["path"]: raw})


def test_verification_refuses_an_invalid_export_manifest() -> None:
    doc, files = _export_files(lambda export: export.update(contract="other"))
    with pytest.raises(FleetManifestError, match="contract must be"):
        _verify_with(doc, files)


def test_verification_refuses_an_export_of_another_domain() -> None:
    def other_domain(export: dict) -> None:
        export["run"]["domain_name"] = "mro"
        export["run"]["run_id"] = run_id("sose", export["run"]["job_id"], "mro")
        export["export_id"] = deterministic_id("sose.export", export["run"]["run_id"], 1, 24)
        for entry in export["datasets"]:
            entry["dataset_id"] = deterministic_id(
                "sose.export.dataset", export["run"]["run_id"], entry["name"], 1
            )
            entry["batch_id"] = deterministic_id("sose.export.batch", entry["dataset_id"], 24)

    doc, files = _export_files(other_domain)
    with pytest.raises(FleetManifestError, match="does not belong to this shard"):
        _verify_with(doc, files)


def test_verification_refuses_a_changed_dataset_file() -> None:
    doc = _doc()
    directory = str(Path(doc["exports"][0]["path"]).parent)
    with pytest.raises(FleetManifestError, match="content_sha256 does not match"):
        _verify_with(doc, {f"{directory}/entity.fleet_vehicle.jsonl": b"{}\n"})


def test_verification_refuses_wrong_counts() -> None:
    doc = _mutated(("counts", "entity.fleet_vehicle"), 3)
    with pytest.raises(FleetManifestError, match="counts do not match"):
        _verify_with(doc, {})


def test_export_path_follows_the_export_layout() -> None:
    assert export_path("r", 3) == "sose_export/v1/run_id=r/next_tick=3/manifest.json"


def test_the_manifest_model_is_frozen() -> None:
    manifest = parse_fleet_manifest(_doc())
    with pytest.raises(dataclasses.FrozenInstanceError):
        manifest.seed = 1  # type: ignore[misc]
