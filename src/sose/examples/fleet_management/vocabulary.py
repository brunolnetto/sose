"""Configured attributes of the Fleet population (#771).

Every value is a ``CounterRandomSource`` draw on the ``population`` stream, keyed by
the identity of the entity it belongs to and named by mechanism, so it does not
depend on the order in which entities are generated. Plates and VINs are synthetic
configured attributes, not keys (specification, section 8.1).

Values that are a pure function of another attribute are not drawn and not stored:
labels follow the entity's ordinal, and tank capacity and the licence class a
vehicle requires follow its vehicle class (#763). ``label``, ``tank_capacity_l`` and
``required_licence_class`` derive them.
"""

from __future__ import annotations

from collections.abc import Sequence

from sose.core.randomness import CounterRandomSource

STREAM = "population"

CURRENCIES = ("BRL", "USD", "EUR")
# Minor-unit exponent of each currency (ISO 4217): amounts are stored as integers.
CURRENCY_EXPONENTS = {"BRL": 2, "USD": 2, "EUR": 2}
# Products a fuel transaction sells (#767). "flex" is a vehicle capability, not a
# product: a flex vehicle buys gasoline or ethanol.
FUEL_PRODUCTS = ("gasoline", "ethanol", "diesel")
# (vehicle class, weight, licence class, tank capacity in litres, fuel types)
VEHICLE_CLASSES: tuple[tuple[str, int, str, float, tuple[str, ...]], ...] = (
    ("car", 30, "B", 50.0, ("gasoline", "ethanol", "flex")),
    ("light_van", 35, "B", 80.0, ("diesel", "flex")),
    ("light_truck", 25, "C", 150.0, ("diesel",)),
    ("heavy_truck", 10, "E", 400.0, ("diesel",)),
)
LICENCE_CLASSES = ("B", "C", "E")
LICENCE_WEIGHTS = (50, 35, 15)
MAX_INITIAL_ODOMETER_KM = 300_000
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_VIN_ALPHABET = "0123456789ABCDEFGHJKLMNPRSTUVWXYZ"  # VIN excludes I, O and Q


def _draw(source: CounterRandomSource, entity: str, mechanism: str, index: int = 0) -> float:
    return source.uniform(stream=STREAM, entity_id=entity, mechanism=mechanism, draw_index=index)


def _pick(draw: float, weights: Sequence[int]) -> int:
    target = draw * sum(weights)
    cumulative = 0
    for index, weight in enumerate(weights[:-1]):
        cumulative += weight
        if target < cumulative:
            return index
    return len(weights) - 1


def _code(value: int, alphabet: str, length: int) -> str:
    chars = []
    for _ in range(length):
        value, digit = divmod(value, len(alphabet))
        chars.append(alphabet[digit])
    return "".join(reversed(chars))


def _integer(draw: float, bound: int) -> int:
    return int(draw * bound)


_LABELS = {
    "fleet_tenant": "Customer {:05d}",
    "fleet_fleet": "Fleet {:03d}",
    "fleet_driver": "Driver {:06d}",
}
_CLASSES = {row[0]: row for row in VEHICLE_CLASSES}


def label(entity_type: str, ordinal: int) -> str:
    """The synthetic display label of a tenant, fleet or driver: its 1-based ordinal."""
    return _LABELS[entity_type].format(ordinal + 1)


def vehicle_class(name: str) -> tuple[str, int, str, float, tuple[str, ...]]:
    """The vocabulary row of a vehicle class; ``KeyError`` for an unknown class."""
    return _CLASSES[name]


def tank_capacity_l(vehicle_class_name: str) -> float:
    return vehicle_class(vehicle_class_name)[3]


def required_licence_class(vehicle_class_name: str) -> str:
    return vehicle_class(vehicle_class_name)[2]


def tenant_attributes(source: CounterRandomSource, tenant: str) -> dict[str, object]:
    currency = CURRENCIES[_pick(_draw(source, tenant, "currency"), (1,) * len(CURRENCIES))]
    return {"currency": currency}


def vehicle_attributes(source: CounterRandomSource, vehicle: str) -> dict[str, object]:
    kind, _, _, _, fuels = VEHICLE_CLASSES[
        _pick(_draw(source, vehicle, "vehicle_class"), [row[1] for row in VEHICLE_CLASSES])
    ]
    fuel = fuels[_pick(_draw(source, vehicle, "fuel_type"), (1,) * len(fuels))]
    plate = _integer(_draw(source, vehicle, "plate"), 26**4 * 10**3)
    letters, digits = divmod(plate, 10**3)
    head = _code(letters, _LETTERS, 4)
    return {
        "vehicle_class": kind,
        "fuel_type": fuel,
        # Mercosur layout LLLNLNN.
        "plate": f"{head[:3]}{digits // 100}{head[3]}{digits % 100:02d}",
        "vin": "9" + "".join(
            _code(_integer(_draw(source, vehicle, "vin", part), len(_VIN_ALPHABET) ** 8),
                  _VIN_ALPHABET, 8)
            for part in range(2)
        ),
        "initial_odometer_km": _integer(_draw(source, vehicle, "initial_odometer"),
                                        MAX_INITIAL_ODOMETER_KM),
    }


def driver_attributes(source: CounterRandomSource, driver: str) -> dict[str, object]:
    licence = LICENCE_CLASSES[_pick(_draw(source, driver, "licence_class"), LICENCE_WEIGHTS)]
    return {"licence_class": licence}
