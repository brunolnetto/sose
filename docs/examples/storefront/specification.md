# Storefront — Reference specification

**Status: executable reference domain, admitted by `metric_domain_catalog()` (see [README](README.md)).**

Issue #737, a child of #711. The metric plan is #704 and
[`metric-catalog-derivation.md`](../../architecture/metric-catalog-derivation.md).
The code is in `src/sose/examples/storefront/`.

## 1. Purpose and scope

The domain models the demand side of an online store: what a shopper does in a
visit, and what the storefront does with the order the visit places. It is the
process behind the four ecommerce metrics no SOSE domain could derive
(conversion, cart add, cart abandonment, checkout completion), and it also
derives the order counts and values, the return rate and three process metrics
of its own.

**Inside the slice**

- a session (one visit) with product views, one step at a time;
- a cart created by the first add, with adds and removals;
- a checkout that quotes the cart, **reserves** each line against the SKU's
  sellable allocation, and makes **one payment authorization attempt**;
- the order placed by an authorized payment;
- what becomes of the order on the storefront's side: a **cancellation** with a
  reason inside the cancellation window, its hand-over to fulfilment, the
  delivery notice, and a **return** with a reason inside the return window;
- business exceptions: a shopper who leaves (with a cart, or during payment), a
  declined payment, a refused reservation (`out_of_stock`, `delisted`), a
  cancellation after hand-over (refused), a session timeout.

**Outside the slice, and the bridges to it**

