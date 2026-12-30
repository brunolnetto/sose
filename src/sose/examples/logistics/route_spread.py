"""Problems that spread from one shipment to another (#1059).

With ``route_exceptions.spread``, a shipment's own ``exception`` reading (its
problem on the way, :func:`.route_plan.route_exception`) can reach another
shipment that shares its hub or its carrier at that instant. The routes of the
received deliveries are then read together:

- **Who is reached.** A problem of shipment A observed at ``t`` reaches another
  shipment B only when the job had received A by ``t`` (``received_at <= t``),
  B is under way at ``t`` (its last reading strictly before ``t``, its next one at
  least two seconds after it), and B's last reading before ``t`` names A's
  carrier, or A's location when that location is a hub. A counter draw on stream
  :data:`STREAM`, keyed by ``("logistics_delivery", B, A)`` and A's problem
  (mechanism ``spread:exception:<n>``), decides with ``spread.probability``.
- **The reading.** B records an ``exception`` reading at ``t`` plus a draw in
  ``[1 s, within]`` (``spread_at:exception:<n>``), strictly before its next reading, with the location and
  carrier of B's last reading and the reason of A's problem. Its cause is A's
  problem, and it causes B's next reading, so the chain crosses from A to B and
  goes on to B's delivery. B's reading before it is not a cause: it only came
  before, which ``sequence`` and ``observed_at`` keep.
- **Bounds.** A leg of B takes at most one spread problem, the earliest. A spread
  problem does not spread again and does not move B's later readings, so the
  delivery stays B's last reading, and the only one.

Every causal edge goes to a strictly earlier ``observed_at``, so the causal graph
has no cycle, across shipments too. The result is a function of the seed, the
shipments' own plans and the ``received_at`` of the received deliveries, which is
durable state a restart reads back. The part of a route the clock has reached
never changes later: a problem observed at ``t`` adds readings after ``t`` only,
from shipments received by ``t``.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sose.core.randomness import CounterRandomSource

from .intake_chart import DELIVERY
from .intake_config import ExceptionSpread
from .route_plan import EXCEPTION, Reading

STREAM = "logistics/exception_spread"
SPREAD = "spread"
_SECOND = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class Route:
    """A received shipment's own readings, and when the job received it."""

    shipment_id: str
    received_at: datetime
    readings: tuple[Reading, ...]


def _problems(routes: Iterable[Route]) -> list[tuple[str, Reading]]:
    """The own problems the job knew the shipment of by their instant, in shipment order."""
    return [(route.shipment_id, reading) for route in routes for reading in route.readings
            if reading.kind == EXCEPTION and reading.cause is None and route.received_at <= reading.observed_at]


class _Reach:
    """Whether, and how, one problem reaches one other shipment."""

    def __init__(self, spread: ExceptionSpread, hubs: frozenset[str], seed: int) -> None:
        self.spread, self.hubs = spread, hubs
        self.source = CounterRandomSource(root_seed=seed)

    def _uniform(self, target: str, source: str, mechanism: str) -> float:
        return self.source.uniform(stream=STREAM, entity_id=(DELIVERY, target, source), mechanism=mechanism)

    def _shares(self, position: Reading, problem: Reading) -> bool:
        return position.carrier == problem.carrier or (
            position.location == problem.location and position.location in self.hubs)

    def __call__(self, target: Route, times: list[datetime], source: str, problem: Reading) -> Reading | None:
        at, readings = problem.observed_at, target.readings
        index = bisect_left(times, at)
        if index in (0, len(readings)) or readings[index].observed_at - at < 2 * _SECOND:
            return None
        before, after = readings[index - 1], readings[index]
        if not self._shares(before, problem):
            return None
        if self._uniform(target.shipment_id, source, f"{SPREAD}:{problem.key}") >= self.spread.probability:
            return None
        room = min(self.spread.within, after.observed_at - at - _SECOND) - _SECOND
        draw = self._uniform(target.shipment_id, source, f"{SPREAD}_at:{problem.key}")
        when = at + _SECOND + timedelta(seconds=int(room.total_seconds() * draw))
        return Reading(0, EXCEPTION, before.location, before.carrier, when, reason=problem.reason,
                       leg=after.leg, key=f"{SPREAD}:{source}:{problem.key}", cause=(source, problem.key))


def merge(readings: Iterable[Reading], spread: Iterable[Reading]) -> tuple[Reading, ...]:
    """The readings in observation order, numbered from one."""
    combined = sorted((*readings, *spread), key=lambda reading: reading.observed_at)
    return tuple(replace(reading, sequence=sequence) for sequence, reading in enumerate(combined, start=1))


def _reached(target: Route, problems: Iterable[tuple[str, Reading]], reach: _Reach) -> list[Reading]:
    """The earliest spread problem of each leg of ``target``."""
    times = [reading.observed_at for reading in target.readings]
    chosen: dict[int, Reading] = {}
    for source, problem in problems:
        if source == target.shipment_id:
            continue
        reading = reach(target, times, source, problem)
        if reading is None:
            continue
        held = chosen.get(reading.leg)
        if held is None or (reading.observed_at, reading.key) < (held.observed_at, held.key):
            chosen[reading.leg] = reading
    return list(chosen.values())


class Spreader:
    """The routes with the problems that reached them, each worked out when first asked for.

    A route is reached only by problems observed while it is under way, so each
    route reads only the problems of its own time window: a settled delivery that
    nobody asks about costs its own plan, never a scan of the problems.
    """

    def __init__(self, routes: Iterable[Route], spread: ExceptionSpread, *, hubs: Iterable[str],
                 seed: int) -> None:
        self.routes = {route.shipment_id: route for route in routes}
        self._problems = sorted(_problems(self.routes.values()),
                                key=lambda item: (item[1].observed_at, item[0], item[1].key))
        self._times = [problem.observed_at for _, problem in self._problems]
        self._reach = _Reach(spread, frozenset(hubs), seed)
        self._merged: dict[str, tuple[Reading, ...]] = {}

    def route(self, shipment_id: str) -> tuple[Reading, ...]:
        if shipment_id not in self._merged:
            target = self.routes[shipment_id]
            low = bisect_right(self._times, target.readings[0].observed_at)
            high = bisect_left(self._times, target.readings[-1].observed_at)
            window = self._problems[low:high]
            self._merged[shipment_id] = merge(target.readings, _reached(target, window, self._reach))
        return self._merged[shipment_id]


def spread_routes(routes: Iterable[Route], spread: ExceptionSpread, *, hubs: Iterable[str],
                  seed: int) -> dict[str, tuple[Reading, ...]]:
    """Every route with the problems that reached it from the other routes."""
    spreader = Spreader(routes, spread, hubs=hubs, seed=seed)
    return {shipment_id: spreader.route(shipment_id) for shipment_id in sorted(spreader.routes)}
