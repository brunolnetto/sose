"""Identities of a Fleet dataset (#770, ``dataset.md`` section 4).

Every identity is a ``deterministic_id`` over logical parts. The run identity is
the canonical export's ``run_id`` recipe, unchanged; Fleet adds only the dataset,
job and tenant recipes, whose kinds are never renamed (ADR-0011, item 5).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from uuid import uuid5

from sose.core.encoding import encode_deterministic_parts
from sose.core.identity import SOSE_NAMESPACE, deterministic_id
from sose.export import encode_row, run_id

from .config import FleetDatasetConfig

DOMAIN_NAME = "fleet_management"
FLEET_CONTRACT_MAJOR = 1


def canonical_config_json(config: FleetDatasetConfig) -> str:
    """The resolved configuration as canonical JSON (sorted keys, compact, UTF-8)."""
    return encode_row(config.model_dump(mode="json"))


def config_sha256(config: FleetDatasetConfig) -> str:
    return hashlib.sha256(canonical_config_json(config).encode("utf-8")).hexdigest()


def fleet_dataset_id(config: FleetDatasetConfig) -> str:
    """Identity of the dataset: the contract major and the resolved configuration.

    The configuration holds the seed, generator version, schema version and every
    scale and anomaly parameter, so changing any of them is a new dataset.
    """
    return deterministic_id("sose.fleet.dataset", FLEET_CONTRACT_MAJOR, config_sha256(config))


def fleet_job_id(dataset: str, shard: int) -> str:
    """The SOSE job that generates shard ``shard`` of the dataset (v1 uses shard 0)."""
    if shard < 0:
        raise ValueError("shard must be >= 0")
    return deterministic_id("sose.fleet.job", dataset, shard)


def fleet_run_id(store_namespace: str, job_id: str) -> str:
    """The canonical export run identity of a Fleet job (export contract section 4)."""
    return run_id(store_namespace, job_id, DOMAIN_NAME)


def tenant_id(dataset: str, tenant_index: int) -> str:
    """Tenant ``tenant_index`` (0-based) of the dataset; independent of sharding."""
    if tenant_index < 0:
        raise ValueError("tenant_index must be >= 0")
    return deterministic_id("sose.fleet.tenant", dataset, tenant_index)


def _scoped(kind: str, tenant: str, ordinal: int) -> str:
    if ordinal < 0:
        raise ValueError("ordinal must be >= 0")
    return deterministic_id(kind, tenant, ordinal)


def fleet_id(tenant: str, ordinal: int) -> str:
    """Fleet ``ordinal`` (0-based) of a tenant (#771)."""
    return _scoped("sose.fleet.fleet", tenant, ordinal)


def vehicle_id(tenant: str, ordinal: int) -> str:
    """Vehicle ``ordinal`` (0-based, over the whole tenant) of a tenant (#771).

    Scoped by the tenant, not by the fleet (specification, section 4.3), so a change
    of how a tenant's vehicles are split over its fleets never renames a vehicle.
    """
    return _scoped("sose.fleet.vehicle", tenant, ordinal)


def maintenance_id(vehicle: str, ordinal: int) -> str:
    """Maintenance link ``ordinal`` (0-based, over the vehicle) of a vehicle (#768).

    The identity of the Fleet-side association of one MRO work order with the
    vehicle, not of the work order: the work order keeps its MRO identity
    (specification, section 4.10).
    """
    return _scoped("sose.fleet.maintenance", vehicle, ordinal)


def driver_id(tenant: str, ordinal: int) -> str:
    """Driver ``ordinal`` (0-based, over the whole tenant) of a tenant (#771)."""
    return _scoped("sose.fleet.driver", tenant, ordinal)


def assignment_id(tenant: str, ordinal: int) -> str:
    """Assignment ``ordinal`` (0-based, over the whole tenant) of a tenant (#764).

    Scoped by the tenant and the assignment ordinal (specification, section 4.5), not
    by the vehicle or the driver, so a transfer never renames an earlier assignment.
    """
    return _scoped("sose.fleet.assignment", tenant, ordinal)


def trip_id(vehicle: str, ordinal: int) -> str:
    """Trip ``ordinal`` (0-based, over the vehicle) of a vehicle (#766).

    Scoped by the vehicle and the trip ordinal (specification, section 4.6), not by
    the assignment, so the trips of a vehicle are numbered across its assignments.
    """
    return _scoped("sose.fleet.trip", vehicle, ordinal)


def _external(kind: str, tenant: str, source: str, external_id: str) -> str:
    if not source or not external_id:
        raise ValueError("source and external_id must not be empty")
    return deterministic_id(kind, tenant, source, external_id)


def fuel_transaction_id(tenant: str, source: str, external_id: str) -> str:
    """The fuel transaction ``external_id`` reported by ``source`` to a tenant (#767).

    Scoped by the tenant (specification, section 4.8) and keyed by the reporting card
    issuer and its own record identifier, so a redelivered record has the same
    identity and a correction, which the issuer reports as a new record, has another.
    """
    return _external("sose.fleet.fuel_transaction", tenant, source, external_id)


def toll_transaction_id(tenant: str, source: str, external_id: str) -> str:
    """The toll transaction ``external_id`` posted by toll operator ``source`` (#767)."""
    return _external("sose.fleet.toll_transaction", tenant, source, external_id)


_OBSERVATION_KIND = "sose.fleet.telemetry_observation"


def telemetry_observation_ids(vehicle: str, channel: str) -> Callable[[int], str]:
    """``telemetry_observation_id`` of one vehicle and channel, by ordinal.

    The same recipe with the encoding of the fixed parts computed once: telemetry
    makes one identity per record, millions per simulated day.
    """
    if not channel:
        raise ValueError("channel must not be empty")
    prefix = encode_deterministic_parts(_OBSERVATION_KIND, vehicle, channel)

    def observation_id(ordinal: int) -> str:
        if ordinal < 0:
            raise ValueError("ordinal must be >= 0")
        return str(uuid5(SOSE_NAMESPACE, (prefix + encode_deterministic_parts(ordinal)).hex()))

    return observation_id


def telemetry_observation_id(vehicle: str, channel: str, ordinal: int) -> str:
    """Telemetry sample ``ordinal`` (0-based, over the vehicle) of one channel (#774).

    ``deterministic_id("sose.fleet.telemetry_observation", vehicle, channel, ordinal)``:
    scoped by the vehicle, the channel and the sample ordinal (specification, section
    4.7). A redelivered (duplicated) observation keeps its identity.
    """
    if not channel:
        raise ValueError("channel must not be empty")
    if ordinal < 0:
        raise ValueError("ordinal must be >= 0")
    return deterministic_id(_OBSERVATION_KIND, vehicle, channel, ordinal)
