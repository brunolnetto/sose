"""Adapters from persisted domain records to unit-economics facts (#741).

Each adapter reads only what its domain persisted and labels it with a
:class:`SourceRef`. Nothing here writes, and nothing reads wall-clock time.

- ``marketing_costs``: campaign spend of ``marketing_funnel`` (#733) over the
  window. The budget pacing is assumed, so the evidence is ``assumed``. The domain
  does not persist its currency: the caller states it (``MarketingFunnelConfig.currency``).
- ``sales_customers``: accounts and contracts of one ``sales_pipeline`` (#732),
  with the time each contract was signed. An account is acquired when its first
  signed contract is new business (sales-pipeline specification section 12).
- ``workforce_employees``: hire and exit of each ``workforce_recruiting`` (#734)
  employee, and its effective-dated FTE terms when the run recorded
  ``contract_terms`` (#960; opt-in, the canonical run records none).
- ``revenue_from_report``: recognized revenue of one owner and period from the
  #740 financial report; ``bookings_revenue``: signed contract value as a proxy.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Any

from sose.accounting import FigureStatus, StatementKey, ValueStatus
from sose.examples.marketing_funnel.foundation import CAMPAIGN, DAY
from sose.examples.marketing_funnel.metrics import read_records
from sose.examples.sales_pipeline import vocabulary as sales
from sose.examples.sales_pipeline.history import PipelineFacts, read_facts
from sose.examples.workforce_recruiting.entities import EMPLOYEE
from sose.examples.workforce_recruiting.history import load_history
from sose.organizational.model_spec import EvidenceClass

from .facts import (
    Account,
    AcquisitionCost,
    Contract,
    CustomerFacts,
    EmployeeSpan,
    FteTerm,
    RevenueFigure,
    SourceRef,
    Window,
    WorkforceFacts,
    as_fraction,
)
from .results import NotCalculable, single_currency


def observed_until(persistence: Any, job_id: str) -> datetime | None:
    """The committed logical time of the job that wrote the source, if it ran."""
    position = persistence.simulation_position(owner_id=job_id)
    return None if position is None else position.logical_time


PACING = "spend = daily_budget_minor x live days in the window (assumed budget pacing)"


def marketing_costs(persistence: Any, window: Window, *, currency: str,
                    job_id: str) -> tuple[AcquisitionCost, ...]:
    """One cost per recorded campaign: its budget over its live time inside the window.

    A campaign that was not live in the window costs a genuine 0. A store without
    any campaign yields no cost, which the projector reports as a missing source.
    """
    records = read_records(persistence, start_at=window.start, observed_until=window.end)
    ref = SourceRef("marketing_funnel", job_id, EvidenceClass.ASSUMED,
                    observed_until(persistence, job_id), PACING)
    launched, ended = records.at(CAMPAIGN, "launch"), records.at(CAMPAIGN, "end")
    day = as_fraction(DAY)
    costs = []
    for campaign_id, budget in sorted(records.budgets.items()):
        live = (window.overlap(launched[campaign_id], ended.get(campaign_id))
                if campaign_id in launched else timedelta(0))
        costs.append(AcquisitionCost(f"marketing_funnel:{campaign_id}", "marketing", currency,
                                     budget * as_fraction(live) / day, window, ref))
    return tuple(costs)


def stored_entities(persistence: Any) -> tuple[Any, ...]:
    """Committed entities, through ``entity_reads`` or one core unit of work (#978).

    ``unit_economics`` may not import ``core`` or ``persistence`` (ADR-0021): this is
    the local copy of ``sose.core.entity_reads.entity_reads_of(...).entities()``.
    """
    reader = getattr(persistence, "entities", None)
    if callable(reader):
        return tuple(reader())
    with persistence.transaction() as uow:
        return tuple(uow.entities())


def _contracts(persistence: Any, facts: PipelineFacts) -> dict[str, list[Contract]]:
    pipeline_id = facts.pipeline_id
    stored = {entity.id: entity.attributes for entity in stored_entities(persistence)
              if entity.entity_type == sales.CONTRACT
              and entity.attributes.get("pipeline_id") == pipeline_id}
    by_account: dict[str, list[Contract]] = defaultdict(list)
    for item in facts.contracts:
        attributes = stored[item.id]
        by_account[attributes["account_id"]].append(Contract(
            item.id, facts.opportunity(item.opportunity_id).kind, item.currency,
            item.contract_amount_minor, attributes["term_months"], item.signed_at))
    return by_account


def sales_customers(persistence: Any, pipeline_id: str) -> CustomerFacts:
    """Accounts with their contracts; won and open opportunities are counted, never customers."""
    facts = read_facts(persistence, pipeline_id)
    by_account = _contracts(persistence, facts)
    accounts = tuple(Account(account_id, tuple(contracts))
                     for account_id, contracts in sorted(by_account.items()))
    closes = [item.close for item in facts.opportunities]
    won = sum(1 for close in closes if close is not None and close.to_state == sales.WON)
    ref = SourceRef("sales_pipeline", pipeline_id, EvidenceClass.OBSERVED,
                    observed_until(persistence, pipeline_id))
    return CustomerFacts(ref,
                         accounts, won_opportunities=won,
                         open_opportunities=sum(1 for close in closes if close is None))


def _fte_terms(attributes: dict) -> tuple[FteTerm, ...]:
    """FTE = contracted weekly hours / standard weekly hours of each recorded term."""
    return tuple(FteTerm(datetime.fromisoformat(item["effective_from"]),
                         Fraction(item["weekly_hours"]) / Fraction(item["standard_weekly_hours"]),
                         item["owner"], item["provenance"])
                 for item in attributes.get("contract_terms", ()))


WORKFORCE_NOTE = ("hire = employee created_at, exit = separate transition; FTE = weekly_hours / "
                  "standard_weekly_hours of each contract term, when recorded")


def workforce_employees(persistence: Any, job_id: str) -> WorkforceFacts:
    history = load_history(persistence, owner_id=job_id)
    employees = tuple(EmployeeSpan(record.entity_id, record.created_at, record.first("separate"),
                                   _fte_terms(record.attributes))
                      for record in history.of(EMPLOYEE))
    return WorkforceFacts(
        SourceRef("workforce_recruiting", job_id, EvidenceClass.OBSERVED,
                  observed_until(persistence, job_id), WORKFORCE_NOTE),
        employees)


def revenue_from_report(report: Any, *, owner_id: str, period: str, currency: str,
                        value_status: ValueStatus = ValueStatus.OBSERVED) -> RevenueFigure:
    """``finance.revenue`` of the owner's consolidated statement for one ``YYYY-MM`` period."""
    evidence = (EvidenceClass.OBSERVED if value_status is ValueStatus.OBSERVED
                else EvidenceClass.ASSUMED)
    window = Window.month(period)
    ref = SourceRef("accounting", f"{owner_id}:{period}", evidence, window.end,
                    "recognized revenue from postings (#739, #740) of a closed period")
    try:
        figure = report.value("finance.revenue", StatementKey(owner_id, period, currency,
                                                              value_status, None))
    except KeyError:
        return RevenueFigure("recognized", currency, window, None, ref,
                             f"no {currency} statement of {owner_id} for {period}")
    if figure.status is not FigureStatus.PUBLISHED:
        return RevenueFigure("recognized", currency, window, None, ref,
                             f"finance.revenue is {figure.status.value}: {figure.reason}")
    return RevenueFigure("recognized", currency, window, int(figure.value), ref)


def bookings_revenue(customers: CustomerFacts, window: Window, *, currency: str) -> RevenueFigure:
    """Contract value signed in the window, every account and kind: a proxy for revenue.

    With the sales source present, no contract signed in the window is a genuine 0.
    """
    signed = [item for account in customers.accounts for item in account.contracts
              if window.contains(item.signed_at)]
    try:
        single_currency((currency, *(item.currency for item in signed)), "bookings")
    except NotCalculable as error:
        return RevenueFigure("bookings", currency, window, None, customers.source, str(error))
    return RevenueFigure("bookings", currency, window,
                         sum(item.amount_minor for item in signed), customers.source)
