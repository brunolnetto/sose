"""How each Sales metric of the catalog derives from this domain, or why it does not (#732).

The twenty ``sales.*`` metrics of ``docs/architecture/metric-catalog-derivation.md``
are declared here with their formula, the timestamp that places them in a period,
their evidence class and their derivability:

- ``derivable``: computed from recorded transitions and configured attributes;
- ``proxy``: a nearby quantity is computed, and the label says which. Bookings
  stand in for revenue, since revenue recognition is not modeled here;
- ``input_dependent``: needs an input the simulation does not produce, such as an
  exogenous quota (#710) or assumed stage probabilities. Without it the result is
  ``input_missing``, never zero;
- ``not_derivable``: no SOSE record supports it yet (no Sales metric since #757).

The evidence class is ``observed`` when the metric reads only recorded facts,
``inferable`` when it combines other metrics, and ``assumed`` when it rests on an
assumed or supplied input (the weakest part decides). A metric that is not
derivable has no evidence class. Recorded facts are simulated: the amounts, delays and outcomes of
the canonical run are assumed, synthetic configuration, never empirical truth. The
formulas are SOSE's derivation; the catalog's own formulas are bound by the export
bridge (#753).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sose.organizational.model_spec import EvidenceClass


class Derivability(StrEnum):
    DERIVABLE = "derivable"
    PROXY = "proxy"
    INPUT_DEPENDENT = "input_dependent"
    NOT_DERIVABLE = "not_derivable"


class Unit(StrEnum):
    COUNT = "count"
    RATIO = "ratio"
    MINOR = "minor_units"
    DAYS = "days"
    MINOR_PER_DAY = "minor_units_per_day"


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    evidence: EvidenceClass | None
    unit: Unit
    formula: str
    timestamp: str
    inputs: tuple[str, ...] = ()
    note: str = ""


D, P, I, N = (Derivability.DERIVABLE, Derivability.PROXY, Derivability.INPUT_DEPENDENT,
              Derivability.NOT_DERIVABLE)
OBS, INF, ASM = EvidenceClass.OBSERVED, EvidenceClass.INFERABLE, EvidenceClass.ASSUMED
CLOSE = "occurred_at of the opportunity's win or lose transition, in the window"
SIGNED = "occurred_at of the contract's sign transition, in the window"
QUOTA = "exogenous quota (sales_quota) whose period equals the window"
BOOKINGS_NOT_REVENUE = "bookings (signed contract value), not recognized revenue"

DEFINITIONS: tuple[MetricDefinition, ...] = (
    MetricDefinition("sales.average_days_to_close_won", D, OBS, Unit.DAYS,
                     "mean(won_at - opportunity.created_at) over opportunities won", CLOSE),
    MetricDefinition("sales.average_deal_size", D, OBS, Unit.MINOR,
                     "sum(contract_amount) / count(contracts) over contracts signed", SIGNED),
    MetricDefinition("sales.average_revenue_per_sales_rep", P, OBS, Unit.MINOR,
                     "bookings / count(sales_rep)", SIGNED, note=BOOKINGS_NOT_REVENUE),
    MetricDefinition("sales.bookings", D, OBS, Unit.MINOR,
                     "sum(contract_amount) over contracts signed", SIGNED),
    MetricDefinition("sales.discount_rate", D, OBS, Unit.RATIO,
                     "1 - sum(contract_amount) / sum(list_amount) over contracts signed", SIGNED),
    MetricDefinition("sales.expansion_revenue", P, OBS, Unit.MINOR,
                     "sum(contract_amount) over signed contracts of expansion opportunities",
                     SIGNED, note=BOOKINGS_NOT_REVENUE),
    MetricDefinition("sales.forecast_accuracy", D, INF, Unit.RATIO,
                     "1 - sum(abs(F_t - A_t)) / sum(abs(A_t)) over buckets t in the window; F_t = "
                     "historical_win_rate pipeline forecast issued at the cutoff of t, A_t = "
                     "amount of the deals won in t",
                     "forecast issued_at = start of the cutoff bucket (deals known strictly "
                     "before it); actual: occurred_at of the deal's win transition, in t",
                     note="workload mode with a forecast block only (#757); otherwise "
                          "undefined, never zero. Simulated output, compared with a declared "
                          "naive baseline; a stage_weighted (assumed-probability) forecast is "
                          "an assumption-based proxy and never this metric"),
    MetricDefinition("sales.lead_to_opportunity_rate", D, OBS, Unit.RATIO,
                     "converted / (converted + disqualified) over leads decided",
                     "occurred_at of the lead's convert or disqualify transition, in the window",
                     note="leads still undecided at the window end are not in the denominator"),
    MetricDefinition("sales.lost_rate", D, OBS, Unit.RATIO,
                     "lost / (won + lost) over opportunities closed", CLOSE),
    MetricDefinition("sales.new_logo_revenue", P, OBS, Unit.MINOR,
                     "sum(contract_amount) over signed contracts of new-business opportunities",
                     SIGNED, note=BOOKINGS_NOT_REVENUE),
    MetricDefinition("sales.opportunities_created", D, OBS, Unit.COUNT,
                     "count(opportunities)", "opportunity.created_at, in the window"),
    MetricDefinition("sales.opportunity_to_customer_rate", D, OBS, Unit.RATIO,
                     "won / (won + lost) over new-business opportunities closed", CLOSE,
                     note="a won new-business opportunity makes its account a customer"),
    MetricDefinition("sales.pipeline_coverage", I, ASM, Unit.RATIO,
                     "pipeline_value at the window start / sales_target", QUOTA,
                     inputs=("sales_quota",)),
    MetricDefinition("sales.pipeline_value", D, OBS, Unit.MINOR,
                     "sum(amount as of t) over opportunities open at t",
                     "snapshot instant t = window end; records at or before t only"),
    MetricDefinition("sales.quota_attainment", I, ASM, Unit.RATIO,
                     "bookings / sales_target", QUOTA, inputs=("sales_quota",)),
    MetricDefinition("sales.sales_cycle_length", D, OBS, Unit.DAYS,
                     "mean(won_at - lead.created_at) over won new-business opportunities",
                     CLOSE, note="lead to close; average_days_to_close_won starts at the "
                                 "opportunity"),
    MetricDefinition("sales.sales_target", I, ASM, Unit.MINOR,
                     "sum(quota.amount) over quotas whose period equals the window", QUOTA,
                     inputs=("sales_quota",),
                     note="the supplied input itself, never a simulation output"),
    MetricDefinition("sales.sales_velocity", D, INF, Unit.MINOR_PER_DAY,
                     "open opportunities at the window start * average_deal_size * win_rate "
                     "/ average_days_to_close_won", CLOSE),
    MetricDefinition("sales.weighted_pipeline", I, ASM, Unit.MINOR,
                     "sum(amount as of t * p(stage as of t)) over opportunities open at t",
                     "snapshot instant t = window end; records at or before t only",
                     inputs=("stage_probabilities",),
                     note="stage probabilities are assumed inputs, not process facts"),
    MetricDefinition("sales.win_rate", D, OBS, Unit.RATIO,
                     "won / (won + lost) over opportunities closed", CLOSE),
)
BY_ID: Mapping[str, MetricDefinition] = {item.metric_id: item for item in DEFINITIONS}
