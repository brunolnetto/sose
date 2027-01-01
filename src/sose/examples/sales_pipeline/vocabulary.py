"""Vocabulary of the Sales Pipeline domain (#732).

The names below are the contract shared by the StateCharts, the entities, the
reconciler, the as-of history and the metric derivations. They are documented in
``docs/examples/sales-pipeline/specification.md``.
"""

from __future__ import annotations

DOMAIN_NAME = "sales_pipeline"

# Entity types. Accounts, reps, quotas and subscription events have no lifecycle; the
# other three do. Subscription events are recorded only with the opt-in subscription
# lifecycle (#963).
ACCOUNT = "sales_account"
REP = "sales_rep"
QUOTA = "sales_quota"
LEAD = "sales_lead"
OPPORTUNITY = "sales_opportunity"
CONTRACT = "sales_contract"
SUBSCRIPTION_EVENT = "sales_subscription_event"
ENTITY_TYPES = (ACCOUNT, REP, QUOTA, LEAD, OPPORTUNITY, CONTRACT, SUBSCRIPTION_EVENT)
LIFECYCLE_TYPES = (LEAD, OPPORTUNITY, CONTRACT)

# Lead lifecycle.
LEAD_STATES = ("new", "working", "qualified", "converted", "disqualified")
LEAD_FINAL_STATES = frozenset({"converted", "disqualified"})
LEAD_EVENTS = ("work", "qualify", "disqualify", "convert")

# Opportunity lifecycle. The open states are the pipeline stages, in order.
OPEN_STAGES = ("qualification", "proposal", "negotiation")
WON = "closed_won"
LOST = "closed_lost"
OPPORTUNITY_STATES = (*OPEN_STAGES, WON, LOST)
OPPORTUNITY_FINAL_STATES = frozenset({WON, LOST})
OPPORTUNITY_EVENTS = ("propose", "negotiate", "revise_proposal", "revise", "win", "lose")

# Contract lifecycle.
CONTRACT_STATES = ("drafted", "sent", "signed", "withdrawn")
CONTRACT_FINAL_STATES = frozenset({"signed", "withdrawn"})
CONTRACT_EVENTS = ("issue", "sign", "withdraw")

# A new-business opportunity comes from a converted lead; an expansion opportunity is
# opened directly for an account that is already a customer.
NEW_BUSINESS = "new_business"
EXPANSION = "expansion"
OPPORTUNITY_KINDS = (NEW_BUSINESS, EXPANSION)

# Subscription lifecycle of a customer account (#963, opt-in).
SUBSCRIPTION_KINDS = ("start", "renewal", "expansion", "contraction", "churn")
# Subscription event chart (#1034): saved pending, then recorded by the run.
SUBSCRIPTION_EVENT_STATES = ("pending", "recorded")
RECORD = "record"

LOSS_REASONS = ("competitor", "price", "no_decision", "timing")
DISQUALIFICATION_REASONS = ("not_a_fit", "no_budget", "unreachable")

# The rep's portfolio capacity is a durable resource named per rep.
REP_RESOURCE_PREFIX = "sales_rep:"


def rep_resource(rep_key: str) -> str:
    """The durable resource that bounds the open opportunities of one rep."""
    return f"{REP_RESOURCE_PREFIX}{rep_key}"
