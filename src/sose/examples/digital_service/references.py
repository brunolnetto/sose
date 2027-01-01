"""The referential check and lead trace of a digital service export, over the exported files alone (#1079).

It reads the ``entity.<type>`` datasets of the four jobs' partitions
(:func:`~sose.examples.commerce_run.references.load_entities`) and checks:

- **references**: each id column names a row of its target dataset in the same
  export (lead -> opportunity -> subscription -> entitlement -> use);
- **agreement**: the marketing lead and opportunity a subscription or an
  entitlement names are those of the fact it came from;
- **reach at the cut**: an accepted lead reached the pipeline, a won opportunity
  was subscribed, an activated subscription was granted and a churned one
  revoked, unless the fact happened in the cut's last tick (:class:`LastTick`):
  the consumer's first transition runs at the next tick;
- **failure and compensation**: a lost opportunity is never subscribed, and no
  use is recorded after its entitlement was revoked.

Any failure is a dangling reference. :func:`trace_leads` follows every lead as
far as the export goes, for the facts a reader needs: which leads became an
active subscription and how much its entitlement was used.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from ..commerce_run.references import DanglingReferenceError, LastTick, Reference, Rows

__all__ = ["DIGITAL_REFERENCES", "check_digital_references", "trace_leads"]

LEAD = "marketing_lead"
OPPORTUNITY = "sales_inbound_opportunity"
SUBSCRIPTION = "saas_inbound_subscription"
ENTITLEMENT = "product_entitlement"
USE = "product_entitled_use"

DIGITAL_REFERENCES = (
    # Marketing funnel -> Sales Pipeline.
    Reference(OPPORTUNITY, "marketing_lead_id", LEAD),
    # Sales Pipeline -> Subscription / SaaS.
    Reference(SUBSCRIPTION, "opportunity_id", OPPORTUNITY),
    Reference(SUBSCRIPTION, "marketing_lead_id", LEAD),
    # Subscription / SaaS -> Product usage.
    Reference(ENTITLEMENT, "subscription_id", SUBSCRIPTION),
    Reference(ENTITLEMENT, "opportunity_id", OPPORTUNITY),
    Reference(ENTITLEMENT, "marketing_lead_id", LEAD),
    Reference(USE, "entitlement_id", ENTITLEMENT),
    Reference(USE, "subscription_id", SUBSCRIPTION),
)
# Reach: (producer type, producer states, consumer type, consumer column, rule, waiting fact).
_REACH = (
    (LEAD, frozenset({"sql"}), OPPORTUNITY, "marketing_lead_id", "accepted marketing_lead reached sales",
     "accepted_in_the_last_tick"),
    (OPPORTUNITY, frozenset({"closed_won"}), SUBSCRIPTION, "opportunity_id",
     "won sales_inbound_opportunity subscribed", "won_in_the_last_tick"),
    (SUBSCRIPTION, frozenset({"active", "churned"}), ENTITLEMENT, "subscription_id",
     "activated saas_inbound_subscription granted", "activated_in_the_last_tick"),
)


class _Check:
    def __init__(self, rows: Rows, last_tick: LastTick | None) -> None:
        self.rows, self.last_tick = rows, last_tick
        self.checked: dict[str, int] = defaultdict(int)
        self.failures: dict[str, list[str]] = defaultdict(list)
        self.waiting: dict[str, list[str]] = defaultdict(list)

    def of(self, entity_type: str) -> list[dict]:
        return self.rows.get(entity_type, [])

    def ids(self, entity_type: str) -> dict[str, dict]:
        return {row["entity_id"]: row for row in self.of(entity_type)}

    def by(self, entity_type: str, column: str) -> dict[str, dict]:
        return {row[column]: row for row in self.of(entity_type)}

    def expect(self, rule: str, subject: str, holds: bool) -> None:
        self.checked[rule] += 1
        if not holds:
            self.failures[rule].append(subject)

    def expect_or_wait(self, rule: str, fact: str, row: dict, holds: bool) -> None:
        if not holds and self.last_tick is not None and self.last_tick.holds(row["updated_at"]):
            self.waiting[fact].append(row["entity_id"])
            return
        self.expect(rule, row["entity_id"], holds)

    def references(self) -> None:
        for reference in DIGITAL_REFERENCES:
            parents = self.ids(reference.parent)
            for row in self.of(reference.child):
                self.expect(reference.name, row["entity_id"], row.get(reference.column) in parents)

    def agreement(self) -> None:
        opportunities, subscriptions = self.ids(OPPORTUNITY), self.ids(SUBSCRIPTION)
        for row in self.of(SUBSCRIPTION):
            opportunity = opportunities.get(row["opportunity_id"], {})
            self.expect("saas_inbound_subscription.marketing_lead_id=opportunity", row["entity_id"],
                        opportunity.get("marketing_lead_id") == row["marketing_lead_id"])
        for row in self.of(ENTITLEMENT):
            subscription = subscriptions.get(row["subscription_id"], {})
            self.expect("product_entitlement=subscription", row["entity_id"],
                        (subscription.get("opportunity_id"), subscription.get("marketing_lead_id"))
                        == (row["opportunity_id"], row["marketing_lead_id"]))

    def reach(self) -> None:
        for producer, states, consumer, column, rule, fact in _REACH:
            reached = self.by(consumer, column)
            for row in self.of(producer):
                if row["state"] in states:
                    self.expect_or_wait(rule, fact, row, row["entity_id"] in reached)

    def compensation(self) -> None:
        subscribed, granted = self.by(SUBSCRIPTION, "opportunity_id"), self.by(ENTITLEMENT, "subscription_id")
        for row in self.of(OPPORTUNITY):
            if row["state"] == "closed_lost":
                self.expect("lost sales_inbound_opportunity not subscribed", row["entity_id"],
                            row["entity_id"] not in subscribed)
        for row in self.of(SUBSCRIPTION):
            if row["state"] == "churned":
                entitlement = granted.get(row["entity_id"], {})
                self.expect_or_wait("churned saas_inbound_subscription revoked", "churned_in_the_last_tick", row,
                                    entitlement.get("state") == "revoked")
        entitlements = self.ids(ENTITLEMENT)
        for row in self.of(USE):
            entitlement = entitlements.get(row["entitlement_id"], {})
            revoked_at = entitlement.get("updated_at") if entitlement.get("state") == "revoked" else None
            self.expect("product_entitled_use not after revocation", row["entity_id"],
                        revoked_at is None or _at(row["updated_at"]) <= _at(revoked_at))


def _at(instant: str) -> datetime:
    return datetime.fromisoformat(instant)


def check_digital_references(rows: Rows, *, last_tick: LastTick | None = None, strict: bool = True) -> dict:
    """The report of every rule over ``rows`` (entity type -> exported rows).

    With ``strict``, raise :class:`~sose.examples.commerce_run.references.DanglingReferenceError`
    when a rule fails.
    """
    check = _Check(rows, last_tick)
    check.references()
    check.agreement()
    check.reach()
    check.compensation()
    dangling = sum(len(ids) for ids in check.failures.values())
    report = {
        "rules": {rule: {"checked": count, "dangling": sorted(check.failures.get(rule, ()))}
                  for rule, count in sorted(check.checked.items())},
        "checked": sum(check.checked.values()), "dangling": dangling,
        "waiting": {fact: sorted(ids) for fact, ids in sorted(check.waiting.items())},
    }
    if strict and dangling:
        failed = sorted(check.failures)
        raise DanglingReferenceError(f"{dangling} cross-domain references do not resolve: {', '.join(failed)}")
    return report


def trace_leads(rows: Rows) -> dict[str, dict]:
    """Every accepted lead followed through the export: its opportunity, subscription, entitlement and uses.

    Each trace names the ids and states it reached (``None`` where the chain
    stops) and the number of recorded uses of the entitlement.
    """
    opportunities, subscriptions = ({row["marketing_lead_id"]: row for row in rows.get(OPPORTUNITY, [])},
                                    {row["opportunity_id"]: row for row in rows.get(SUBSCRIPTION, [])})
    entitlements = {row["subscription_id"]: row for row in rows.get(ENTITLEMENT, [])}
    uses: dict[str, int] = defaultdict(int)
    for row in rows.get(USE, []):
        if row["state"] == "recorded":
            uses[row["entitlement_id"]] += int(row["uses"])
    traces = {}
    for lead in rows.get(LEAD, []):
        if lead["state"] != "sql":
            continue
        opportunity = opportunities.get(lead["entity_id"], {})
        subscription = subscriptions.get(opportunity.get("entity_id"), {})
        entitlement = entitlements.get(subscription.get("entity_id"), {})
        traces[lead["entity_id"]] = {
            "opportunity": (opportunity.get("entity_id"), opportunity.get("state")),
            "subscription": (subscription.get("entity_id"), subscription.get("state")),
            "entitlement": (entitlement.get("entity_id"), entitlement.get("state")),
            "uses": uses[entitlement["entity_id"]] if entitlement else None,
        }
    return traces
