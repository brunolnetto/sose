"""What the Marketing funnel domain can and cannot derive of the catalog's 18 marketing metrics.

Every entry of ``docs/architecture/metric-catalog-derivation.md`` for the Marketing
department is declared here exactly once, as ``derived``, ``proxy`` or
``not_derivable``. A derived metric has a formula, the timestamps it reads and
an evidence class. Values are read from persisted simulated records
(``observed``); every behavioural parameter that generated those records is an
assumed model parameter, so no value is empirical truth. A metric that is not
derivable names the missing source; it is reported as not derivable, never as 0.

``BRIDGES`` states, for a metric of another department that this domain feeds,
what this domain records and what is still missing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sose.organizational.model_spec import EvidenceClass

Derivability = Literal["derived", "proxy", "not_derivable"]

SESSION_START = "occurred_at of the session's start transition"
SESSION_END = "occurred_at of the session's end transition"
CONVERSION = "occurred_at of the conversion's record transition"
DELIVERED = "occurred_at of the email's deliver transition"
CAMPAIGN_LIVE = "occurred_at of the campaign's launch and end transitions"
_SPEND = ("spend = sum over campaigns of daily_budget_minor * live days inside the window: the "
          "configured budget is assumed to be paced exactly; no media invoice is modelled")
_MQL = ("an MQL is a lead whose score (form_score, plus open_score or click_score per engaged "
        "nurture email) reaches mql_threshold within nurture_days: a configured definition")
_SQL = "an SQL is an MQL accepted by sales at its review; the sales decision is an assumed parameter"
_EMAIL = ("population: emails delivered in the window whose response window "
          "(responses_close_at) ended before the window end, so no response is censored")
_REVENUE = ("no revenue, booking or customer is modelled: the funnel ends at the SQL handoff; "
            "needs a bridge from the SQL to sales_pipeline (#732) bookings, keyed by the lead id")


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    formula: str
    unit: str
    timestamps: tuple[str, ...] = ()
    evidence_class: EvidenceClass | None = EvidenceClass.OBSERVED
    assumptions: tuple[str, ...] = ()
    missing_source: str | None = None
    ground_truth: str = "none"

    def __post_init__(self) -> None:
        if (self.derivability == "not_derivable") != (self.missing_source is not None):
            raise ValueError(f"{self.metric_id}: only a non-derivable metric names a missing source")
        if (self.derivability == "not_derivable") != (self.evidence_class is None):
            raise ValueError(f"{self.metric_id}: a non-derivable metric has no evidence class")
        if self.derivability == "proxy" and not self.assumptions:
            raise ValueError(f"{self.metric_id}: a proxy must state the assumption it rests on")


def _d(metric_id, formula, unit, timestamps, *assumptions, ground_truth="none") -> MetricDefinition:
    return MetricDefinition(f"marketing.{metric_id}", "derived", formula, unit, tuple(timestamps),
                            assumptions=assumptions, ground_truth=ground_truth)


def _n(metric_id, formula, unit, missing) -> MetricDefinition:
    return MetricDefinition(f"marketing.{metric_id}", "not_derivable", formula, unit,
                            evidence_class=None, missing_source=missing)


def _mechanistic(share: str) -> str:
    return f"mechanistic: {share}, from the normalized decision weights (workload mode)"


METRICS: tuple[MetricDefinition, ...] = (
    _n("brand_search_share", "brand searches / category searches", "share of searches",
       "exogenous search-market data (tier 5, #710); no search market is simulated"),
    _n("campaign_roi", "(attributed revenue - spend) / spend", "ratio", _REVENUE),
    _d("cost_per_lead", "spend in the window / leads generated in the window",
       "minor currency units per lead", (CAMPAIGN_LIVE, CONVERSION), _SPEND),
    _d("cost_per_mql", "spend in the window / MQLs qualified in the window",
       "minor currency units per MQL", (CAMPAIGN_LIVE, "occurred_at of the lead's qualify transition"),
       _SPEND, _MQL),
    _d("cost_per_sql", "spend in the window / SQLs accepted in the window",
       "minor currency units per SQL", (CAMPAIGN_LIVE, "occurred_at of the lead's accept transition"),
       _SPEND, _SQL),
    _n("customer_acquisition_growth", "(new customers this period - last period) / last period",
       "share per period", _REVENUE),
    _d("email_click_rate", "emails clicked / emails delivered", "share of delivered emails",
       (DELIVERED, "occurred_at of click"), _EMAIL,
       ground_truth=_mechanistic("click / (1 - bounce)")),
    _d("email_open_rate", "emails opened (opened or clicked) / emails delivered",
       "share of delivered emails", (DELIVERED, "occurred_at of open"), _EMAIL,
       "an open is a recorded open event; real open tracking is itself an estimate",
       ground_truth=_mechanistic("(open + click) / (1 - bounce)")),
    _d("leads_generated", "lead-form conversions recorded in the window", "leads", (CONVERSION,)),
    _n("marketing_influenced_revenue", "revenue of deals with any marketing touch", "currency",
       _REVENUE),
    _n("marketing_sourced_revenue", "revenue of deals whose first touch is a campaign", "currency",
       _REVENUE),
    _d("mql_to_sql_rate", "leads accepted / leads reviewed (accepted or rejected) in the window",
       "share of reviewed MQLs", ("occurred_at of accept / reject",), _SQL,
       ground_truth=_mechanistic("accept")),
    _d("mql_volume", "qualify transitions in the window", "MQLs",
       ("occurred_at of qualify (the planning boundary that folded the threshold day)",), _MQL),
    _n("paid_media_roas", "attributed revenue / paid-media spend", "ratio", _REVENUE),
    _d("sql_volume", "accept transitions in the window", "SQLs", ("occurred_at of accept",), _SQL),
    _d("unsubscribe_rate", "emails unsubscribed from / emails delivered", "share of delivered emails",
       (DELIVERED, "occurred_at of unsubscribe"), _EMAIL,
       ground_truth=_mechanistic("unsubscribe / (1 - bounce)")),
    _d("website_conversion_rate", "sessions ended in the window with a recorded conversion "
       "(lead form or signup) / sessions ended in the window", "share of sessions",
       (SESSION_END, CONVERSION), ground_truth=_mechanistic("convert_lead + convert_signup")),
    _d("website_sessions", "sessions started in the window", "sessions", (SESSION_START,)),
)

BY_ID = {metric.metric_id: metric for metric in METRICS}


@dataclass(frozen=True, slots=True)
class MetricBridge:
    """A metric of another domain that this domain's records could make derivable."""

    metric_id: str
    owner_domain: str
    recorded_here: tuple[str, ...]
    missing: str
    bridge: str


