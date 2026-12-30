"""#1059: problems that spread to another shipment at the same hub or with the same carrier."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.examples.logistics.config import LogisticsConfig
from sose.examples.logistics.intake_config import FulfillmentIntake, RouteExceptions
from sose.examples.logistics.route_plan import EXCEPTION, MAX_READINGS, Reading, plan
from sose.examples.logistics.route_spread import Route, spread_routes

START = LogisticsConfig().start_at
SPREAD = {"probability": 1.0, "within": "PT30M"}
INTAKE = FulfillmentIntake(delay_probability=0.6, carrier_change_probability=0.3, hubs=("hub-a", "hub-b"),
                           pickup_delay_max=timedelta(hours=2),
                           route_exceptions=RouteExceptions(probability=0.8, spread=SPREAD))


def test_an_unset_spread_is_omitted_and_a_spread_that_does_nothing_is_refused():
    assert "spread" not in RouteExceptions().model_dump(mode="json")
    assert "spread" not in FulfillmentIntake(route_exceptions={}).model_dump_json()
    assert RouteExceptions(spread={}).model_dump(mode="json")["spread"] == {"probability": 0.25, "within": "PT2H"}
    for spread in ({"probability": 0.0}, {"within": "PT0S"}, {"other": 1}):
        with pytest.raises(ValidationError):
            RouteExceptions(spread=spread)


def _routes(count: int, *, received_late: bool = False) -> list[Route]:
    routes = []
    for index in range(count):
        handed = START + timedelta(minutes=17 * index)
        own = plan(INTAKE, seed=3, shipment_id=f"s{index:02}", handed_at=handed, units=1,
                   origin_warehouse="dc-east").readings
        received = own[-1].observed_at if received_late else handed
        routes.append(Route(f"s{index:02}", received, own))
    return routes


def _spread(routes):
    return spread_routes(routes, INTAKE.route_exceptions.spread, hubs=INTAKE.hubs, seed=3)


def _check_spread(reading: Reading, before: Reading, after: Reading, own: dict) -> None:
    source, key = reading.cause
    (problem,) = [r for r in own[source] if r.key == key]
    assert problem.kind == EXCEPTION and problem.cause is None and reading.reason == problem.reason
    assert problem.observed_at < reading.observed_at <= problem.observed_at + INTAKE.route_exceptions.spread.within
    assert before.observed_at < problem.observed_at and reading.observed_at < after.observed_at
    assert (reading.location, reading.carrier) == (before.location, before.carrier)
    assert before.carrier == problem.carrier or (before.location == problem.location
                                                 and before.location in INTAKE.hubs)


def test_a_problem_reaches_a_shipment_under_way_at_its_hub_or_with_its_carrier():
    routes = _routes(40)
    own = {route.shipment_id: route.readings for route in routes}
    spread = _spread(routes)
    seen = 0
    for shipment_id, readings in spread.items():
        assert [r.sequence for r in readings] == list(range(1, len(readings) + 1))
        assert readings[-1].kind == "delivered" and len(readings) <= MAX_READINGS
        assert [replace(r, sequence=0) for r in readings if r.cause is None] == [
            replace(r, sequence=0) for r in own[shipment_id]]
        reached = [r for r in readings if r.cause is not None]
        assert len({r.leg for r in reached}) == len(reached)  # at most one per leg
        for position, reading in enumerate(readings):
            if reading.cause is not None:
                seen += 1
                assert reading.cause[0] != shipment_id
                _check_spread(reading, readings[position - 1], readings[position + 1], own)
    assert seen


def test_the_spread_does_not_depend_on_the_order_of_the_routes():
    routes = _routes(25)
    assert _spread(routes) == _spread(list(reversed(routes)))


def test_a_problem_of_a_shipment_not_yet_received_reaches_nobody():
    spread = _spread(_routes(25, received_late=True))
    assert not [r for readings in spread.values() for r in readings if r.cause is not None]


def test_a_shipment_not_under_way_at_the_problem_is_not_reached():
    first = _routes(1)[0]
    problem = Reading(1, EXCEPTION, "hub-a", first.readings[0].carrier, first.readings[0].observed_at,
                      reason="weather", leg=1, key="exception:1")
    after = replace(problem, observed_at=first.readings[-1].observed_at + timedelta(hours=1), key="exception:2")
    tight = replace(problem, observed_at=first.readings[1].observed_at - timedelta(seconds=1), key="exception:3")
    other = Route("zz", START, (problem, after, tight))
    assert _spread([first, other])[first.shipment_id] == first.readings
