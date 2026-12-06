# Fleet entities: tenant, fleet, vehicle and driver (v1)

- **Status:** Implemented. Run by the workload mode ([workload.md](workload.md), #772)
  and exported with a workload run ([export.md](export.md), #777).
- **Issue:** #763 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/entities.py`; persistence and reads in
  `factories.py`
- **Builds on:** the [specification](specification.md) (#762), the
  [dataset contract](dataset.md) (#770) and the [population](population.md) (#771)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_entities.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_entity_persistence.py`

The four configured entities of the specification (sections 4.1 to 4.4) are typed
`sose.domain.entity.Entity` classes, as in the other example domains. The population
(#771) creates them; this document fixes what each one stores, how it is identified,
validated, persisted and read.

## 1. Entity types

| Class | `entity_type` | Stored attributes | Derived (properties, never stored) |
|---|---|---|---|
| `FleetTenant` | `fleet_tenant` | `tenant_id`, `ordinal`, `currency`, `size_rank` | `label` |
| `FleetFleet` | `fleet_fleet` | `tenant_id`, `ordinal` | `label` |
| `FleetVehicle` | `fleet_vehicle` | `tenant_id`, `ordinal`, `fleet_id`, `vehicle_class`, `fuel_type`, `plate`, `vin`, `initial_odometer_km` | `tank_capacity_l`, `required_licence_class` |
| `FleetDriver` | `fleet_driver` | `tenant_id`, `ordinal`, `licence_class`, optional `home_fleet_id` | `label` |

A stored attribute is a configured value that cannot be recomputed from other
attributes: the owner, the natural key, a reference or a seeded draw. A value that is
a pure function of stored attributes is not stored (specification, section 6.2):

- `label` is `Customer 00001`, `Fleet 001` or `Driver 000001`: the 1-based ordinal.
- `tank_capacity_l` and `required_licence_class` are the vehicle class's row of
  `vocabulary.VEHICLE_CLASSES`.

Validation refuses a stored derived value as an unknown attribute. The specification
lists tank capacity and labels as configured attributes; in v1 they are configured
through the vehicle class and the ordinal. If a later issue draws them per entity,
they become stored attributes and leave this list.

Not modelled in v1: the driver licence validity interval of specification 4.4. Its
dates need a seeded distribution and a rule for assignments (#764, #773).

## 2. Identity and keys

| Key | Definition |
|---|---|
| Identity | `entity.id`, the `identity.py` recipe over `(tenant_id, ordinal)`; for a tenant, `tenant_id` itself, recomputed from `(fleet_dataset_id, ordinal)` when the dataset is known. Recipes: [dataset.md](dataset.md), section 4. |
| Alternate key | `(entity_type, tenant_id, ordinal)`, unique because the identity recomputes from it. |
| Not keys | `plate`, `vin`, labels (specification, section 8.1). |

`validate_entity(entity, dataset=None)` recomputes the identity and refuses an entity
whose `id` does not match. Identities never depend on the fleet a vehicle or driver is
in, on generation order, on the shard, or on the store.

## 3. Validation

`validate_entity` returns the typed entity, or raises `FleetEntityError` when:

- the type is not one of the four, an attribute is missing, an attribute is unknown
  (a derived value included), or an attribute is invalid: `tenant_id` and references
  non-empty strings, `ordinal`, `size_rank` and `initial_odometer_km` non-negative
  integers, `currency`, `vehicle_class`, `fuel_type` and `licence_class` from the
  vocabulary, `plate` the Mercosur layout `LLLNLNN`, `vin` 17 VIN characters (no I, O
  or Q);
- a vehicle's fuel type is not one its class uses;
- the entity has a state while its type has no lifecycle, or a vehicle's state is not
  a state of the [vehicle lifecycle](vehicle-lifecycle.md);
- the identity does not recompute.

`check_entities(entities, dataset=None)` validates every entity, then applies the
tenant-isolation check of [population.md](population.md), section 4 (FLEET-R1):
unique identities, an existing tenant, and `fleet_id` and `home_fleet_id` pointing to
a fleet of the same tenant. A reference to an entity of another type is unknown.

## 4. Lifecycle and DomainRegistry

Only the vehicle has a lifecycle: its operational status, the `VehicleChart` of
[vehicle-lifecycle.md](vehicle-lifecycle.md) (#765). Tenants, fleets and drivers have
none (specification, section 7). `LIFECYCLE_TYPES` is `("fleet_vehicle",)` and
`build_registry()` registers `VehicleChart` for it, so `registry.supports(entity_type)`
is true for `fleet_vehicle` only. `initial_state(entity_type)` gives the creation state:
a vehicle is saved in `available`, every other entity with an empty `state`.

## 5. Persistence and tenant isolation

`persist_population` builds the typed entities, runs `check_entities` with the
population's `fleet_dataset_id`, and saves them in one unit of work; nothing is saved
if one fails. Saving again is idempotent.

| Read | Result |
|---|---|
| `tenant_entities(persistence, tenant_id, entity_type=None)` | the tenant's entities, typed, in type then ordinal order |
| `tenant_entity(persistence, tenant_id, entity_type, entity_id)` | the typed entity, or `None` if it does not exist or another tenant owns it |

Adapters other than memory return plain `Entity` objects; `as_fleet_entity` converts
one to its class. Two datasets can share one store: their tenant identities differ,
so every identity under them differs too. The integration test round-trips a
population on memory, SQLite and PostgreSQL.

## 6. Fixtures

`fixture_population(seed=0, profile="test", **population)` returns a validated
configuration and its population, with population fields overridden by keyword (for
example `tenants=2`). It uses only `CounterRandomSource` draws, so a small population
for a test needs no data file and no process-global random state.
