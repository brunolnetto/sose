# Fleet fuel and toll transactions (v1)

- **Status:** Implemented. Not wired into a workload or an export yet (#772, #777).
- **Issue:** #767 (child of #759, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/transactions.py` (records, validation,
  histories, derived correlations), `transaction_ingest.py` (reports, money and volume
  conversion, recording through the `Engine`), `identity.py` (`fuel_transaction_id`,
  `toll_transaction_id`), `vocabulary.py` (`CURRENCY_EXPONENTS`, `FUEL_PRODUCTS`)
- **Builds on:** the [specification](specification.md) (#762, sections 4.8, 4.9, 6 and
  11), the [entities](entities.md) (#763), the
  [assignment history](assignment-history.md) (#764), the
  [trip lifecycle](trip-lifecycle.md) (#766) and the [quantities](quantities.md) (#773)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_transactions.py`,
  `tests/integration/sose/examples/fleet_management/test_fleet_transactions_dispatch.py`

A fuel transaction is what a card issuer recorded about a fuel purchase. A toll
transaction is what a toll operator posted about a passage. Both are observed
evidence: immutable records that a third party reported, appended to the tenant
aggregate. Neither has a StateChart. Neither is a payment, a fuel consumption or a
trip.

## 1. Records

`fleet_fuel_transaction` (`FleetFuelTransaction`) and `fleet_toll_transaction`
(`FleetTollTransaction`) share these attributes:

| Attribute | Meaning |
|---|---|
| `tenant_id` | The owner (FLEET-R1). |
| `kind` | What the record reports (section 3). |
| `source` | Who reported it: the card issuer or the toll operator. Provenance. |
| `external_id` | The source's own identifier of the record. Provenance, and the natural key with `source`. |
| `supersedes` | The record that this reversal or correction supersedes. `null` for an original record. |
| `vehicle_id` | The vehicle the record is attributed to. `null` when the reported reference did not resolve (section 5). |
| `amount_minor` | The amount in integer minor units of `currency`. |
| `currency` | The tenant's currency (ISO 4217). |
| `occurred_at` | When the purchase or passage happened in the simulated world. |

A fuel transaction also has:

| Attribute | Meaning |
|---|---|
| `recorded_at` | When the issuer recorded it. |
| `driver_id` | The driver, when the card identifies one; otherwise `null`. |
| `card_ref` | The card reference as reported. |
| `station` | The station label as reported. |
| `fuel_type` | The product sold: `gasoline`, `ethanol` or `diesel`. `flex` is a vehicle capability, not a product. |
| `volume_ml` | The quantity sold, in integer millilitres. |

A toll transaction also has:

| Attribute | Meaning |
|---|---|
| `posted_at` | When the operator posted it. |
| `tag_ref` | The tag or plate the operator read. |
| `toll_point` | The toll point label as reported. |

A toll transaction has no `trip_id`, and neither record has a tank level
(specification 4.8 and 4.9).

Identity:

- `fuel_transaction_id = deterministic_id("sose.fleet.fuel_transaction", tenant_id, source, external_id)`;
- `toll_transaction_id = deterministic_id("sose.fleet.toll_transaction", tenant_id, source, external_id)`.

The identity is scoped by the tenant (specification 8.1). It is keyed by the
reporter's own identifier, not by an ordinal, so a record that is delivered again has
the same identity. `validate_transaction` recomputes the identity. It checks every
attribute, the empty `state`, the kind rules of section 3 and the timestamps of
section 2.

## 2. Units, money and timestamps

- **Money:** `amount_minor` is an integer number of minor units, always with its
  `currency`. This is the `sose.accounting` convention (`amount_minor`, an exponent
  for each currency). `vocabulary.CURRENCY_EXPONENTS` gives BRL, USD and EUR an
  exponent of 2. `minor_units(amount, currency)` converts a decimal amount, such as
  `quantities.fuel_purchase(...).amount`, through `sose.accounting.effects.to_minor_units`.
  An amount with more decimals than the currency allows is refused, not rounded. The
  currency must be the tenant's, and no amount is converted (ambiguity 7).
- **Volume:** `volume_ml` is an integer number of millilitres. `millilitres(volume_l)`
  converts litres exactly. `transactions.UNITS` names the unit of every stored
  quantity.
- **Sign:** stored amounts and volumes are positive. A reversal withdraws its amount,
  and `signed_amount_minor` gives that amount negated.
- **Timestamps:** every instant is a timezone-aware ISO-8601 string in logical time.
  There are three timestamps, and each one is explicit:
  - `occurred_at`: the fact;
  - `recorded_at` or `posted_at`: the third party's record of it;
  - the ingestion instant: the record's `created_at`, which is the engine's `now`
    when Fleet recorded it (`ingested_at`). It is also the `occurred_at` of the
    record's event.

  `occurred_at <= recorded_at` (or `posted_at`) is FLEET-T4. The third party's
  instant must also be at or before the ingestion instant, so a record cannot be
  ingested before it was reported. Both rules are enforced.

## 3. Kinds and the correction policy

| Kind | Type | Reports | Amount and volume | Supersedes |
|---|---|---|---|---|
| `purchase` | fuel | fuel was sold | required | nothing |
| `declined` | fuel | the issuer refused a purchase, so nothing was sold | `null` (an amount that was not recorded is never zero) | nothing |
| `charge` | toll | a toll was charged | required | nothing |
| `reversal` | both | the source withdraws a record in full | equal to the superseded record's | one record |
| `correction` | both | the source replaces a record's values | its own, complete | one record |

**Policy: immutable records and a supersession chain.**

- **TX-1 (immutable):** a recorded transaction is never rewritten or deleted. Fleet
  writes no attribute of a recorded transaction.
- **TX-2 (corrections are new records):** a reversal or a correction is a new record
  with its own `external_id`. Its `supersedes` names the record it replaces. The
  superseded record keeps its values.
- **TX-3 (a chain):** a record is superseded at most once. `declined` and `reversal`
  records are not superseded. So the records of one fact form one chain: the
  original first, then each record that supersedes the one before it. To correct a
  corrected fact, the source supersedes the latest correction. The superseding
  record must be of the same type and tenant. It is reported at or after the record
  it supersedes. A reversal also occurs at or after it.
- **TX-4 (derived status):** `TransactionHistory` reads a chain. Its `status` is
  `recorded`, `corrected`, `reversed` or `declined`. `effective` is the record whose
  values stand: the latest record, or `null` when the fact was declined or reversed.
  Nothing is stored on the superseded record.
- **TX-5 (idempotent ingestion):** recording the same report again returns the
  stored record and writes nothing. The same `source` and `external_id` with other
  values are refused, because a change is a correction (TX-2).
- **TX-6 (duplicates are kept):** a source can post one fact twice under two
  `external_id` values. Both records are kept as evidence. `duplicates()` groups the
  standing facts whose effective records report the same values (`fact()`). This
  grouping is a derived projection. The source resolves a duplicate by reversing one
  of the records, after which the group disappears and both records remain.

The issue's lifecycle words map onto this model. Initiation, authorization and
settlement are not Fleet's: they are the payment lifecycle of Cards & Payments
(specification 10.3). Fleet sees only what the issuer reports:

- a confirmed purchase is a `purchase`;
- a rejected one is a `declined` record;
- a reversal is a `reversal`;
- a correction is a `correction`.

## 4. Recording

`record_fuel_transaction(engine, FuelReport(...))` and
`record_toll_transaction(engine, TollReport(...))` record one report at the engine's
logical `now`. Before anything is written, they check:

- the tenant exists, and the currency is the tenant's;
- an attributed vehicle and a reported driver belong to the tenant (FLEET-R1);
- the attributed vehicle existed at `occurred_at` and was not retired before it
  (FLEET-T3);
- the rules of sections 2 and 3.

The record and one event are written in one transaction. The event is
`fleet.fuel_transaction_recorded` or `fleet.toll_transaction_recorded`. Its key is
`("fleet.transaction", record_id, "recorded")`, and its payload holds the kind,
source, `external_id` and `supersedes`. Its causation is the step passed as
`caused_by`. Its correlation id is the identity of the fact's original record, so
the records of one fact are correlated with each other and never with a trip.

Recording a transaction writes no other entity and no other event. No vehicle,
assignment or trip changes. No fuel level or consumption is created. Soft rules are
not enforced, for example a fuel type the vehicle does not use, or a volume above the
tank capacity (FLEET-P1).

## 5. Unresolved and derived references

- **Vehicle:** `vehicle_id` is `null` when the source's card, tag or plate reference
  did not resolve to a vehicle of the tenant. The reported reference (`card_ref`,
  `tag_ref`) is kept. Such a record is valid and is listed by `unattributed()`. The
  source can resolve the attribution later with a `correction`. Fleet never invents
  one. An attribution that is wrong but resolves (a shared card, ambiguity 3) is
  kept as reported.
- **Trip (derived, specification 6.4):** `correlate_trip(persistence, record)`
  applies the trip correlation rule of #766 (`trip.trip_at`) at `occurred_at`. The
  result has one of three statuses:
  - `trip`: the trip of the attributed vehicle whose interval contains the instant;
    `FleetTrip.moving_at` tells whether the vehicle was moving or interrupted then;
  - `no_trip`: no trip contains it, for example a toll outside a known trip
    (ambiguity 5, FLEET-P3 is soft);
  - `unattributed`: the vehicle did not resolve. `candidates` lists the tenant's trips
    that contain the instant, and none is chosen.
- **Driver (derived):** `correlate_assignment(persistence, record)` returns the
  assignment of the attributed vehicle that was in force at `occurred_at`
  (`assignment.effective_at`). It is empty when there is no such assignment or no
  vehicle. That assignment's driver is the derived driver. It is never written into
  `driver_id`, which holds only what the card reported.

## 6. Evidence, not consumption

A fuel transaction is not fuel consumption (specification rule 6.2.1, ambiguity 4).
There is no `FuelConsumption` record in v1. When consumption is modelled, it comes
from the vehicle's own evidence, such as the fuel-level telemetry of #774. It is
never created because a purchase exists. The tests check that recording a purchase
leaves every vehicle, trip and assignment unchanged and adds exactly one record and
one event.

## 7. Replay, retry and restart

- **Replay:** a whole history recorded again writes nothing (TX-5).
- **Fresh run:** recording the same reports on a fresh store at the same logical
  instants gives the same entities and events.
- **Restart:** a new `Engine` on a reopened store continues the history.
- **Crash:** the record and its event are one transaction. A crash before commit
  leaves neither, and a retry records both once.

The integration tests check all four on memory, SQLite and PostgreSQL.

## 8. Not in v1

- No workload that generates purchases or tolls from trips (#772), and no export
  dataset (#777).
- No partial reversal, no reversal of a reversal, and no currency conversion.
- No payment authorization, settlement or reconciliation (Cards & Payments).
- Concurrent writers that supersede the same record are not arbitrated. As for
  assignments and trips, one writer per tenant is assumed.
