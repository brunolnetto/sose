# Fleet population: tenants, fleets, vehicles and drivers (v1)

- **Status:** Implemented. Run by the workload mode ([workload.md](workload.md), #772)
  and exported with a workload run ([export.md](export.md), #777).
- **Issue:** #771 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/` (`population.py`, `vocabulary.py`,
  `factories.py`, identity recipes in `identity.py`)
- **Builds on:** the [dataset contract](dataset.md) (#770) and the
  [specification](specification.md) (#762)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_population.py`

The population is a pure function of a validated `FleetDatasetConfig`. It creates the
configured entities of section 4.1 to 4.4 of the specification: tenants, fleets,
vehicles and drivers. It creates no assignment, trip, telemetry or transaction. A vehicle
is saved in the initial state of its lifecycle, `available` (#765); later states come only
from `Engine` transitions.

## 1. Sizing

`config.population` gives the tenant count and the mean fleets per tenant, vehicles
per fleet and drivers per fleet. The totals are always kept exactly:

| Total | Value |
|---|---|
| tenants | `tenants` |
| fleets | `tenants * fleets_per_tenant` |
| vehicles | `fleets * vehicles_per_fleet` |
| drivers | `fleets * drivers_per_fleet` |

`plan_population(config)` splits the totals over the tenants:

1. Each tenant has a size rank `0..tenants-1`. Ranks sort the tenants by a
   `CounterRandomSource` draw keyed by `tenant_id` (stream `population`, mechanism
   `tenant_size_rank`), ties by tenant index.
2. Each tenant has an integer weight `round(10^9 * (rank + 1) ^ -tenant_skew)`, at
   least 1 (Zipf).
3. Every tenant gets one fleet; the remaining fleets are split by weight. Every fleet
   gets one vehicle and one driver; the remaining vehicles and drivers are split over
   the tenants by weight.
4. Inside a tenant, vehicles and drivers are split evenly over its fleets (the
   difference between two fleets is at most one). A driver's home fleet is the fleet
   it is counted in.

Each split is the largest-remainder method on integers, ties to the lower index, so
it gives the same result on every machine.

`tenant_skew = 0` (the default, and every profile) gives every tenant exactly the
means. A larger `tenant_skew` moves fleets, vehicles and drivers to the top-ranked
tenants and keeps the totals; with `reference_300` and `tenant_skew = 1` the largest
tenant has more than fifty times the vehicles of the smallest. `tenant_skew` is at
most 4. The canonical configuration JSON omits it while it is 0, so it changes no
existing `config_sha256` (dataset contract, section 6).

`validate_plan` checks the totals, the tenant indexes `0..N-1` and that no tenant or
fleet is empty.

## 2. Identities

| Entity | Identity | Entity type |
|---|---|---|
| Tenant | `tenant_id` (dataset contract, section 4) | `fleet_tenant` |
| Fleet | `deterministic_id("sose.fleet.fleet", tenant_id, fleet_ordinal)` | `fleet_fleet` |
| Vehicle | `deterministic_id("sose.fleet.vehicle", tenant_id, vehicle_ordinal)` | `fleet_vehicle` |
| Driver | `deterministic_id("sose.fleet.driver", tenant_id, driver_ordinal)` | `fleet_driver` |

Ordinals are 0-based inside the tenant: fleets in order, then the vehicles (and
drivers) of fleet 0, fleet 1, and so on. Vehicle and driver identities are scoped by
the tenant, not by the fleet (specification, section 4.3). Every identity depends on
the tenant, and so on the dataset: two tenants or two datasets never share one.

`generate_tenant(config, plan)` builds one tenant from its plan alone, so generating
the tenants in any order, or only some of them, gives the same records.

## 3. Configured attributes

Each attribute is a `CounterRandomSource(config.seed)` draw on stream `population`,
keyed by the entity's identity and named by mechanism. No process-global random state
is used.

| Entity | Attributes | Mechanisms |
|---|---|---|
| Tenant | `currency` (BRL, USD or EUR), `size_rank` | `currency` |
| Fleet | none | none |
| Vehicle | `fleet_id`, `vehicle_class`, `fuel_type`, `plate`, `vin`, `initial_odometer_km` | `vehicle_class`, `fuel_type`, `plate`, `vin` (draws 0 and 1), `initial_odometer` |
| Driver | `home_fleet_id`, `licence_class` (B, C or E) | `licence_class` |

Vehicle classes, their weights, licence class, tank capacity and fuel types are in
`vocabulary.py`. Plates and VINs are synthetic configured attributes, not keys, and
need not be unique (specification, section 8.1). Labels, tank capacity and the
licence class a vehicle requires are pure functions of the ordinal or the vehicle
class, so they are derived by the entity classes and not stored ([entities.md](entities.md),
#763). Renaming an attribute or a mechanism changes generated data.

## 4. Persistence and tenant isolation

`persist_population(persistence, population, at)` saves one typed entity
([entities.md](entities.md)) per record in one unit of work, with `id` the Fleet identity, `created_at = updated_at = at` (logical
time, normally `config.start_at`), an empty state, and the attributes above plus
`tenant_id` and `ordinal`. Saving the same population again is idempotent.

Before saving, every entity is validated ([entities.md](entities.md), section 3) and
`check_tenant_isolation` enforces FLEET-R1: identities are unique, every
entity's tenant exists, a tenant entity is its own `tenant_id`, and every `fleet_id`
or `home_fleet_id` points to a fleet of the same tenant.

`tenant_entities(persistence, tenant_id, entity_type=None)` is the owner-qualified
read: it returns only the entities whose `tenant_id` is the given tenant.

## 5. Scale

| Profile | Tenants | Fleets | Vehicles | Drivers |
|---|---|---|---|---|
| `test` | 1 | 1 | 2 | 2 |
| `small` | 5 | 10 | 100 | 120 |
| `reference_300` | 300 | 600 | 15 000 | 18 000 |

Profiles change only these counts. `test` and `small` are generated in unit tests;
`reference_300` is planned in unit tests and generates in about a second.
