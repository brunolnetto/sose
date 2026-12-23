"""Cohort-matched attribution of CAC and payback through the lead bridge (#962).

The window's acquisition cohort (``acquisition.cohort``) is split by the campaign of
the marketing lead each account's acquiring contract came from: acquiring contract
-> opportunity -> sales lead -> recorded ``LeadBridge`` -> ``MarketingLead`` ->
campaign (converting by default, or first touch). Each campaign cohort gets its own
CAC (that campaign's spend in the window / its bridged acquisitions) and payback.

Nothing is guessed. An acquired account whose sales lead stores no marketing lead id
(or that has no lead) is in the ``unbridged`` bucket; one whose link names a
marketing lead absent from the marketing source, or another owner, is in the
``unresolved`` bucket, as is one whose marketing lead recorded no campaign for the
chosen touch (a funnel lead may have no converting campaign), and so is every account
whose marketing lead id is linked from more than one sales lead: one marketing lead
cannot source several customers, and none of them is chosen. Both buckets are always reported, with their accounts, and
get no CAC: their cost is not attributable. A campaign without a cost item has a
``not_calculable`` CAC, never a 0; a campaign that cost money but acquired nobody
has an ``undefined`` CAC.

An empty cohort is ``undefined`` (as in ``acquisition``), a missing source
``not_calculable``. Attribution is ``derived`` when every account of the cohort is
bridged and resolved, else a ``proxy`` (part of the cohort is unattributed). It
describes bridge coverage only: it can be ``derived`` while a cohort's CAC is
``not_calculable``, for example when the campaign's cost is missing. The CAC and payback
of each campaign cohort stay ``proxy`` metrics: only campaign spend is attributable
to a campaign (no sales cost), and payback uses straight-line contract value.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction

from .acquisition import EMPTY_COHORT, cohort
from .bridge import BridgeFacts, LeadBridge, MarketingLead, MarketingLeads, Touch
from .catalog import BY_ID, Derivability
from .facts import Account, AcquisitionCost, CustomerFacts, SourceRef, Window
from .results import (
    NotCalculable,
    Status,
    Undefined,
    UnitEconomicsResult,
    failed,
    ratio,
    require_coverage,
    single_currency,
    weakest,
)

UNBRIDGED = "unbridged"
UNRESOLVED = "unresolved"
CAMPAIGN_COST_PREFIX = "marketing_funnel:"
CAC, PAYBACK = "finance.cac", "finance.cac_payback_months"
COHORT_CAC = ("cohort-matched: campaign spend in the window / accounts of the window's cohort "
              "bridged to the campaign; marketing-only, no sales cost is attributable to a "
              "campaign")
UNBRIDGED_REASON = ("acquired accounts whose sales lead stores no marketing lead id: "
                    "unattributed, never guessed")
UNRESOLVED_REASON = ("acquired accounts whose marketing lead id is not a lead of the "
                     "marketing source, names another owner, is linked from more than one "
                     "sales lead, or whose lead recorded no campaign for the chosen touch: "
                     "unattributed, never guessed")

Member = tuple[Account, LeadBridge | None]


@dataclass(frozen=True, slots=True)
class AttributionInputs:
    """Customers, the lead bridge, marketing leads and campaign costs of one window."""

    customers: CustomerFacts | None = None
    bridge: BridgeFacts | None = None
    marketing: MarketingLeads | None = None
    costs: tuple[AcquisitionCost, ...] = ()
    touch: Touch = "converting"


@dataclass(frozen=True, slots=True)
class CohortAttribution:
    """A campaign cohort, or the ``unbridged`` or ``unresolved`` bucket.

    ``bridges`` keeps the owner and provenance of each account's link (empty for an
    unbridged account).
    """

    cohort: str
    accounts: tuple[str, ...]
    bridges: tuple[LeadBridge, ...]
    cac: UnitEconomicsResult
    payback: UnitEconomicsResult


@dataclass(frozen=True, slots=True)
class AttributionReport:
    window: Window
    attribution: Derivability
    cohorts: tuple[CohortAttribution, ...]
    sources: tuple[SourceRef, ...]
    coverage: Mapping[str, int] = field(default_factory=dict)
    reason: str = ""
    status: Status = Status.VALUE

    def cohort(self, key: str) -> CohortAttribution:
        return next(item for item in self.cohorts if item.cohort == key)


def _refs(inputs: AttributionInputs) -> tuple[SourceRef, ...]:
    refs = dict.fromkeys(cost.source for cost in inputs.costs)
    for facts in (inputs.customers, inputs.bridge, inputs.marketing):
        if facts is not None:
            refs[facts.source] = None
    return tuple(refs)


def _members(inputs: AttributionInputs, window: Window,
             refs: tuple[SourceRef, ...]) -> tuple[Account, ...]:
    named = (("sales_pipeline customers", inputs.customers), ("lead bridge", inputs.bridge),
             ("marketing leads", inputs.marketing))
    missing = [name for name, facts in named if facts is None]
    if missing:
        raise NotCalculable(f"no {missing} source: a win is never attributed by guess")
    require_coverage(refs, window.end)
    members = cohort(inputs.customers, window)
    if not members:
        raise Undefined(EMPTY_COHORT)
    return members


def _shared(bridge: BridgeFacts) -> frozenset[str]:
    """Marketing lead ids linked from more than one sales lead: none of them is chosen."""
    ids = [link.marketing_lead_id for link in bridge.bridges]
    return frozenset(lead_id for lead_id in ids if ids.count(lead_id) > 1)


def _key(inputs: AttributionInputs, account: Account, links: Mapping[str, LeadBridge],
         leads: Mapping[str, MarketingLead], shared: frozenset[str]
         ) -> tuple[str, LeadBridge | None]:
    contract = account.acquiring_contract
    link = links.get(inputs.bridge.contract_leads.get(contract.contract_id) or "")
    if link is None:
        return UNBRIDGED, None
    if link.marketing_lead_id in shared:
        return UNRESOLVED, link
    lead = leads.get(link.marketing_lead_id)
    campaign = None if lead is None else lead.campaign(inputs.touch)
    if campaign is None or link.owner != inputs.marketing.source.source_id:
        return UNRESOLVED, link
    return campaign, link


def _group(inputs: AttributionInputs, members: tuple[Account, ...],
           shared: frozenset[str]) -> dict[str, list[Member]]:
    links = {link.sales_lead_id: link for link in inputs.bridge.bridges}
    leads = {lead.lead_id: lead for lead in inputs.marketing.leads}
    groups: dict[str, list[Member]] = defaultdict(list)
    for account in members:
        key, link = _key(inputs, account, links, leads, shared)
        groups[key].append((account, link))
    return groups


def _campaign_costs(costs: tuple[AcquisitionCost, ...]) -> dict[str, list[AcquisitionCost]]:
    by_campaign: dict[str, list[AcquisitionCost]] = defaultdict(list)
    for cost in costs:
        if cost.category == "marketing" and cost.cost_id.startswith(CAMPAIGN_COST_PREFIX):
            by_campaign[cost.cost_id.removeprefix(CAMPAIGN_COST_PREFIX)].append(cost)
    return by_campaign


def _total(key: str, costs: list[AcquisitionCost], window: Window) -> tuple[str, Fraction]:
    if not costs:
        raise NotCalculable(f"no cost item for campaign {key}: a missing cost is never 0")
    if len({cost.cost_id for cost in costs}) != len(costs):
        raise NotCalculable(f"cost of campaign {key} supplied more than once")
    if any(cost.window != window for cost in costs):
        raise NotCalculable(f"cost of campaign {key} for another period than the window")
    currency = single_currency((cost.currency for cost in costs), f"cost of campaign {key}")
    return currency, sum((cost.amount_minor for cost in costs), Fraction(0))


def _guarded(metric_id: str, window: Window, refs: tuple[SourceRef, ...],
             compute: Callable[[], UnitEconomicsResult]) -> UnitEconomicsResult:
    try:
        return compute()
    except (Undefined, NotCalculable) as error:
        return failed(metric_id, window, error, refs)


def _error_type(result: UnitEconomicsResult) -> type[Exception]:
    return Undefined if result.status is Status.UNDEFINED else NotCalculable


def _value(metric_id: str, value: Fraction, window: Window, currency: str,
           accounts: tuple[Account, ...], refs: tuple[SourceRef, ...],
           coverage: dict[str, int]) -> UnitEconomicsResult:
    return UnitEconomicsResult(metric_id, Status.VALUE, value, Derivability.PROXY, weakest(refs),
                               window, currency, len(accounts), refs, coverage,
                               f"{COHORT_CAC}; {BY_ID[metric_id].proxy_for}")


def _campaign(key: str, members: list[Member], costs: list[AcquisitionCost], window: Window,
              refs: tuple[SourceRef, ...]) -> CohortAttribution:
    accounts = tuple(account for account, _ in members)
    coverage = {"cohort_accounts": len(accounts), "cost_items": len(costs)}

    def cac() -> UnitEconomicsResult:
        currency, total = _total(key, costs, window)
        empty = f"no account acquired in the window is bridged to campaign {key}"
        return _value(CAC, ratio(total, len(accounts), empty), window, currency, accounts,
                      refs, coverage)

    cac_result = _guarded(CAC, window, refs, cac)

    def payback() -> UnitEconomicsResult:
        if cac_result.status is not Status.VALUE:
            raise _error_type(cac_result)(f"{CAC} of campaign {key} is {cac_result.status.value}: "
                                      f"{cac_result.reason}")
        acquiring = [account.acquiring_contract for account in accounts]
        currency = single_currency([cac_result.currency, *(item.currency for item in acquiring)],
                                   f"CAC and acquiring contracts of campaign {key}")
        monthly = sum((item.monthly_minor for item in acquiring), Fraction(0)) / len(accounts)
        value = ratio(cac_result.value, monthly, "the cohort's monthly contract value is zero")
        return _value(PAYBACK, value, window, currency, accounts, refs, coverage)

    return CohortAttribution(key, tuple(account.account_id for account in accounts),
                             tuple(link for _, link in members if link is not None),
                             cac_result, _guarded(PAYBACK, window, refs, payback))


def _bucket(key: str, members: list[Member], window: Window, refs: tuple[SourceRef, ...],
            reason: str) -> CohortAttribution:
    accounts = tuple(account.account_id for account, _ in members)

    def result(metric_id: str) -> UnitEconomicsResult:
        return UnitEconomicsResult(metric_id, Status.NOT_CALCULABLE, None,
                                   BY_ID[metric_id].on_main, None, window,
                                   population=len(accounts), sources=refs, reason=reason)

    return CohortAttribution(key, accounts, tuple(link for _, link in members if link is not None),
                             result(CAC), result(PAYBACK))


def _coverage(inputs: AttributionInputs, groups: Mapping[str, list[Member]],
              costs: Mapping[str, list[AcquisitionCost]], shared: frozenset[str]
              ) -> dict[str, int]:
    acquired = sum(len(members) for members in groups.values())
    unattributed = len(groups.get(UNBRIDGED, ())) + len(groups.get(UNRESOLVED, ()))
    return {"acquisition_cohort": acquired, "attributed": acquired - unattributed,
            UNBRIDGED: len(groups.get(UNBRIDGED, ())), UNRESOLVED: len(groups.get(UNRESOLVED, ())),
            "bridges_recorded": len(inputs.bridge.bridges),
            "shared_marketing_lead": sum(1 for _, link in groups.get(UNRESOLVED, ())
                                         if link is not None and link.marketing_lead_id in shared),
            "campaign_cost_items": sum(len(items) for items in costs.values()),
            "unattributable_cost_items": len(inputs.costs) - sum(len(items)
                                                                 for items in costs.values())}


def attribute_cohorts(inputs: AttributionInputs, window: Window) -> AttributionReport:
    """CAC and payback per campaign cohort of ``window``, plus the unattributed buckets."""
    refs = _refs(inputs)
    try:
        members = _members(inputs, window, refs)
    except (Undefined, NotCalculable) as error:
        status = Status.UNDEFINED if isinstance(error, Undefined) else Status.NOT_CALCULABLE
        return AttributionReport(window, Derivability.NOT_DERIVABLE, (), refs, {}, str(error),
                                 status)
    shared = _shared(inputs.bridge)
    groups, costs = _group(inputs, members, shared), _campaign_costs(inputs.costs)
    campaigns = sorted((set(groups) | set(costs)) - {UNBRIDGED, UNRESOLVED})
    cohorts = (*(_campaign(key, groups.get(key, []), costs.get(key, []), window, refs)
                 for key in campaigns),
               _bucket(UNBRIDGED, groups.get(UNBRIDGED, []), window, refs, UNBRIDGED_REASON),
               _bucket(UNRESOLVED, groups.get(UNRESOLVED, []), window, refs, UNRESOLVED_REASON))
    coverage = _coverage(inputs, groups, costs, shared)
    unattributed = coverage[UNBRIDGED] + coverage[UNRESOLVED]
    attribution = Derivability.PROXY if unattributed else Derivability.DERIVED
    reason = (f"{unattributed} of {coverage['acquisition_cohort']} acquired accounts are not "
              "attributed to a campaign" if unattributed else "")
    return AttributionReport(window, attribution, cohorts, refs, coverage, reason)