BRIDGES: tuple[MetricBridge, ...] = (
    MetricBridge(
        metric_id="product.signup_conversion_rate",
        owner_domain="product_usage (#731)",
        recorded_here=(
            "visitors: distinct visitor ids with a session start (marketing_session.visitor_id)",
            "signups: conversions with kind = 'signup' and their record time and session",
        ),
        missing="a product_usage user carries no visitor or conversion id, so a signup recorded "
                "here cannot be joined to the user it created; product_usage signups are "
                "exogenous arrivals",
        bridge="give each product_usage user the conversion_id of the marketing_funnel signup "
               "that created it (the same id space in one export), then signup_conversion_rate = "
               "users joined to a signup in the window / visitors with a session start in the "
               "window; signup_bridge_counts() already yields both sides from this domain",
    ),
    MetricBridge(
        metric_id="sales lead source (sales_pipeline #732)",
        owner_domain="sales_pipeline (#732)",
        recorded_here=("SQLs: leads accepted by sales, with first-touch and converting campaign",),
        missing="canonical sales_pipeline leads simply arrive and carry no marketing lead id; "
                "the opt-in SalesCase.marketing_lead (#962) stores one, read by "
                "sose.unit_economics.attribution",
        bridge="create each sales_pipeline lead from a marketing SQL with its lead id; bookings of "
               "the opportunity then give campaign_roi, paid_media_roas and the sourced and "
               "influenced revenue by campaign",
    ),
)
