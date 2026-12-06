# Fleet workload mode (v1)

- **Status:** Implemented. Opt-in. Not registered in a catalog; exported by
  [export.md](export.md) (#777); telemetry is generated with the job engine's random source
  ([telemetry.md](telemetry.md) section 9, #774) and runs are checked by the batch
  validator ([validation.md](validation.md), #775); no fuel or toll generation.
- **Issue:** #772 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/domain_config.py` (job configuration),
  `definition.py` (the `DomainDefinition`), `workload_chart.py` (the trip request),
  `workload.py` (the reconciler), `workload_checks.py` (invariants),
  `workload_truth.py` (ground truth)
- **Builds on:** [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md),
  TRD-0007 and the workload contracts #697 to #699; the [population](population.md)
  (#771), the [quantities](quantities.md) (#773), the lifecycles of #764 to #768 and
  the [scenarios and reactions](scenarios.md) (#769)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_workload_contract.py`,
  `tests/integration/sose/workload/test_fleet_workload.py`

## 1. Job and modes

`definition.definition` is the Fleet `DomainDefinition`. A `SimulationJob` is built
from it directly. Its configuration, `FleetDomainConfig`, maps the dataset contract
(#770) onto `DomainConfig`: `random_seed` is the dataset `seed`, `start_at` its
`start_at`, and `profile` and `population` choose the population. `dataset()` returns
the `FleetDatasetConfig`. The only process parameter is `interruption_delay`
(default one hour).

| Mode | How | What a job records |
|---|---|---|
| canonical | `job.initialize(config)` | the population at `start_at`; its ticks change nothing |
| workload | `job.initialize(config, workload=spec)` | the population, then one trip request per arrival, served as below |

No configuration field is runtime mutable: the sampled branches are keyed by the tick
(#761), so a new seed or tick step is a new job. The workload accepts no attribute and
no `decisions` override (section 4).

## 2. Cases and identities

The workload case is a **trip request** (`fleet_trip_request`). The workload driver
(#697) creates request `i` with its deterministic case identity, as durable scheduled
work, and its `arrive` command moves it from `pending` to `waiting` at its arrival
time. Its chart then has `dispatch` (it records `tenant_id`, `vehicle_id`, `trip_id`),
`serve` and `fail`, all facts, none sampled.

Routing and trip identity follow from the index alone. Vehicle `k` of a tenant is
staffed by driver `k` for the whole run (assignment ordinal `k`); a vehicle without a
driver of its ordinal is not staffed. With `S` staffed vehicles in tenant and ordinal
order, request `i` goes to staffed vehicle `i mod S` as its trip `i div S`, so its
trip identity is `trip_id(vehicle, i div S)` (#766).

## 3. One reconciliation

Each reconciliation runs at a tick boundary, through the job's `Engine` on the
composed registry (Fleet plus MRO), in this order:

1. **Reactions:** `triage_fault`, `maintain_after_fault` and `return_to_service` for
   every staffed vehicle, the vehicle rules of `reconcile_fleet` (#769). Its
   breakdown rule runs in step 5, once, for the trip that caused it.
2. **MRO:** for every work order Fleet raised, MRO's own chart events, as the
   scenarios' `mro` step sends them: `release` and `start` a tick after it was
   raised, `complete` once its seeded `maintenance_duration` (#773) has passed,
   `close` once the vehicle is back in service.
3. **Staffing:** `create_assignment` and `activate_assignment` for every staffed
   vehicle that has no assignment in force.
4. **Requests,** in arrival order:
   - a waiting request is dispatched (`plan_trip`, `start_trip`) once its vehicle is
     `assigned` and the previous request routed to it is settled;
   - a dispatched trip takes its next sampled branch (`advance_trip`) once its seeded
     duration (`trip_quantities`, #773) has passed, or `interruption_delay` after an
     interruption or a resumption;
   - a completed trip serves the request; an aborted trip reports the breakdown
     (`react_to_breakdown`) at the next tick, which fails the request.

Reactions answer only causes of an earlier instant (PREC-10), so a breakdown moves one
step per tick: fault reported, triage, work order, MRO work, return to service.
Steps are quantized by `tick_step` (TRD-0007, section 3.4).

## 4. Randomness and the #698 decision points

Fleet adds no random-number generator. Arrivals are the driver's draws, keyed by the
workload seed. Durations are the quantity model's draws (#773), and branches are the
#761 runtime's draws: `Engine.choose_transition` with the charts' own weights, keyed by
the root seed, the entity, its state, the decision scope and the tick, as in the
scenarios. Both use the job's `CounterRandomSource(random_seed)`.

The trip and vehicle decision points (`trip_progress`, `trip_interruption`,
`fault_triage`) are **not** declared as `WorkloadSupport.decision_points`. The #698
layer samples a choice on the workload case itself: it binds the case's chart, keys
the draw by the case's `workload_index` and counts decisions by commands on the case.
Fleet's branches are taken on trips and vehicles, which are not workload cases and
whose lifecycles (#764 to #768) already execute their branches through the #761
runtime. Using #698 here would mean a second path for the same branch. This is the
blocking gap the issue asks to record: #698 has no decision on an aggregate other
than the case. Until it has one, `decisions` overrides are refused and the weights
are the charts' own.

## 5. Invariants and ground truth

`workload_checks.check_job(job)` returns, per check, `(holds, first violation)`:

| Check | Holds when |
|---|---|
| `history` | `check_history` (#769) finds no violation in any tenant |
| `requests_follow_routing` | a request that left `waiting` names its routed tenant, vehicle and trip, and the trip is recorded |
| `outcomes_follow_trips` | served means completed, failed means aborted with its breakdown reaction recorded, and a dispatched trip is neither planned nor cancelled |
| `every_trip_has_its_request` | every trip belongs to exactly one request |
| `vehicle_order` | a request is dispatched no earlier than the previous request routed to its vehicle is settled |

`workload_truth.assess_job(job, rule)` returns the domain-neutral claims of
`sose.workload.ground_truth.assess_job` (INVARIANT claims, arrival count, offered load
ineligible: no service model), then one MECHANISTIC share claim per candidate of each
branch, counted from the stored transitions:

| Branch | Expected shares | Eligible when |
|---|---|---|
| `trip_progress` | `complete` 0.9, `interrupt` 0.1 | `min(n p, n (1 - p)) >= min_expected` |
| `trip_interruption` | `resume` 0.8, `abort` 0.2 | as above |
| `fault_triage` | `clear_fault` 0.55 / 0.95, `request_maintenance` 0.40 / 0.95, `write_off` 0 | every triage was under an open assignment (so `write_off` is disabled), and as above |

The tolerance is `z` binomial standard deviations (`StatisticalRule`, fixed before the
run). In workload mode every assignment stays open, so the triage claim is always
derivable; with too few faults it is ineligible, never failed. A biased draw fails the
`trip_progress` claim (integration test).

## 6. Restart, replay and crashes

Every step is idempotent at its tick: requests and trips are identified by the index,
every command is keyed and consumed once, and the lifecycles complete a step
interrupted between two aggregates. The integration tests show, on memory, SQLite
incremental and PostgreSQL, that a run restarted at every trigger, or stopped and
resumed on a reopened store, or replayed, equals an uninterrupted run byte for byte,
and that a crash after any of eight steps, recovered at the same trigger, does too.

## 7. Not in v1

- No fuel or toll generation. Anomalies (#776) are applied at export
  ([export.md](export.md), #777). Telemetry is not
  written by the run: `workload_telemetry.job_telemetry` regenerates it from the stored
  trips ([telemetry.md](telemetry.md), section 9).
- No catalog registration; no `decisions` override (section 4).
- No transfers, assignment ends, scheduled maintenance or write-offs: assignments stay
  open for the whole run.
