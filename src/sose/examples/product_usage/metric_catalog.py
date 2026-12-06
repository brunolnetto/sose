"""What the Product usage domain can and cannot derive of the catalog's 20 product metrics.

Every entry of ``docs/architecture/metric-catalog-derivation.md`` for the Product
department is declared here exactly once, as ``derived``, ``proxy`` or
``not_derivable``. A derived metric has a formula, the timestamps it reads and
an evidence class. Values are read from persisted simulated records
(``observed``); every behavioural parameter that generated those records is an
assumed model parameter, so no value is empirical truth. A proxy names the
assumption that makes it stand in for the catalog metric. A metric that is not
derivable names the missing source; it is reported as not derivable, never as 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sose.organizational.model_spec import EvidenceClass

Derivability = Literal["derived", "proxy", "not_derivable"]

SESSION_START = "occurred_at of the session's start transition"
SESSION_END = "occurred_at of the session's end transition"
USE_TIME = "occurred_at of the feature use's use transition"
SIGNUP = "signed_up_at of the user (the case arrival in workload mode)"
FIRST_DAY = "first_day: product day of the user's first session"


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
    return MetricDefinition(f"product.{metric_id}", "derived", formula, unit, tuple(timestamps),
                            assumptions=assumptions, ground_truth=ground_truth)


_ACTIVATION = "activation = activation_threshold key-feature uses before the end of the user's " \
              "first activation_days product days (a configured definition)"
_RETENTION = "mechanistic: r * (1 - a)^(n - 1), r and a the normalized engagement weights " \
             "of return_visit and abandon (workload mode)"

METRICS: tuple[MetricDefinition, ...] = (
    _d("activation_rate", "activated / (activated + missed) over users whose activation window "
       "closed in the window", "share of users", ("occurred_at of activate / miss",), _ACTIVATION),
    _d("avg_session_duration", "mean(end - start) over sessions that ended in the window; open "
       "sessions are censored, not counted", "minutes", (SESSION_START, SESSION_END)),
    _d("dau", "mean over complete days of the number of distinct users with a session start "
       "that day", "users", (SESSION_START,)),
    _d("dau_mau_ratio", "mean daily active users over the last 30 complete days / distinct users "
       "active in those 30 days", "ratio", (SESSION_START,)),
    _d("feature_adoption_rate", "per feature: users with at least one use in the window / users "
       "with a session start in the window", "share of active users", (USE_TIME, SESSION_START)),
    _d("feature_usage_frequency", "per feature: uses in the window / users with at least one use "
       "of it in the window", "uses per adopting user", (USE_TIME,)),
    _d("free_to_paid_rate", "trials upgraded from the free tier (expired -> upgraded) / trials "
       "that expired to the free tier, both in the window", "share of free users",
       ("occurred_at of expire", "occurred_at of purchase from expired")),
    _d("mau", "distinct users with a session start in the last 30 complete days", "users",
       (SESSION_START,)),
    MetricDefinition(
        "product.north_star_value", "proxy",
        "key-feature uses in the last 7 complete days", "uses per week", (USE_TIME,),
        assumptions=(("the product's north-star action is a use of a configured key feature; "
                     "the catalog leaves the north star product-specific"),)),
    _d("onboarding_completion_rate", "completed / (completed + lapsed) over users whose "
       "onboarding was resolved in the window", "share of users",
       ("occurred_at of complete / lapse", ("completed_at: time of the use that finished the "
        "checklist")), "onboarding = every onboarding-step feature used once within "
                      "onboarding_days product days"),
    MetricDefinition(
        "product.product_revenue_per_user", "not_derivable", "revenue / active users", "currency",
        evidence_class=None,
        missing_source="no price, invoice or payment is modelled; needs plan prices and billing "
                       "(subscription_saas tier-2 attributes, chart of accounts #739)"),
    _d("retention_d1", "share of the first-session-day cohort with a session start on day 1, "
       "over users whose day 1 is complete", "share of cohort", (SESSION_START, FIRST_DAY),
       ground_truth=_RETENTION),
    _d("retention_d30", "as retention_d1 for day 30", "share of cohort", (SESSION_START, FIRST_DAY),
       ground_truth=_RETENTION),
    _d("retention_d7", "as retention_d1 for day 7", "share of cohort", (SESSION_START, FIRST_DAY),
       ground_truth=_RETENTION),
    _d("session_frequency", "sessions started in the last 7 complete days / distinct users "
       "with a session start in those days", "sessions per active user per week",
       (SESSION_START,)),
    MetricDefinition(
        "product.signup_conversion_rate", "not_derivable", "signups / visitors", "share of visitors",
        evidence_class=None,
        missing_source="visitors before signup are not modelled: signups are exogenous arrivals; "
                       "needs the marketing funnel's website sessions (#733)"),
    _d("time_to_activation", "mean(milestone use time - signed_up_at) over users activated in "
       "the window", "hours", (SIGNUP, "occurred_at of the milestone use"), _ACTIVATION),
    _d("trial_to_paid_rate", "trials converted during the trial / trials that ended (converted, "
       "expired or cancelled while active) in the window", "share of trials",
       ("occurred_at of purchase from active, expire and cancel",)),
    _d("user_growth_rate", "(registered users at the window end - registered users 7 days "
       "earlier) / registered users 7 days earlier; registered = signed up and not closed",
       "share per week", (SIGNUP, "occurred_at of close")),
    _d("wau", "distinct users with a session start in the last 7 complete days", "users",
       (SESSION_START,)),
)

BY_ID = {metric.metric_id: metric for metric in METRICS}
