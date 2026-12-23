"""Cohort-matched CAC and payback through the marketing-to-sales lead bridge (#962).

Accounts a and b are bridged to campaign c1 (b first touched c2), c has no marketing
lead id, d is bridged to a lead the marketing source does not know, and e is bridged
but acquired after the window. The blended CAC of the window would divide all spend
by four accounts; the cohort-matched CAC of c1 divides c1's spend by two.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from fractions import Fraction

import pytest

from sose.organizational.model_spec import EvidenceClass
from sose.unit_economics import (
    Account,
    AcquisitionCost,
    Contract,
    CustomerFacts,
    Derivability,
    SourceRef,
    Status,
    Window,
)
from sose.unit_economics.attribution import (
    UNBRIDGED,
    UNRESOLVED,
    AttributionInputs,
    attribute_cohorts,
)
from sose.unit_economics.bridge import BridgeFacts, LeadBridge, MarketingLead, MarketingLeads

JAN = Window(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC))
FAR = datetime(2026, 6, 1, tzinfo=UTC)
SALES = SourceRef("sales_pipeline", "sales-1", EvidenceClass.OBSERVED, FAR)
MARKETING = SourceRef("marketing_funnel", "mkt-1", EvidenceClass.OBSERVED, FAR)
SPEND = SourceRef("marketing_funnel", "mkt-1", EvidenceClass.ASSUMED, FAR, "pacing")
TEAM = SourceRef("sales_costs", "team-1", EvidenceClass.OBSERVED, FAR)


def _at(month: int, day: int) -> datetime:
    return datetime(2026, month, day, tzinfo=UTC)


def _account(name: str, amount: int, signed_at: datetime, term: int = 12) -> Account:
    return Account(name, (Contract(f"{name}1", "new_business", "USD", amount, term, signed_at),))


CUSTOMERS = CustomerFacts(SALES, (
    _account("a", 1_200, _at(1, 10)),
    _account("b", 2_400, _at(1, 12)),
    _account("c", 3_600, _at(1, 20), term=6),
    _account("d", 600, _at(1, 25)),
    _account("e", 9_000, _at(2, 3)),
))
CONTRACT_LEADS = {"a1": "lead-a", "b1": "lead-b", "c1": "lead-c", "d1": "lead-d", "e1": "lead-e"}
HANDOFF = "SQL handoff"
BRIDGES = (
    LeadBridge("lead-a", "m1", "mkt-1", HANDOFF),
    LeadBridge("lead-b", "m2", "mkt-1", HANDOFF),
    LeadBridge("lead-d", "m-gone", "mkt-1", HANDOFF),
    LeadBridge("lead-e", "m3", "mkt-1", HANDOFF),
)
BRIDGE = BridgeFacts(SALES, CONTRACT_LEADS, BRIDGES)
LEADS = MarketingLeads(MARKETING, (MarketingLead("m1", "c1", "c1"), MarketingLead("m2", "c2", "c1"),
                                   MarketingLead("m3", "c2", "c2")))


def _cost(campaign: str, amount: int, *, window: Window = JAN, currency: str = "USD"
          ) -> AcquisitionCost:
    return AcquisitionCost(f"marketing_funnel:{campaign}", "marketing", currency,
                           Fraction(amount), window, SPEND)


COSTS = (_cost("c1", 3_600), _cost("c2", 500),
         AcquisitionCost("sales:team-1", "sales", "USD", Fraction(9_999), JAN, TEAM))
INPUTS = AttributionInputs(CUSTOMERS, BRIDGE, LEADS, COSTS)


def test_mixed_cohort_is_split_by_campaign_with_visible_unattributed_buckets() -> None:
    report = attribute_cohorts(INPUTS, JAN)
    assert [item.cohort for item in report.cohorts] == ["c1", "c2", UNBRIDGED, UNRESOLVED]
    c1 = report.cohort("c1")
    assert c1.accounts == ("a", "b")
    assert [(link.owner, link.provenance) for link in c1.bridges] == [("mkt-1", HANDOFF)] * 2
    # 3 600 / 2 bridged accounts, not (3 600 + 500 [+ 9 999]) / 4 acquired accounts.
    assert c1.cac.status is Status.VALUE and c1.cac.value == 1_800
    assert c1.cac.population == 2 and c1.cac.currency == "USD"
    # monthly value (100 + 200) / 2 = 150: 1 800 / 150 = 12 months.
    assert c1.payback.value == 12
    assert c1.cac.derivability is Derivability.PROXY
    assert c1.cac.evidence is EvidenceClass.ASSUMED
    assert "cohort-matched" in c1.cac.reason
    assert report.cohort(UNBRIDGED).accounts == ("c",)
    assert report.cohort(UNRESOLVED).accounts == ("d",)
    assert report.attribution is Derivability.PROXY
    assert report.reason == "2 of 4 acquired accounts are not attributed to a campaign"
    assert report.coverage == {"acquisition_cohort": 4, "attributed": 2, UNBRIDGED: 1,
                               UNRESOLVED: 1, "bridges_recorded": 4, "shared_marketing_lead": 0,
                               "campaign_cost_items": 2,
                               "unattributable_cost_items": 1}


def test_unbridged_win_is_never_attributed() -> None:
    report = attribute_cohorts(INPUTS, JAN)
    bucket = report.cohort(UNBRIDGED)
    assert bucket.bridges == ()
    for result in (bucket.cac, bucket.payback):
        assert result.status is Status.NOT_CALCULABLE and result.value is None
        assert result.population == 1 and "never guessed" in result.reason
    assert all("c" not in item.accounts for item in report.cohorts if item.cohort != UNBRIDGED)


def test_bridged_wins_only_make_attribution_derived() -> None:
    customers = dataclasses.replace(CUSTOMERS, accounts=CUSTOMERS.accounts[:2])
    report = attribute_cohorts(dataclasses.replace(INPUTS, customers=customers), JAN)
    assert report.attribution is Derivability.DERIVED and report.reason == ""
    assert report.cohort(UNBRIDGED).accounts == () == report.cohort(UNRESOLVED).accounts
    assert report.cohort("c1").cac.value == 1_800


def test_a_campaign_that_spent_but_acquired_nobody_is_undefined() -> None:
    c2 = attribute_cohorts(INPUTS, JAN).cohort("c2")
    assert c2.accounts == ()
    assert c2.cac.status is Status.UNDEFINED and c2.cac.value is None
    assert c2.payback.status is Status.UNDEFINED


def test_first_touch_attribution_moves_b_to_c2() -> None:
    report = attribute_cohorts(dataclasses.replace(INPUTS, touch="first_touch"), JAN)
    assert report.cohort("c1").cac.value == 3_600
    assert report.cohort("c2").accounts == ("b",)
    assert report.cohort("c2").cac.value == 500


def test_missing_cost_never_becomes_zero() -> None:
    report = attribute_cohorts(dataclasses.replace(INPUTS, costs=COSTS[1:]), JAN)
    c1 = report.cohort("c1")
    assert c1.accounts == ("a", "b")
    assert c1.cac.status is Status.NOT_CALCULABLE and c1.cac.value is None
    assert "missing cost is never 0" in c1.cac.reason
    assert c1.payback.status is Status.NOT_CALCULABLE and c1.payback.value is None


@pytest.mark.parametrize(("costs", "message"), [
    ((_cost("c1", 3_600), _cost("c1", 3_600)), "more than once"),
    ((_cost("c1", 3_600, window=Window(JAN.start, FAR)),), "another period"),
])
def test_unusable_campaign_cost_is_not_calculable(costs, message) -> None:
    c1 = attribute_cohorts(dataclasses.replace(INPUTS, costs=costs), JAN).cohort("c1")
    assert c1.cac.status is Status.NOT_CALCULABLE and message in c1.cac.reason


def test_payback_needs_one_currency() -> None:
    inputs = dataclasses.replace(INPUTS, costs=(_cost("c1", 3_600, currency="EUR"),))
    c1 = attribute_cohorts(inputs, JAN).cohort("c1")
    assert c1.cac.value == 1_800 and c1.cac.currency == "EUR"
    assert c1.payback.status is Status.NOT_CALCULABLE and "currency" in c1.payback.reason


def test_a_link_to_another_owner_is_unresolved() -> None:
    leads = dataclasses.replace(LEADS, source=dataclasses.replace(MARKETING, source_id="mkt-2"))
    report = attribute_cohorts(dataclasses.replace(INPUTS, marketing=leads), JAN)
    assert report.cohort(UNRESOLVED).accounts == ("a", "b", "d")
    assert report.cohort("c1").accounts == ()


@pytest.mark.parametrize("missing", ["customers", "bridge", "marketing"])
def test_a_missing_source_attributes_nothing(missing) -> None:
    report = attribute_cohorts(dataclasses.replace(INPUTS, **{missing: None}), JAN)
    assert report.attribution is Derivability.NOT_DERIVABLE and report.cohorts == ()
    assert report.status is Status.NOT_CALCULABLE
    assert "never attributed by guess" in report.reason


def test_a_source_not_observed_through_the_window_attributes_nothing() -> None:
    short = dataclasses.replace(SALES, observed_until=_at(1, 15))
    report = attribute_cohorts(dataclasses.replace(INPUTS, bridge=dataclasses.replace(
        BRIDGE, source=short)), JAN)
    assert report.cohorts == () and "not observed until" in report.reason


def test_a_lead_without_a_campaign_for_the_touch_is_unresolved() -> None:
    leads = dataclasses.replace(LEADS, leads=(MarketingLead("m1", "c1", None), *LEADS.leads[1:]))
    report = attribute_cohorts(dataclasses.replace(INPUTS, marketing=leads), JAN)
    assert report.cohort(UNRESOLVED).accounts == ("a", "d")
    assert report.cohort("c1").accounts == ("b",)


def test_the_bridge_reads_the_domains_own_entity_types() -> None:
    from sose.examples.marketing_funnel.foundation import LEAD
    from sose.examples.sales_pipeline import vocabulary as sales
    from sose.unit_economics import bridge

    assert (bridge.SALES_LEAD, bridge.SALES_OPPORTUNITY, bridge.SALES_CONTRACT) == (
        sales.LEAD, sales.OPPORTUNITY, sales.CONTRACT)
    assert bridge.MARKETING_LEAD == LEAD


def test_one_marketing_lead_linked_from_several_sales_leads_is_never_split() -> None:
    fan_out = tuple(LeadBridge(f"lead-{name}", "m1", "mkt-1", HANDOFF) for name in "abcd")
    report = attribute_cohorts(dataclasses.replace(
        INPUTS, bridge=dataclasses.replace(BRIDGE, bridges=fan_out)), JAN)
    assert report.cohort(UNRESOLVED).accounts == ("a", "b", "c", "d")
    assert report.cohort("c1").accounts == ()
    assert report.cohort("c1").cac.status is Status.UNDEFINED
    assert report.coverage["shared_marketing_lead"] == 4
    assert report.coverage["attributed"] == 0
    assert report.attribution is Derivability.PROXY
    assert "more than one sales lead" in report.cohort(UNRESOLVED).cac.reason


def test_a_shared_link_outside_the_window_still_blocks_attribution() -> None:
    bridges = (*BRIDGES, LeadBridge("lead-late", "m1", "mkt-1", HANDOFF))
    report = attribute_cohorts(dataclasses.replace(
        INPUTS, bridge=dataclasses.replace(BRIDGE, bridges=bridges)), JAN)
    assert report.cohort(UNRESOLVED).accounts == ("a", "d")
    assert report.cohort("c1").accounts == ("b",)
    assert report.coverage["shared_marketing_lead"] == 1


def test_an_empty_cohort_is_undefined_not_derived() -> None:
    customers = dataclasses.replace(CUSTOMERS, accounts=CUSTOMERS.accounts[4:])
    report = attribute_cohorts(dataclasses.replace(INPUTS, customers=customers), JAN)
    assert report.status is Status.UNDEFINED
    assert report.attribution is Derivability.NOT_DERIVABLE and report.cohorts == ()
    assert "cohort is empty" in report.reason