| Concern | Owner | Bridge |
|---|---|---|
| picking, packing, shipping, invoicing, cash collection | `order_to_cash` (sales order, invoice), `warehouse_fulfillment` | the order's `release` hands it over: its id, session, lines, merchandise value and units are what an `order_to_cash` sales order is `submitted` with. The storefront then only waits for the delivery notice (`deliver`), which here comes after an **assumed** `delivery_lead_time`, never from a simulated fulfilment. Opt-in (#1025): `release_handoff.publish_releases` turns each `release` into a `storefront.order_released` boundary message that `warehouse_fulfillment` with `storefront_intake` receives and ships, in parts (see its [README](../warehouse-fulfillment/README.md#storefront-orders-opt-in)); the delivery notice is still assumed |
| physical stock, replenishment, the stock of returned goods | `warehouse_management` (inventory), `p2p` | each SKU's `allocation` is an exogenous input: the units the inventory owner makes sellable here. Reservations are soft holds against it; a return does not raise it |
| capture, settlement, chargebacks, refunds | `cards_payments`, `order_to_cash` | the storefront records the authorization request (`amount_minor`) and the provider's answer, nothing after it |
| the product master | `warehouse_management` / catalogue owner | the storefront owns its listings (price, listed or delisted), keyed by SKU. An opt-in brand and category tree (#1022) are the catalogue owner's data, configured as exogenous inputs and recorded on the listing as given |
| traffic acquisition | marketing funnel (#733) | a workload visit carries a `traffic_source` label for attribution joins; it changes no behaviour. Opt-in (#1024, `campaign_contacts`, section 5.5): a visit records the campaign contacts that led to it, each with the campaign identity `marketing_funnel` exports (`campaign_key`, `channel`) and its instant, and an order is linked to the contacts that precede it. The link between the domains is that exported identity: no message and no shared store. Attribution weights are computed downstream (ADR-0023) |
| customer accounts | `storefront` (maintainer decision on #1021) | opt-in, workload mode only (`accounts`, section 13): a visit may sign in to an account the storefront owns; `order_to_cash` refers to it by a boundary message (ADR-0006) when composed, which is not implemented yet. Without accounts, visits are anonymous |

## 2. Operational story

A shopper arrives and a **session** starts at the next planning boundary with a
first product view. From then on the shopper acts once every `step_interval`
(a **step**): views another product, adds the product last viewed to the cart,
removes a line, starts a checkout, or leaves.

The first add creates the **cart**. A checkout **quotes** the cart at the listed
prices and tries to **reserve** every line at once. If every SKU is listed and
has enough unreserved allocation, the units are held and the checkout awaits
payment; otherwise it is **refused** (`out_of_stock` or `delisted`), the cart
reopens and nothing is held. At the next step the shopper submits the payment
(or leaves): the provider **authorizes** or **declines** it. A decline ends the
checkout, frees its units and reopens the cart; the shopper may try again. An
authorization places the **order**, commits the units to it, converts the cart
and ends the session.

The order then stays `placed` for the `cancellation_window`. A shopper who
cancels does so `cancel_after` the placement, with a reason, and the units are
released. Otherwise the order is **released** to fulfilment when the window
ends (its units are transferred), is **delivered** after the delivery lead
time, and is either **closed** when the `return_window` ends or, if the shopper
returns it, gets a **return request** (with a reason) `return_after` the
delivery and is **returned** after the `return_transit`.

## 3. Domain entities

### StorefrontSku (`storefront_sku`)

**Responsibility:** a listing: `sku_key`, `unit_price_minor`, `allocation`;
`listed` until `delisted`. When the catalog is configured (#1022), seeding
classifies it once (`classify`, `listed` to `listed`) with the catalog owner's
`brand` and `category_id`, each written only when set. **Does not own:** stock
levels or movements, nor the master product data: brand and category come from
the catalog owner, as the allocation comes from the inventory owner.

### StorefrontCategory (`storefront_category`)

**Responsibility (opt-in, #1022):** one node of the configured category tree:
`category_key` and `parent_category_id` (the parent's entity id, null for a
root). Seeding publishes every node (`drafted` to `published`), parents before
children, so the export carries the whole tree and every parent reference
resolves to an exported row. A configuration without categories or brands
records no category and no classification, and its data is unchanged.

### StorefrontSession (`storefront_session`)

**Responsibility:** one visit: its shopper key (the scripted key, or the workload
case), `started_at`, and its product views (`views`, `last_viewed`). Its
`start`, `view` and `end` transitions are the observed visit times.

### StorefrontCart (`storefront_cart`)

**Responsibility:** the session's cart, created by the first add: `lines`
(`[sku, quantity]`, in order of first add), the checkouts opened for it, and the
order it was converted into. Outcomes: `converted` or `abandoned`.

### StorefrontCheckout (`storefront_checkout`)

**Responsibility:** one checkout attempt: the quoted `lines`
(`[sku, quantity, unit_price_minor]`), `merchandise_value_minor`, `units`, and
its outcome: `completed`, `unavailable` (stock reason), `declined` (decline
reason) or `abandoned`.

### StorefrontReservation (`storefront_reservation`)

**Responsibility:** the hold of one checkout line on one SKU's allocation:
`held`, then `committed` to the order and `transferred` at hand-over, or
`released`.

### StorefrontPayment (`storefront_payment`)

**Responsibility:** the one authorization request of a checkout (`amount_minor`)
and the provider's answer: `authorized` or `declined` (reason).

### StorefrontOrder (`storefront_order`)

**Responsibility:** the placed order: session, checkout, lines, merchandise value,
units, `placed_at`; its storefront lifecycle and the cancellation or return
reason. With the opt-in delivery promise (#1023), an order placed with a promise
carries `promised_delivery_at`, never before `placed_at`; an order without one has
no such attribute (`null` in the export, never a default). The column is declared
`emit="when_observed"` (#1041) and turned on by `delivery_promise` (#1067): a run
with promises has the column at every cut, a run without promises has no
`promised_delivery_at` column. **Does not own:**
shipment, invoice, payment capture or refund.

### StorefrontAccount (`storefront_account`, opt-in)

**Responsibility:** a customer account of workload mode (#1021): its stable
identity (`account_number` in the configured population) and the holder's
`birth_year`, `null` when missing (never 0). It is created and `registered` by
its first linked visit, before that visit's session starts, and never changes
afterwards. A linked session and the orders it places carry its `account_id`.
With the opt-in closure (#1061) a later visit may `close` it (section 5.3); a
closed account keeps its identity and every reference to it.

`account_id` on `storefront_session` and `storefront_order` is declared
`emit="when_observed"` (#1041): an identifier with its meaning in the bindings when
accounts are on, at every cut (#1067), `null` for a guest, and no column at all in a
run without accounts. `storefront_session.closed_account_id` is emitted the same
way when `accounts.closed_account_visits` is `"leave"`.

### StorefrontAccountRevision (`storefront_account_revision`, opt-in)

**Responsibility:** one version of an account's `region` and `segment`, with
its `revision` number (from 1), its `cause` (`registration`, `region_change`,
`segment_change`, or with the opt-in checkout change of #1061
`checkout_region_change`, `checkout_segment_change`) and the `visit_id` that
caused it (for a checkout change, the visit whose order was placed then). It takes effect at its
logical instant and is superseded when the next revision takes effect. The last
revision of a closed account `end`s at the closure instead.

### StorefrontReturn (`storefront_return`, opt-in)

**Responsibility:** one return request of an order in workload mode with the
opt-in item returns (#1023): its `order_id`, its `return_number` within the order
(1 or 2). It carries no totals: units and refund due per return are sums of its
lines, derived downstream (ADR-0023). It is
`requested` at the instant it is created and `received` after `return_transit`. **Does not own:**
the refund payment, which belongs to `cards_payments`.

### StorefrontReturnLine (`storefront_return_line`, opt-in)

**Responsibility:** one order item of a return: the item is (`order_id`, `line`),
`line` being the 0-based position in the order's `lines`, the identity the
`storefront.order_released` contract carries (#1025). It records the `sku`, the
returned `quantity`, the `unit_price_minor` the item was ordered at, the
`refund_due_minor` (at most `quantity` × `unit_price_minor`) and the `reason`,
`null` when none was given. Keyed by its return and its line; `received` with
its return.

### StorefrontCampaignContact (`storefront_campaign_contact`, opt-in)

**Responsibility:** one campaign contact that led to a workload visit, with the
opt-in campaign contacts (#1024): the `campaign_key` and `channel` of the
campaign as `marketing_funnel` exports its `marketing_campaign`, the
`contacted_at` instant, the `visit_id`, `session_id` and `account_id` (`null`
for a guest), its `sequence` within the visit (1-based, in time order) and its
`touch`: `arrival` for the contact that brought the visit, at its session
start, `prior` for an earlier one. Keyed by its visit and sequence; `recorded`
when the visit's session starts. **Does not own:** the campaign, its budget and
its spend (`marketing_funnel`).

### StorefrontOrderContact (`storefront_order_contact`, opt-in)

**Responsibility:** the link of an order to one contact that preceded it: its
`order_id` and `contact_id`, with the contact's `campaign_key`, `channel` and
`contacted_at` copied for the join. Keyed by the pair; `linked` at the order's
first transition (`release` or `cancel`), so it is exported only with its order.
It carries no weight: which contact gets credit is the consumer's
attribution model.

### Workload visit (`storefront_workload_visit`)

**Responsibility:** one arrival of workload mode and its sampled decisions
(section 5.2). Metrics never read it.

## 4. Persistent data model / ERD

### 4.1 Business entities ERD

```mermaid
erDiagram
    SESSION ||--o| CART : "fills (first add)"
    CART ||--o{ CHECKOUT : "is checked out by"
    CHECKOUT ||--o{ RESERVATION : "holds one per line"
    SKU ||--o{ RESERVATION : "allocation is held by"
    CHECKOUT ||--o| PAYMENT : "makes one attempt"
    CHECKOUT ||--o| ORDER : "places"
    ACCOUNT ||--o{ SESSION : "signs in (opt-in)"
    ACCOUNT ||--o{ ORDER : "account_id (opt-in)"
    ACCOUNT ||--|{ ACCOUNT_REVISION : "region and segment over time"
    CATEGORY |o--o{ CATEGORY : "parent of (opt-in)"
    CATEGORY |o--o{ SKU : "classifies (opt-in, at most one)"
    ORDER ||--o{ RETURN : "returned by item (opt-in, at most two)"
    RETURN ||--|{ RETURN_LINE : "takes back (order_id, line)"
    SESSION ||--o{ CAMPAIGN_CONTACT : "led to by (opt-in)"
    ORDER ||--o{ ORDER_CONTACT : "preceded by (opt-in)"
    CAMPAIGN_CONTACT ||--o{ ORDER_CONTACT : "links"
```

Relationships are deterministic identities, not foreign keys: a cart is keyed
by its session, a checkout by `(session, step)`, a reservation by
`(checkout, sku)`, a payment and an order by their checkout. Each record also
stores the identifiers it belongs to.

### 4.2 Durable operational ERD

```mermaid
erDiagram
    ORDER ||--o{ SCHEDULED_WORK : "cancel / release / deliver / request_return / receive_return / close"
    RESERVATION ||--o{ SCHEDULED_WORK : "transfer at release, release at cancel"
    SCHEDULED_WORK ||--|| COMMAND : "executes"
    COMMAND ||--o| EVENT : "entity.state_transition"
    COMMAND ||--o| CONSUMED_MARKER : "direct commands, at most once"
    WORKLOAD_CURSOR ||--o{ WORKLOAD_VISIT : "creates (workload mode)"
```

`SimulationPosition` holds the job's logical time. A shopper step's effects are
direct commands dispatched at most once (a consumed marker per command id); an
order's future effects are durable `ScheduledWork` with their `Command`. The
sellable allocation is not a SOSE `Resource`: a shopper never queues for
stock, so availability is derived from the reservation records (section 9).

### 4.3 Persistence ownership

| Business fact | Durable owner |
|---|---|
| session start, views, end | session `start` / `view` / `end` transition events |
| cart contents | cart `lines`, written by the `add_item` / `remove_item` transitions |
| prices and value of a purchase | checkout `lines` and `merchandise_value_minor`, quoted once at checkout |
| units taken from an allocation | reservation records in `held`, `committed` or `transferred` |
| payment answer | payment `authorize` / `decline` events |
| order and its value | order record (`placed_at` = checkout `complete`) |
| category tree (opt-in) | category records, published by their `publish` transition at seeding |
| brand and category of a listing (opt-in) | SKU `brand` / `category_id`, written by its `classify` transition |
| what will happen to an order | `ScheduledWork` + `Command`, written at placement |
| a sampled decision (workload) | the visit's decision transition, consumed once |
| an account and its birth year (opt-in) | account record, `register` transition |
| an account's region and segment at an instant (opt-in) | account revisions: `take_effect` and `supersede` transitions |
| promised delivery date (opt-in) | order `promised_delivery_at`, written at placement |
| items, quantities, refund due and reasons of a return (opt-in) | return and return line records, saved together when the return is requested; `receive` transitions |
| campaign contacts of a visit and their instants (opt-in) | campaign contact records, saved together before the session starts; `record` transitions |
| the contacts that preceded an order (opt-in) | order contact records, `link` transitions at the order's first transition |

## 5. StateCharts

State and event names match `statecharts.py` and `workload_chart.py`. Every
chart refuses an event its state or a guard does not allow: the command raises,
and the entity and the event log are unchanged.

### 5.1 Canonical charts

```mermaid
stateDiagram-v2
    state "storefront_order" as O {
        [*] --> placed
        placed --> cancelled : cancel(reason)
        placed --> released : release
        released --> delivered : deliver
        delivered --> returning : request_return(reason)
        returning --> returned : receive_return
        delivered --> closed : close
    }
```

```mermaid
stateDiagram-v2
    state "storefront_checkout" as C {
        [*] --> started
        started --> awaiting_payment : reserve
        started --> unavailable : reject(reason)
        awaiting_payment --> completed : complete(order_id)
        awaiting_payment --> declined : decline(reason)
        awaiting_payment --> abandoned : abandon
    }
```

| Chart | State | Command | Guard / precondition | Next state | Durable evidence |
|---|---|---|---|---|---|
| sku | listed | delist | — | delisted | delist event |
| sku | listed | classify(brand, category_id) | catalog configured; at seeding only (#1022) | listed | classify event, `brand`, `category_id` |
| category | drafted | publish | at seeding, parents first (#1022) | published | publish event |
| session | scheduled | start | its start boundary | browsing | start event |
| session | browsing | view(sku) | a SKU key | browsing | view event, `views` |
| session | browsing | end | the shopper left, ordered or timed out | ended | end event |
| cart | open | add_item(sku, quantity) | a SKU key and an integer quantity ≥ 1 | open | add_item event, `lines` |
| cart | open | remove_item(sku) | the SKU is a line | open | remove_item event, `lines` |
| cart | open | begin_checkout(checkout_id) | at least one line | checking_out | begin_checkout event |
| cart | checking_out | resume | the checkout was refused or declined | open | resume event |
| cart | checking_out | convert(order_id) | an order id | converted | convert event |
| cart | open, checking_out | abandon | the shopper left | abandoned | abandon event |
| checkout | started | reserve | every line reserved (in one transaction) | awaiting_payment | reserve event, reservations |
| checkout | started | reject(reason) | reason in `out_of_stock`, `delisted` | unavailable | reject event |
| checkout | awaiting_payment | complete(order_id) | an order id | completed | complete event |
| checkout | awaiting_payment | decline(reason) | a decline reason | declined | decline event |
| checkout | awaiting_payment | abandon | the shopper left | abandoned | abandon event |
| payment | requested | authorize / decline(reason) | the provider's answer; a decline reason | authorized / declined | event |
| reservation | held | commit | the order is placed | committed | commit event |
| reservation | held, committed | release | declined, abandoned or cancelled | released | release event |
| reservation | committed | transfer | the order is released | transferred | transfer event |
| order | placed | cancel(reason) | a cancel reason, before release | cancelled | cancel event |
| order | placed | release | the cancellation window ended | released | release event |
| order | released | deliver | the delivery notice | delivered | deliver event |
| order | delivered | request_return(reason) | a return reason, inside the return window | returning | request_return event |
| order | returning | receive_return | the return transit ended | returned | receive_return event |
| order | delivered | close | the return window ended | closed | close event |

Reasons are closed vocabularies (`vocabulary.py`): stock `out_of_stock`,
`delisted`; decline `insufficient_funds`, `suspected_fraud`, `card_expired`;
cancel `changed_mind`, `found_cheaper`, `ordered_by_mistake`; return
`wrong_size`, `damaged`, `not_as_described`, `changed_mind`.

### 5.2 Workload visit chart (`storefront_workload_visit`)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> shopping : arrive
    shopping --> shopping : a decision (below)
    shopping --> departed : depart
```

Decision points, every candidate enabled whenever the point is reached; default
weights, all **assumed**:

| Point | Reached when | Candidates (weight) |
|---|---|---|
| `browse` | the cart has no line | `view_product` 0.55, `add_to_cart` 0.25, `leave` 0.2 |
| `cart` | the open cart has a line | `keep_browsing` 0.25, `add_viewed` 0.1, `remove_item` 0.1, `checkout` 0.35, `abandon_cart` 0.2 |
| `pay` | a checkout awaits payment | `submit_payment` 0.85, `abandon_checkout` 0.15 |
| `authorization` | a payment was submitted (the provider's answer) | `authorize` 0.9, `decline` 0.1 |
| `after_purchase` | an order was placed | `keep_order` 0.82, `cancel_order` 0.06, `return_order` 0.12 |

`[domain.workload.decisions]` can override them. A decision command carries its
step (`visit`), which the chart keeps in `choices` so that a retried step
replays its decisions. No metric reads a decision.

### 5.3 Account charts (opt-in, `account_chart.py`)

Registered only when `accounts` is configured, so canonical runs keep their
chart registry.

```mermaid
stateDiagram-v2
    state "storefront_account" as account {
        [*] --> pending
        pending --> registered : register
        registered --> closed : close
    }
    state "storefront_account_revision" as revision {
        [*] --> rpending
        rpending --> effective : take_effect
        effective --> superseded : supersede
        effective --> ended : end
    }
```

A linked visit, at its first step and before its session starts:

1. draws `account_link` (linked with `link_probability`) and `account_pick`
   (one of `size` accounts, uniform), keyed by the visit's workload index;
2. registers the account if it is new: `birth_year` (missing with
   `birth_year_missing_probability`), `region` and `segment` are drawn on stream
   `storefront.accounts`, keyed by the account number, and revision 1 takes
   effect at the registration;
3. otherwise draws `profile_change` (with `change_probability`),
   `profile_change_kind` (region with `region_change_share`, else segment) and
   `profile_change_value` (another label of that dimension, by weight). A change
   creates the next revision, which takes effect now, and supersedes the current
   one at the same instant. No change is taken when the current revision took
   effect at this instant (one revision per instant), or when the dimension has
   no other label.

So the exported `state_entry` rows of the revisions give each account's region
and segment at any instant from its registration: `entered_at` of `effective`
to `entered_at` of `superseded` (open while current), with no gap and no
overlap. A consumer rebuilds SCD2 versions from them; SOSE builds none.

**Tie rule.** A version is half-open, `[effective, superseded)`. A change takes
effect at the tick boundary where the changing visit takes its first step (or,
at checkout, places its order), and
other sessions of the same account act at that boundary too. A fact of the
account at the instant of a change, such as an order placed at that boundary,
belongs to the **new** version, whatever the order of the events of that
boundary in the event log (an earlier-arrived session may place its order before
the change is recorded). `test_an_order_at_the_instant_of_a_change_belongs_to_the_new_version`
pins it.

**Change at checkout (opt-in, #1061).** With
`accounts.checkout_change_probability` set, a signed-in visit that places its
order draws `checkout_change` in the same step (keyed by its workload index),
then `checkout_change_kind` and `checkout_change_value` as in step 3. A change
creates the next revision, which takes effect at the order's `placed_at`, and
supersedes the current one at the same instant: by the tie rule below, the
order belongs to the new version. No change is taken when a revision of the
account already took effect at that instant (another visit's change or a second
order of the account at the same boundary), so at most one revision begins per
instant. The configuration is refused when no dimension the change may pick
(by `region_change_share`) has a second label of positive weight. A visit that
crashed after creating the revision resumes it.

**Closure (opt-in, #1061, `account_closure.py`).** With
`accounts.closure_probability` set, a visit that picks a registered account it
did not just register draws `account_closure` (keyed by its workload index)
before step 3. Below the probability, the account closes now **only if nothing
of it is still open**: no other session of the account that has not ended, no
order of it outside `cancelled`, `returned` and `closed`, and no return or
return line of those orders not yet `received`. So a return in course prevents
the closure, and every transition of the account's orders and returns happens
at or before it. A closure moves the account to `closed` and `end`s its last
revision at the same instant; no revision follows, and the closed version has
a positive length (the revision that took effect last was made by a visit whose
session or order would still be open). The closing visit, and every later visit
that picks a closed account, continues **as a guest**: its session, order and
campaign contacts carry no account. With `accounts.closed_account_visits`
`"leave"` such a visit leaves instead: its session records the account as
`closed_account_id`, takes no `view` and ends at its first step (a bounce, with
no cart, checkout or order), so a closed account's customer buys nothing more,
with or without an account. `"guest"` (the behaviour when unset) keeps the
guest visit. The choice draws nothing: a leaving visit only skips its own keyed
draws, so no other draw moves. Earlier orders, returns and contacts keep
their `account_id`, so every reference resolves. In the export, the account's
`closed` and the last revision's `ended` state entries carry the closure
instant: the last SCD2 version is closed there. Checking what is open reads the
run's records once (O(state)), only for a visit whose draw falls below the
probability.

### 5.4 Item return charts (opt-in, `return_chart.py`)

Registered only when `item_returns` is configured, so canonical runs keep their
chart registry.

```mermaid
stateDiagram-v2
    state "storefront_return" as ret {
        [*] --> pending
        pending --> requested : request
        requested --> received : receive
    }
    state "storefront_return_line" as line {
        [*] --> lpending
        lpending --> lrequested : request
        lrequested --> lreceived : receive
    }
```

With `item_returns` set, a visit that decides `return_order` takes the `keep`
path (`release`, `deliver`, `close` when the return window ends; the order never
enters `returning`) and returns items instead (`item_returns.py`):

1. Return 1 falls due `cancellation_window` + `delivery_lead_time` +
   `return_after` after the placement, return 2 `second_return_after` later.
   Each is requested at the first planning boundary at or after that time, so
   it follows the delivery and precedes the end of the return window
   (configuration check). Return 2 happens with `second_return_probability`
   (`item_return_second`), and only if some unit is not yet returned.
2. Each item with units not yet returned joins with `line_probability`
   (`return_line:<return>:<line>`); if none does, `return_pick:<return>` picks
   one. Its quantity is uniform among its open units
   (`return_quantity:<return>:<line>`).
3. Its refund due is the price of the returned units, or
   `floor(partial_refund_share × price)` with `partial_refund_probability`
   (`refund_partial:<return>:<line>`), computed exactly (the share read through
   its shortest decimal `repr`, as in `reference-money-semantics.md`), never as
   a float product. Its reason is missing with
   `reason_missing_probability` (`return_reason_missing:<return>:<line>`), else
   drawn from `return_reasons` (`return_line_reason:<return>:<line>`).
4. The return and its lines are saved in one transaction and `request`ed at
   once (a record is `pending` only inside that step; the export carries the
   entities a transition names); their `receive` is scheduled `return_transit`
   later. Only the request must fall inside the return window: the parcel of a
   late return, typically the second, may be received after the order is
   `closed`. This is intended, as a return posted before the deadline arrives
   after it; the order's `close` marks the end of the window, not of its returns.

Every draw is keyed by the visit's workload index (stream `workload/arrivals`),
the return number and the line. With the opt-in delivery promise, an authorized
order draws `promise_missing` (no promise with `missing_probability`) and
`promise_days` (uniform whole days in `days`) at its placement.

Finding due returns reads only the visits that arrived within one session
lifetime and one tick before `now` minus each return's offset (a binary search
over the case index, then a bounded scan), not every order.

The in-SOSE `return_rate` and the net merchandise value proxy (section 14) read
whole-order returns, so they do not count item returns. An item-level return rate,
units returned or refund due per period is computed downstream from the export
(ADR-0023).

### 5.5 Campaign contact charts (opt-in, `contact_chart.py`)

Registered only when `campaign_contacts` is configured, so canonical runs keep
their chart registry.

```mermaid
stateDiagram-v2
    state "storefront_campaign_contact" as contact {
        [*] --> pending
        pending --> recorded : record
    }
    state "storefront_order_contact" as link {
        [*] --> lpending
        lpending --> linked : link
    }
```

With `campaign_contacts` set (`campaign_contacts.py`):

1. Before its session starts (after it signs in, with accounts), a visit draws
   its number of contacts `n` from `count_weights` (`contact_count`); `n = 0`
   leaves it unattributed. Each contact `k` draws its campaign from `campaigns`
   by weight (`contact_campaign:<k>`). Contact `n` (`arrival`) is at the session
   start; each earlier one is `prior_window` × `contact_offset:<k>` before it, in
   whole seconds, and the contacts are numbered in time order. A prior contact
   may predate the run's `start_at`: it is a fact about the visit's past.
2. The contacts are saved in one transaction and `record`ed at once.
3. An order is linked to every contact recorded before its placement by a visit
   of the order's account, or by its own visit for a guest, so an order has
   zero, one or several contacts and campaigns, and no linked contact is later
   than the order (SF-12). The links are saved and `link`ed in the tick of the
   order's first transition (`release` when the cancellation window ends, or
   `cancel`), not at the placement: the export carries the entities a
   transition names, and an order has none before then, so every exported link
   names an exported order. The set is fixed at the placement (a contact counts
   only if it was recorded before it), so linking later changes nothing
   (`contact_links.py`).

The draws are keyed by the visit's workload index (stream `workload/arrivals`)
and the contact number, so other records do not change when contacts are
switched on: a run with contacts holds the records of the same run without them,
plus the contacts and links. Finding the orders to link reads only the visits
that arrived within one session lifetime before each transition's offset, as
the item returns do. Linking an account's order reads the run's contacts once
per tick that links one, an O(state) scan (the boundary publishers read the
event log incrementally since #1042);
a guest's contacts are read by identity.

To join with `marketing_funnel`, configure the same campaigns in both domains
(`ContactCampaign.of(spec)` copies a `CampaignSpec`); the defaults already
match. From an order, `storefront_order_contact.order_id` gives its contacts and
(`campaign_key`, `channel`) the exported `marketing_campaign`. Campaign live
windows are not checked: a contact may name a campaign outside its launch and
end days.

## 6. Process specifications

### 6.1 Happy path (canonical default configuration)

The default script (`config.py`) runs six sessions from 2027-06-07 09:00 UTC with
five-minute steps; times below use the compressed lifecycle of the tests
(cancellation window 30 min, delivery 1 h, return window 2 h).

1. **browser** (09:10): views a tee and a mug and leaves at 09:20. No cart.
2. **abandoner** (09:10): adds a tee and a mug, removes the mug, leaves at
   09:35: the cart is **abandoned** with one tee.
3. **buyer** (09:15): adds two hoodies and a tee, checks out at 09:35 (units
   held), the payment is **declined** (`insufficient_funds`) at 09:40, the units
   are released and the cart reopens. A second checkout at 09:45 is authorized
   at 09:50: the order (14 500 minor units, 3 units) is placed, the session
   ends. The order is released at 10:20, delivered at 11:20, a return is
   requested (`wrong_size`) at 12:20 and received at 12:50.
4. **collector** (09:20): reserves the only poster at 09:30 and orders it at
   09:35; the order is released at 10:05, delivered at 11:05 and closed at 13:05.
5. **latecomer** (09:25): checks out a poster at 09:35, but the collector's
   order holds the only unit: the checkout is **refused** (`out_of_stock`),
   the cart reopens, the scripted payment is inapplicable, and the shopper
   leaves at 09:40 (cart abandoned).
6. **canceller** (09:30): orders three mugs at 09:45 and **cancels**
   (`found_cheaper`) at 09:55; the three units are released.

### 6.2 Sad paths

| Sad path | Trigger | Expected behaviour | Durable truth | Terminal |
|---|---|---|---|---|
| browse only | the shopper leaves with no line | session ends; no cart | end event | session `ended` |
| cart abandoned | leaves with an open cart | cart `abandon` | abandon event | cart `abandoned` |
| checkout abandoned | leaves while payment is awaited | checkout `abandon`, units released, cart abandoned | abandon and release events | checkout `abandoned` |
| payment declined | provider declines | payment and checkout `decline` (reason), units released, cart reopens | decline, release, resume events | checkout `declined`; the shopper may retry |
| out of stock | a line exceeds the unreserved allocation | checkout `reject` (`out_of_stock`), nothing held, cart reopens | reject event; no reservation | checkout `unavailable` |
| SKU delisted | `simulation.delist` before checkout | checkout `reject` (`delisted`) | reject event | checkout `unavailable` |
| order cancelled | shopper cancels inside the window | order `cancel` (reason), units released | cancel and release events | order `cancelled` |
| cancel after hand-over | `cancel` on a released order | refused: entity and log unchanged | — | order unchanged |
| order returned | shopper returns after delivery | `request_return` (reason), `receive_return` | events | order `returned` |
| session timeout | `session_timeout_steps` steps without leaving | the shopper leaves at that step | end event | session `ended` |
| inapplicable scripted step | e.g. a payment after a refused checkout | the shopper gives up and leaves | end event | session `ended` |
| crash inside a step | a process dies after part of a step's effects | the recovered tick re-runs the step; nothing happens twice | deterministic ids, consumed markers | equal to an uninterrupted run |
| crash after a sampled decision (workload) | dies after a decision transition | the retried step replays it and does not decide again | decision command consumed once; `choices` | equal to an uninterrupted run |

## 7. Commands and domain events

| Command | Target | Meaning |
|---|---|---|
| `arrive` | workload visit | the arrival (`pending -> shopping`) |
| decision events (section 5.2) | workload visit | one sampled decision |
| `depart` | workload visit | the visit's session ended |
| every event of section 5.1 | its record | see section 5.1 |

Every transition emits one `entity.state_transition` event with the logical
`occurred_at`, `trigger`, `from_state` and `to_state`. The correlation ID is
the session's flow ID, or the visit ID for decisions.

## 8. Invariants

Checked by `invariants.violations` on persisted records (canonical and workload tests):

- **SF-01** At no time do a SKU's reservations take more units than its allocation.
- **SF-02** Every order has exactly one completed checkout, one authorized
  payment for its value, and a converted cart of its session.
- **SF-03** A cancelled order's units are released; a handed-over order's units
  are transferred; an order is cancelled only before its release (chart guard).
- **SF-04** A session has at most one open checkout; a checkout that did not
  complete holds no unit.
- **SF-05** A step is idempotent: re-running it, or recovering it after a crash,
  gives the records of one uninterrupted run (tested by performing every step twice).
- **SF-06** No metric reads a reason, a decision, or an attribute that says how a
  record ended (tested by stripping them).
- **SF-07** (opt-in accounts) An order linked to an account names a registered
  (or closed) account, the same as its session's, and is not placed before the account's
  creation (`invariants.violations`).
- **SF-08** (opt-in accounts) An account's revisions are numbered 1..n; the first
  takes effect at the registration, each later one when its predecessor is
  superseded, no two at one instant, and only the last is effective; the last
  of a closed account `end`s at its closure instead, after it took effect.
- **SF-09** (opt-in item returns) At every return, the units returned so far of an
  order item are at most its units delivered by then: none before the order's
  `deliver`, its quantity after (`return_audit.py`).
- **SF-10** (opt-in item returns) A return line names an item of its order, with
  the item's SKU, at least one unit, and a refund due between 0 and the price of
  its units.
- **SF-11** (opt-in delivery promise) A promised delivery date is not before its
  order's placement.
- **SF-12** (opt-in campaign contacts) An order has no link before its first
  transition, and from then exactly one per contact its account (or, for a
  guest, its visit) recorded before the placement: a dropped or extra link is
  reported. A linked contact is at or before its recording and names the
  campaign of its link (`contact_links.py`).
- **SF-13** (opt-in account closure, #1061) No session, order or campaign
  contact of a closed account starts (is recorded) at or after its closure, and no order of it, return or return
  line of those orders transitions after it; with `"leave"`, no checkout or order
  belongs to a session that picked a closed account (`account_closure.py`).

## 9. Durable truth and ownership

| Concept | Durable owner | Why |
|---|---|---|
| when things happened | transition events | logical time from the engine |
| the step a session takes now | `started_at` and the logical time | `k = (now - started_at) / step_interval`; nothing to keep in step |
| availability of a SKU | `allocation` minus the units of reservations in a taking state | derived, so it cannot drift from the reservations |
| what will happen to an order | `ScheduledWork` + `Command` | written at placement, at exact times |
| decisions (workload) | decision transitions keyed by `(visit, point, step)` | consumed once; the draw is keyed by seed, case, point and step |

**The finite resource.** `sku_allocation` binds: with the default configuration
the poster's single unit refuses the latecomer's checkout, and in workload mode a
small allocation refuses many checkouts (`storefront.stock_refusal_rate`). A held
unit is unavailable to every other checkout until it is released (decline,
abandonment, cancellation), so abandoned checkouts and cancellations change
what later shoppers can buy. No other resource is modelled: a storefront serves
every session, and a payment provider answers every request, so no other
capacity gates a transition.

Ephemeral: the SimPy backend and the in-memory engine of a tick.

## 10. Restart semantics

The crash boundaries tested are: after a checkout's reservations were saved and
before `reserve`; after an order was saved and before its units were committed;
after any step's effects; after a sampled decision and before the step's
effects. A job restarted at every trigger, and a job that crashed and recovered
at those boundaries, persist the same entities and events as a continuous job,
on memory, SQLite and PostgreSQL, in canonical and in workload mode. With
accounts, a crash before any `register`, `take_effect` or `supersede` also
recovers to the same records: a visit that began a revision resumes it.

## 11. Scenario specification

The domain declares no scenarios. Exceptions are scripted actions
(configuration), sampled decisions (workload), or commands (`delist`).

## 12. Time semantics

- Step `k` of a session is at `started_at + k * step_interval`. `tick_step`
  must divide `step_interval`, so every step is a planning boundary, and a
  different divisor replays the same steps.
- A scripted session starts at the first boundary at or after
  `start_at + start_offset`; a workload visit at the first boundary at or after
  its arrival. That wait (under one `tick_step`) is the only tick quantization.
- Sessions acting at the same boundary act in a fixed order (scripted: start
  offset, then key; workload: arrival order), which decides who gets a
  contended unit.
- Within a step, effects share its logical time; a checkout's reservation and
  the payment's answer are instantaneous.
- An order's lifecycle (`cancel_after`, `cancellation_window`,
  `delivery_lead_time`, `return_after`, `return_window`, `return_transit`) is
  scheduled at exact times at placement.

## 13. Configuration (`StorefrontConfig`)

All behavioural values are **assumed** model parameters (EvidenceClass
`assumed`); `allocation` is an **exogenous** input.

| Field | Default | Meaning |
|---|---|---|
| `skus` | tee 2500 (500 units, weight 4), mug 1200 (500, 3), hoodie 6000 (200, 2), poster 3000 (1, 1) | listings: price in minor units, sellable allocation, view weight (workload); optional `brand` and `category` (#1022), unset by default |
| `categories` | none | opt-in category tree (#1022): each node a `key` and an optional `parent`; branches may have any depth |
| `step_interval` / `tick_step` | 5 min / 5 min | one shopper step; `tick_step` must divide it |
| `session_timeout_steps` | 30 | the shopper leaves at this step |
| `cancellation_window` / `cancel_after` | 1 h / 20 min | hand-over delay; when a cancelling shopper cancels |
| `delivery_lead_time` | 3 days | assumed delay of the fulfilment domain's delivery notice |
| `return_window` / `return_after` / `return_transit` | 14 / 5 / 4 days | return policy and a returning shopper's timing |
| `decline_reasons`, `cancel_reasons`, `return_reasons` | uniform over each vocabulary | reason mixes of workload mode (labels only) |
| `sessions` | the six scripts of section 6.1 | canonical sessions: key, `start_offset`, `actions`, `after_purchase` |
| `accounts` | unset | opt-in customer accounts of workload mode (`AccountPopulation`, below); omitted from the serialized configuration when unset |
| `delivery_promise` | unset | opt-in promised delivery date of workload mode (`DeliveryPromise`, below); omitted when unset |
| `item_returns` | unset | opt-in returns by order item of workload mode (`ItemReturns`, below); omitted when unset |

`AccountPopulation` (#1021), all **assumed**:

| Field | Default | Meaning |
|---|---|---|
| `size` | 40 | accounts in the population |
| `link_probability` | 0.7 | share of visits signed in to an account |
| `regions` / `segments` | uniform over `north`, `south`, `east`, `west` / `consumer`, `small_business`, `corporate` | label weights, at registration and for a change |
| `birth_years` | (1950, 2007) | inclusive range of the drawn birth year |
| `birth_year_missing_probability` | 0.15 | share of accounts without a birth year (`null`) |
| `change_probability` | 0.2 | chance that a returning visit changes the account |
| `region_change_share` | 0.5 | share of changes that move the region; the rest change the segment |
| `checkout_change_probability` | unset | opt-in (#1061): chance that a signed-in visit's order changes the account's region or segment at its placement (section 5.3); in (0, 1], omitted when unset |
| `closed_account_visits` | unset (`"guest"`) | opt-in (#1061): what a visit that picks a closed account does, `"guest"` (shops without an account) or `"leave"` (ends its session at its first step, buying nothing); `"leave"` is refused without `closure_probability`, and any value with `link_probability` 0; omitted when unset |
| `closure_probability` | unset | opt-in (#1061): chance that a returning visit closes the account, when nothing of it is open (section 5.3); in (0, 1], omitted from the serialized configuration when unset; refused with `link_probability` 0, as is `checkout_change_probability` |

`DeliveryPromise` (#1023), all **assumed**:

| Field | Default | Meaning |
|---|---|---|
| `days` | (3, 6) | inclusive range of whole days between placement and the promised delivery (0..365) |
| `missing_probability` | 0.1 | share of orders placed without a promise (`promised_delivery_at` absent, `null` in the export) |

`ItemReturns` (#1023), all **assumed**:

| Field | Default | Meaning |
|---|---|---|
| `line_probability` | 0.6 | chance that an item with open units joins a return |
| `second_return_probability` | 0.25 | chance of a second return of the same order |
| `second_return_after` | 3 days | delay of the second return after the first falls due; at least `tick_step`, and `return_after` + it + `tick_step` must fit in `return_window` |
| `partial_refund_probability` / `partial_refund_share` | 0.15 / 0.5 | chance and share of a refund below the price of the returned units |
| `reason_missing_probability` | 0.2 | share of returned items without a reason (`null`) |

Scripted actions: `view:<sku>`, `add:<sku>[:<quantity>]` (a viewed SKU),
`remove:<sku>`, `checkout`, `pay:authorize`, `pay:decline:<reason>`, `leave`;
`after_purchase`: `keep`, `cancel:<reason>`, `return:<reason>`. A script is
checked at configuration time as if every reservation succeeds.

The category tree is checked at configuration time: a duplicate key, an unknown
`parent`, a cycle or a SKU `category` that names no category is refused with an
error that names the field (`categories[i].parent`, `skus[i].category`). Unset
`brand`, `category` and an empty `categories` are omitted from the serialized
configuration, so existing configurations keep their bytes. Nothing in the
catalog is sampled.

`CampaignContacts` (#1024), all **assumed**:

| Field | Default | Meaning |
|---|---|---|
| `campaigns` | `paid_search_spring` (`paid_search`, weight 3), `lifecycle_nurture` (`email`, weight 1) | the campaigns a contact can name: `key` and `channel` as `marketing_funnel` exports them (its default campaigns), and a weight; keys unique, one weight positive |
| `count_weights` | (0.4, 0.35, 0.25) | weight of 0, 1, 2, ... contacts of a visit (1 to 11 finite, non-negative weights with a positive total) |
| `prior_window` | 7 days | how long before the session start an earlier contact can fall |

Workload attribute: `traffic_source` (categorical or constant), a label for
attribution joins with the marketing funnel (#733). Decision points: section 5.2.
Account draws: section 5.3. Promise and item-return draws: section 5.4.
Campaign contact draws: section 5.5.

## 14. Metrics: derivability, formula, timestamps and evidence

`metric_catalog.py` declares each of the 15 catalog ecommerce metrics once, plus
three storefront process metrics. `metrics.py` computes them from persisted
records over `[start_at, observed_until)`. A rate with no population is
`not_computable`, with a reason; a metric the domain cannot supply is
`not_derivable`. Neither is reported as 0 (a count or sum of nothing is 0).

Every derived value is **observed** (read from persisted simulated records);
every parameter that generated it is **assumed**, so no value is empirical truth.

| Metric | Status | Formula | Timestamps | Ground truth |
|---|---|---|---|---|
| `ecommerce.average_order_value` | derived | GMV / orders, orders placed in the window | `placed_at` | none |
| `ecommerce.cart_abandonment_rate` | derived | abandoned / (abandoned + converted) carts resolved in the window | cart abandon / convert | none |
| `ecommerce.cart_add_rate` | derived | sessions with an `add_item` / sessions ended in the window | session end, add_item | **mechanistic** |
| `ecommerce.checkout_completion_rate` | derived | completed / ended checkout attempts (completed, declined, refused, abandoned) | checkout ends | none |
| `ecommerce.conversion_rate` | derived | sessions that placed an order / sessions ended in the window | session end, `placed_at` | none |
| `ecommerce.customer_lifetime_orders` | derived **downstream** | orders of an account from its registration to the window end | account orders' `placed_at` | none |
| `ecommerce.discount_rate` | **not derivable** | — | — | — |
| `ecommerce.gross_merchandise_value` | derived | Σ merchandise value of orders placed in the window | `placed_at` | none |
| `ecommerce.items_per_order` | derived | Σ units / orders placed in the window | `placed_at` | none |
| `ecommerce.net_merchandise_value` | **proxy** | GMV minus the value of those orders cancelled or returned before the window end | `placed_at`, cancel, receive_return | none |
| `ecommerce.orders` | derived | orders placed in the window | `placed_at` | none |
| `ecommerce.purchasers` | derived **downstream** | distinct `account_id` of orders placed in the window | account orders' `placed_at` | none |
| `ecommerce.refund_rate` | **not derivable** | — | — | — |
| `ecommerce.repeat_purchase_rate` | derived **downstream** | accounts with two or more orders / purchasers, orders placed in the window | account orders' `placed_at` | none |
| `ecommerce.return_rate` | derived | return requests / orders delivered whose return window ended in the window | deliver, request_return | **mechanistic** |
| `storefront.order_cancellation_rate` | derived | cancelled / orders placed whose cancellation window ended in the window | `placed_at`, cancel | **mechanistic** |
| `storefront.payment_authorization_rate` | derived | authorized / answered payment attempts | authorize / decline | **mechanistic** |
| `storefront.stock_refusal_rate` | derived | refused / ended checkout attempts | checkout ends | none |

- **Cohorts, not snapshots.** The return and cancellation rates count only
  orders whose window has ended. A return is requested before the window closes
  a kept order, so "returns / delivered so far" would overstate the rate in any
  finite window.
- **Proxy.** `net_merchandise_value` assumes no discount (none is modelled) and
  whole-order returns.
- **Derived downstream (ADR-0023).** `customer_lifetime_orders`, `purchasers`
  and `repeat_purchase_rate` are derivable from the export when the opt-in
  accounts are configured: `entity.storefront_order.account_id` links an order to
  its account, and the account's revisions date its region and segment. SOSE
  computes no new metric, so `metrics.py` reports them as `downstream`, never
  with a value. Guest orders and runs without accounts have no customer, so the
  metrics are not derivable from them. The integration test derives all three
  from the exported files only.
- **Not derivable.** `discount_rate` needs a
  promotion model. `refund_rate` needs the refund, a payment movement owned by
  `cards_payments` and `order_to_cash`.
- **Mechanistic ground truth (workload mode, `ground_truth.py`).** With `s` the
  normalized weights: `E[cart_add_rate] = a/(a+l) (1 - v^(T-1))` (`browse`
  shares of `add_to_cart`, `leave`, `view_product`; `T` the timeout, because the
  first add can only come from `browse`, reached at steps 1 to `T-1`);
  `E[return_rate] = r/(k+r)` and `E[order_cancellation_rate] = c` (the
  `after_purchase` shares); `E[payment_authorization_rate]` = the share of
  `authorize`. Each is compared within `z = 4` binomial standard deviations and
  is eligible only when `min(n p, n (1 - p)) >= 10`; the cart-add claim is also
  ineligible while a session is still open at the window end, which would
  censor it. Conversion, abandonment and checkout completion depend on stock
  contention and on retries, so they get an ineligible claim with the reason.
  The generic workload claims also apply (#699).

## 15. Executable evidence

| Specification area | Implementation | Tests |
|---|---|---|
| charts, guards, illegal events | `statecharts.py`, `workload_chart.py` | `tests/unit/sose/examples/storefront/test_storefront_statecharts.py` |
| configuration and scripts | `config.py`, `script.py` | `tests/unit/sose/examples/storefront/test_storefront_config.py` |
| happy path, time semantics, contention | `shopping.py`, `checkout.py`, `orders.py`, `stock.py` | `tests/integration/sose/examples/storefront/test_storefront_happy_path.py` |
| sad paths, idempotence, crash recovery | as above | `tests/integration/sose/examples/storefront/test_storefront_sad_paths.py` |
| restart, crash recovery, SQLite and PostgreSQL | as above | `tests/e2e/sose/examples/storefront/test_storefront_restart_equivalence.py` |
| workload, decisions, ground truth, invariants, SQLite and PostgreSQL | `workload.py`, `ground_truth.py`, `invariants.py` | `tests/integration/sose/workload/test_storefront_workload.py` |
| metric catalog and computation | `metric_catalog.py`, `metrics.py` | `tests/unit/sose/examples/storefront/test_storefront_metrics.py` |
| invariants | `invariants.py` | `tests/unit/sose/examples/storefront/test_storefront_invariants.py` |
| process manifest (PC5) | `process_audit.py` | `tests/unit/sose/examples/storefront/test_storefront_process_audit.py` |
| campaign contacts and SF-12 (opt-in) | `campaign_contacts.py`, `contact_links.py`, `contact_chart.py` | `tests/unit/sose/examples/storefront/test_storefront_campaign_contacts.py`, `tests/integration/sose/workload/test_storefront_workload_campaign_contacts.py` |
