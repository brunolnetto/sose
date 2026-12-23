"""CAC, LTV, CAC payback and LTV/CAC over one acquisition cohort (#741).

All four read the same cohort: the accounts whose first signed contract is a
new-business contract signed in the window (``Account.acquired_at``). A won or
open opportunity is never a customer, an expansion contract never acquires, and
an account that was a customer before the window is not in the cohort. CAC
divides the window's acquisition cost by that cohort, never by the whole
customer base. Payback and LTV/CAC are only formed from a CAC and an LTV of the
same cohort and currency.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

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

EMPTY_COHORT = "no account was acquired in the window: the cohort is empty"
PARTIAL_CAC = {
    "sales": "marketing-only CAC: understates CAC by the sales cost",
    "marketing": "sales-only CAC: understates CAC by the marketing cost",
}


@dataclass(frozen=True, slots=True)
class AcquisitionInputs:
    """Cost items and customer facts; ``horizon_end`` bounds LTV (default: the window end)."""

    costs: tuple[AcquisitionCost, ...] = ()
    customers: CustomerFacts | None = None
    horizon_end: datetime | None = None


def cohort(customers: CustomerFacts, window: Window) -> tuple[Account, ...]:
    return tuple(account for account in customers.accounts if window.contains(account.acquired_at))


def _customers(inputs: AcquisitionInputs) -> CustomerFacts:
    if inputs.customers is None:
        raise NotCalculable("no customer acquisition source: sales_pipeline facts were not "
                            "supplied, and an opportunity or a visitor is never a customer")
    return inputs.customers


def _members(inputs: AcquisitionInputs, window: Window) -> tuple[Account, ...]:
    members = cohort(_customers(inputs), window)
    if not members:
        raise Undefined(EMPTY_COHORT)
    return members


def _duplicated(ids: list[str]) -> list[str]:
    return sorted({cost_id for cost_id in ids if ids.count(cost_id) > 1})


def _one_source_per_category(costs: tuple[AcquisitionCost, ...]) -> None:
    """A category from two source domains (funnel spend and posted expense) may double count."""
    domains: dict[str, set[str]] = {}
    for cost in costs:
        domains.setdefault(cost.category, set()).add(cost.source.domain)
    doubled = {category: sorted(found) for category, found in sorted(domains.items())
               if len(found) > 1}
    if doubled:
        raise NotCalculable(f"acquisition cost of one category from more than one source "
                            f"domain may count the same spend twice: {doubled}")


def _usable(costs: tuple[AcquisitionCost, ...], window: Window) -> None:
    """Refuse unusable, duplicated or misdated cost items, each named."""
    checks = (
        ("acquisition cost recorded but unusable",
         [f"{cost.cost_id} ({cost.reason})" for cost in costs if cost.amount_minor is None]),
        ("acquisition cost supplied more than once", _duplicated([c.cost_id for c in costs])),
        ("acquisition cost for another period than the window",
         [cost.cost_id for cost in costs if cost.window != window]),
    )
    for message, found in checks:
        if found:
            raise NotCalculable(f"{message}: {sorted(found)}")


def _cost_total(costs: tuple[AcquisitionCost, ...], window: Window) -> tuple[str, Fraction]:
    if not costs:
        raise NotCalculable("no acquisition cost source was supplied; a missing cost is never 0")
    _usable(costs, window)
    _one_source_per_category(costs)
    currency = single_currency((cost.currency for cost in costs), "acquisition cost")
    return currency, sum((cost.amount_minor for cost in costs), Fraction(0))


def _refs(inputs: AcquisitionInputs) -> tuple[SourceRef, ...]:
    refs = dict.fromkeys(cost.source for cost in inputs.costs)
    if inputs.customers is not None:
        refs[inputs.customers.source] = None
    return tuple(refs)


def _coverage(inputs: AcquisitionInputs, members: tuple[Account, ...]) -> dict[str, int]:
    customers = inputs.customers
    return {"acquisition_cohort": len(members), "cost_items": len(inputs.costs),
            "won_opportunities_seen": customers.won_opportunities,
            "open_opportunities_seen": customers.open_opportunities}


def _guard(metric_id: str, window: Window, refs: tuple[SourceRef, ...],
           compute: Callable[[], UnitEconomicsResult]) -> UnitEconomicsResult:
    try:
        return compute()
    except (Undefined, NotCalculable) as error:
        return failed(metric_id, window, error, refs)


def cac(inputs: AcquisitionInputs, window: Window) -> UnitEconomicsResult:
    refs = _refs(inputs)

    def compute() -> UnitEconomicsResult:
        currency, total = _cost_total(inputs.costs, window)
        _customers(inputs)
        require_coverage(refs, window.end)
        members = _members(inputs, window)
        categories = [cost.category for cost in inputs.costs]
        missing = sorted(set(PARTIAL_CAC) - set(categories))
        derivability = Derivability.PROXY if missing else Derivability.DERIVED
        reason = "; ".join(f"no {category} cost source for the window: {PARTIAL_CAC[category]}"
                           for category in missing)
        coverage = {**_coverage(inputs, members),
                    **{f"{category}_cost_items": categories.count(category)
                       for category in sorted(PARTIAL_CAC)}}
        return UnitEconomicsResult(
            "finance.cac", Status.VALUE, total / len(members), derivability, weakest(refs),
            window, currency, len(members), refs, coverage, reason)

    return _guard("finance.cac", window, refs, compute)


def _horizon(inputs: AcquisitionInputs, window: Window) -> Window:
    end = window.end if inputs.horizon_end is None else inputs.horizon_end
    if end < window.end:
        raise ValueError("the LTV horizon ends before the acquisition window")
    return Window(window.start, end)


def ltv(inputs: AcquisitionInputs, window: Window) -> UnitEconomicsResult:
    refs = _refs(inputs)[-1:] if inputs.customers is not None else ()
    horizon = _horizon(inputs, window)

    def compute() -> UnitEconomicsResult:
        _customers(inputs)
        require_coverage(refs, horizon.end)
        members = _members(inputs, window)
        signed = [item for account in members for item in account.contracts
                  if horizon.contains(item.signed_at)]
        currency = single_currency((item.currency for item in signed), "cohort contracts")
        total = sum(item.amount_minor for item in signed)
        coverage = {**_coverage(inputs, members), "contracts_signed_in_horizon": len(signed)}
        return UnitEconomicsResult(
            "finance.ltv", Status.VALUE, Fraction(total, len(members)), Derivability.PROXY,
            weakest(refs), horizon, currency, len(members), refs, coverage,
            BY_ID["finance.ltv"].proxy_for)

    return _guard("finance.ltv", horizon, refs, compute)


def _require(result: UnitEconomicsResult) -> Fraction:
    if result.status is Status.UNDEFINED:
        raise Undefined(f"{result.metric_id} is undefined: {result.reason}")
    if result.status is Status.NOT_CALCULABLE:
        raise NotCalculable(f"{result.metric_id} is not calculable: {result.reason}")
    return result.value


def cac_payback(inputs: AcquisitionInputs, window: Window,
                cac_result: UnitEconomicsResult) -> UnitEconomicsResult:
    refs = _refs(inputs)

    def compute() -> UnitEconomicsResult:
        cost = _require(cac_result)
        members = _members(inputs, window)
        acquiring = [account.acquiring_contract for account in members]
        currency = single_currency([cac_result.currency, *(item.currency for item in acquiring)],
                                   "CAC and acquiring contracts")
        monthly = sum((item.monthly_minor for item in acquiring), Fraction(0)) / len(members)
        value = ratio(cost, monthly, "the cohort's monthly contract value is zero")
        return UnitEconomicsResult(
            "finance.cac_payback_months", Status.VALUE, value, Derivability.PROXY,
            weakest(refs), window, currency, len(members), refs, _coverage(inputs, members),
            BY_ID["finance.cac_payback_months"].proxy_for)

    return _guard("finance.cac_payback_months", window, refs, compute)


def ltv_cac_ratio(inputs: AcquisitionInputs, window: Window, ltv_result: UnitEconomicsResult,
                  cac_result: UnitEconomicsResult) -> UnitEconomicsResult:
    refs = _refs(inputs)

    def compute() -> UnitEconomicsResult:
        value, cost = _require(ltv_result), _require(cac_result)
        if (ltv_result.population != cac_result.population
                or ltv_result.window.start != cac_result.window.start):
            raise NotCalculable("LTV and CAC are of different cohorts")
        single_currency((ltv_result.currency, cac_result.currency), "LTV and CAC")
        return UnitEconomicsResult(
            "finance.ltv_cac_ratio", Status.VALUE, ratio(value, cost, "CAC is zero"),
            Derivability.PROXY, weakest(refs), ltv_result.window, None, cac_result.population,
            refs, dict(cac_result.coverage), BY_ID["finance.ltv_cac_ratio"].proxy_for)

    return _guard("finance.ltv_cac_ratio", window, refs, compute)


def measure_acquisition(inputs: AcquisitionInputs, window: Window
                        ) -> dict[str, UnitEconomicsResult]:
    cac_result, ltv_result = cac(inputs, window), ltv(inputs, window)
    results = (cac_result, ltv_result, cac_payback(inputs, window, cac_result),
               ltv_cac_ratio(inputs, window, ltv_result, cac_result))
    return {result.metric_id: result for result in results}
