"""Sales Pipeline StateCharts: topology, guards and recorded attributes (#732)."""

from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.domain.entity import Entity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.statecharts import ContractChart, LeadChart, OpportunityChart

AT = "2026-01-05T09:00:00+00:00"
CLOSE = "2026-02-05T09:00:00+00:00"

CHARTS = (
    (LeadChart, v.LEAD_STATES, v.LEAD_FINAL_STATES, v.LEAD_EVENTS),
    (OpportunityChart, v.OPPORTUNITY_STATES, v.OPPORTUNITY_FINAL_STATES, v.OPPORTUNITY_EVENTS),
    (ContractChart, v.CONTRACT_STATES, v.CONTRACT_FINAL_STATES, v.CONTRACT_EVENTS),
)


@pytest.mark.parametrize(("chart", "states", "finals", "events"), CHARTS)
def test_each_chart_matches_the_vocabulary(chart, states, finals, events) -> None:
    assert tuple(state.id for state in chart.states) == states
    assert {state.id for state in chart.states if state.final} == finals
    assert {event.id for event in chart.events} == set(events)
    assert chart.allow_event_without_transition is False


def _machine(chart, state: str, **attributes):
    entity = Entity(id="x", entity_type="t", state=state, attributes=dict(attributes))
    return chart(model=entity, state_field="state"), entity


def test_a_lead_records_its_decision() -> None:
    machine, lead = _machine(LeadChart, "qualified")
    with pytest.raises(TransitionNotAllowed):
        machine.send("convert", opportunity_id=None)
    machine.send("convert", opportunity_id="opp-1")
    assert (lead.state, lead.attributes) == ("converted", {"opportunity_id": "opp-1"})
    machine, lead = _machine(LeadChart, "new")
    machine.send("disqualify", reason="unreachable")
    assert lead.attributes == {"disqualification_reason": "unreachable"}


def test_an_opportunity_appends_revisions_and_records_its_outcome() -> None:
    machine, opportunity = _machine(OpportunityChart, "qualification", amount_minor=10,
                                    expected_close_at=CLOSE, revisions=[[AT, 10, CLOSE]])
    machine.send("revise", revised_at=AT, amount_minor=12)
    assert opportunity.attributes["revisions"] == [[AT, 10, CLOSE], [AT, 12, CLOSE]]
    machine.send("propose")
    machine.send("negotiate")
    with pytest.raises(TransitionNotAllowed):
        machine.send("win", contract_id="c-1", contract_signed=False)
    with pytest.raises(TransitionNotAllowed):
        machine.send("win", contract_id=None, contract_signed=True)
    with pytest.raises(TransitionNotAllowed):
        machine.send("lose", reason="price", contract_signed=True)
    machine.send("win", contract_id="c-1", contract_signed=True)
    assert (opportunity.state, opportunity.attributes["contract_id"]) == (v.WON, "c-1")


def test_closed_and_signed_states_accept_no_event() -> None:
    machine, _ = _machine(OpportunityChart, v.LOST)
    for event in ("revise", "propose", "lose", "win"):
        with pytest.raises(TransitionNotAllowed):
            machine.send(event, revised_at=AT, amount_minor=1, reason="price")
    machine, _ = _machine(ContractChart, "signed")
    with pytest.raises(TransitionNotAllowed):
        machine.send("withdraw")
    machine, contract = _machine(ContractChart, "drafted")
    machine.send("withdraw")
    assert contract.state == "withdrawn"
