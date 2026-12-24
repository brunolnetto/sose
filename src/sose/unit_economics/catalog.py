"""How each unit-economics metric is defined, and what main can derive of it (#741).

Every metric states its unit, period, eligible population, cohort, attribution,
formula and the assumptions it rests on. ``on_main`` is the best derivability the
sources shipped today support; ``missing`` names what would make a proxy exact.
A result carries its own derivability, because it depends on the sources supplied
(for example CAC is exact only with both marketing and sales cost).

Derivability:

- ``derived``: computed from recorded facts by the stated rule;
- ``proxy``: a nearby quantity is computed, and ``proxy_for`` says which;
- ``not_derivable``: no source on main supports it.

No value is empirical truth: every record is from a synthetic run whose
behavioural parameters are assumed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class Derivability(StrEnum):
    DERIVED = "derived"
    PROXY = "proxy"
    NOT_DERIVABLE = "not_derivable"


@dataclass(frozen=True, slots=True)
class UnitEconomicsMetric:
    metric_id: str
    unit: str
    period: str
    population: str
    cohort: str
    attribution: str
    formula: str
    on_main: Derivability
    assumptions: tuple[str, ...] = ()
    proxy_for: str = ""
    missing: str = ""
    catalog: bool = True

    def __post_init__(self) -> None:
        if (self.on_main is Derivability.PROXY) != bool(self.proxy_for):
            raise ValueError(f"{self.metric_id}: only a proxy names what it stands in for")
        if self.on_main is not Derivability.DERIVED and not self.missing:
            raise ValueError(f"{self.metric_id}: a metric short of derived names what is missing")


WINDOW = "half-open window [start, end) of SOSE logical time"
COHORT = ("acquisition cohort of the window: accounts whose first signed contract is a "
          "new-business contract signed in the window (sales_pipeline contract sign "
          "transition); expansion contracts, won or open opportunities and accounts that were "
          "customers before the window are not acquisitions")
BLENDED = ("blended, period-matched: all acquisition cost of the window is spread over the "
           "window's acquisition cohort; no lead-level attribution, because sales_pipeline "
           "leads carry no marketing lead id (marketing_funnel BRIDGES)")
SPEND = ("marketing spend = daily_budget_minor x live days of each campaign inside the "
         "window: budget pacing is assumed, no media invoice is modelled")
SALES_COST = ("no SOSE domain records sales cost: sales_pipeline has no rep compensation or "
              "sales expense, and the reference chart sose.reference 1.0 maps no expense "
              "account; sales expense posted under a chart that maps it "
              "(posted_acquisition_costs, #961) makes CAC derived")
BOOKINGS = ("contract value signed (bookings), not recognized revenue: revenue recognition "
            "and cost of revenue are not modelled for sales contracts")
NO_RETENTION = ("canonical sales_pipeline runs persist no churn or renewal of sales accounts; "
                "with its opt-in subscription lifecycle (#963, sales_subscriptions) they record "
                "start, renewal, expansion, contraction and churn with MRR, and LTV is observed "
                "recurring margin: nothing is projected beyond the horizon")
SUBSCRIPTION_SOURCE = ("cost of revenue attributed to each sales account: the opt-in "
                       "sales_pipeline subscription lifecycle (#963) records recurring revenue "
                       "and churn of the same accounts, but no SOSE domain attributes cost of "
                       "revenue to an account; the #740 report gives a period pool "
                       "(cost_of_revenue_by_month), which is allocated, so the result is a proxy")
ALLOCATION = ("a cost-of-revenue period pool is allocated by the share of the period's accrued "
              "recurring revenue")
WITHOUT_FEED = "without a subscription source (canonical runs): "
WITH_FEED = "with the opt-in subscription lifecycle (#963): "
LTV_WITHOUT_FEED = (f"{WITHOUT_FEED}{BOOKINGS}; no gross margin is applied, and no churn or "
                    "renewal is known")
LTV_WITH_FEED = (f"{WITH_FEED}accrued recurring revenue (exact MRR x time, never cash) less "
                 "accrual cost of revenue, i.e. the observed gross margin is applied; nothing "
                 f"is projected beyond the horizon; {ALLOCATION}")
PAYBACK_WITHOUT_FEED = (f"{WITHOUT_FEED}{BOOKINGS}; acquiring contract value is spread evenly "
                        "over its term, and no gross margin is applied")
PAYBACK_WITH_FEED = (f"{WITH_FEED}acquiring MRR x observed gross margin of the horizon; "
                     f"{ALLOCATION}")
HORIZON = "observation horizon [window start, horizon end), horizon end >= window end"
HEADCOUNT_BASIS = ("headcount basis: every employee is a headcount of 1 and never an FTE; "
                   "hr.revenue_per_fte weighs employees by FTE")
FTE_TERMS = ("FTE = contracted weekly hours / standard weekly hours of the effective-dated "
             "contract terms workforce_recruiting records when contract_terms is configured "
             "(#960, opt-in: the canonical run records none); a missing FTE is never taken as 1")
SAME_OWNER = ("one owner: the revenue job and the workforce_recruiting job are components of "
              "one admitted organization (#496), read from their job attestations (#964); "
              "with ownership supplied and no shared owner the metric is not calculable, and "
              "without it no owner is established, so the value stays a proxy")

METRICS: tuple[UnitEconomicsMetric, ...] = (
    UnitEconomicsMetric(
        "finance.cac", "minor currency units per acquired customer", WINDOW,
        "accounts acquired in the window (the cohort); cost: acquisition cost items whose "
        "window equals the metric window, one currency", COHORT, BLENDED,
        "sum(acquisition cost in the window) / count(acquisition cohort)",
        Derivability.PROXY, (SPEND, SALES_COST),
        proxy_for="marketing-only CAC: understates CAC by the sales cost",
        missing="sales cost of the same owner and period as the marketing cost: no SOSE "
                "domain posts it (#739 postings read by posted_acquisition_costs, #961)"),
    UnitEconomicsMetric(
        "finance.ltv", "minor currency units per acquired customer", HORIZON,
        "every account of the cohort, including those that signed nothing after acquisition "
        "(no survivorship)", COHORT, "contracts of the cohort's own accounts only",
        "sum(contract amount of the cohort's contracts signed in the horizon) / "
        "count(acquisition cohort)",
        Derivability.PROXY, (LTV_WITHOUT_FEED, LTV_WITH_FEED),
        proxy_for="realized booked value per acquired customer to the horizon on canonical "
                  "runs, not a projected lifetime value; with the opt-in subscription lifecycle "
                  "and a cost-of-revenue pool, observed accrual margin with the pool allocated "
                  "(derived with per-account cost of revenue)",
        missing=SUBSCRIPTION_SOURCE),
    UnitEconomicsMetric(
        "finance.cac_payback_months", "months", f"{WINDOW}; contracts signed by the horizon",
        "the cohort of finance.cac", COHORT, BLENDED,
        "finance.cac / (sum(acquiring contract amount / term_months) / count(cohort))",
        Derivability.PROXY, (SPEND, SALES_COST, PAYBACK_WITHOUT_FEED, PAYBACK_WITH_FEED),
        proxy_for="months of straight-line contract value (not gross margin) to repay "
                  "CAC (marketing-only unless sales cost is supplied); with the opt-in "
                  "subscription lifecycle, acquiring MRR x observed gross margin (derived with "
                  "a derived CAC and per-account cost of revenue)",
        missing=f"full CAC, and {SUBSCRIPTION_SOURCE}"),
    UnitEconomicsMetric(
        "finance.ltv_cac_ratio", "ratio", f"{WINDOW}; {HORIZON}",
        "the cohort of finance.cac", COHORT, BLENDED, "finance.ltv / finance.cac",
        Derivability.PROXY, (SPEND, SALES_COST, NO_RETENTION,
                             "inherits the assumptions of finance.ltv in each mode"),
        proxy_for="booked value to the horizon over CAC (marketing-only unless sales cost "
                  "is supplied)",
        missing="the inputs missing for finance.ltv and finance.cac"),
    UnitEconomicsMetric(
        "finance.ltv_projected", "minor currency units per acquired customer",
        f"{HORIZON}, then projected without end",
        "the cohort of finance.ltv", COHORT, "subscriptions and cost of revenue of the cohort's "
                                             "own accounts only",
        "observed finance.ltv + sum(MRR at horizon end x observed gross margin / observed "
        "monthly churn rate) / count(cohort)",
        Derivability.PROXY,
        ("constant monthly churn after the horizon", "gross margin of the horizon persists",
         "a projection, never observed revenue"),
        proxy_for="a projected lifetime value, never observed: computable from the opt-in "
                  "sales_pipeline subscription lifecycle (#963) and a cost-of-revenue source",
        missing="an observed lifetime: a projection stays a proxy by construction",
        catalog=False),
    UnitEconomicsMetric(
        "hr.revenue_per_employee", "minor currency units per employee",
        f"{WINDOW}; the revenue period must equal the window",
        "every employee employed at some time in the window, weighted by the share of the "
        "window employed: leavers count for their employed time (no survivorship); an "
        "absent employee is still employed",
        "none (a period ratio)", "revenue of the owner in the window; employees of the "
                                 "workforce source",
        "revenue in the window / time-weighted mean headcount in the window",
        Derivability.PROXY, (HEADCOUNT_BASIS, SAME_OWNER),
        proxy_for="with bookings as revenue, or without a shared owner; derived only when "
                  "revenue is recognized revenue from the #740 financial report and its "
                  "order_to_cash job shares the admitted organization of the workforce job",
        missing="a composition that binds order_to_cash and workforce_recruiting to one "
                "organization: the canonical runs compose neither (#964 supplies the check)"),
    UnitEconomicsMetric(
        "hr.revenue_per_fte", "minor currency units per FTE", WINDOW,
        "as hr.revenue_per_employee, each weighted by its FTE", "none (a period ratio)",
        "as hr.revenue_per_employee", "revenue in the window / time-weighted mean FTE",
        Derivability.PROXY, (FTE_TERMS, SAME_OWNER),
        proxy_for="with bookings as revenue, or without a shared owner; derived only as "
                  "hr.revenue_per_employee and when every employee of the window has FTE terms",
        missing="a composition that binds order_to_cash and workforce_recruiting to one "
                "organization, and contract terms recorded by the workforce run",
        catalog=False),
)
BY_ID: Mapping[str, UnitEconomicsMetric] = {metric.metric_id: metric for metric in METRICS}
