from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .population_config import SupplierPopulation
from .requisition_config import MaterialIntake
from .simulation import ORIGIN

# The canonical happy path's fields, which the supplier population does not read.
_HAPPY_PATH_ONLY = {"quantity": 10.0, "receipt_outcome": "accepted", "auto_consume_inventory": True}


class P2PConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 42
    quantity: float = Field(default=10.0, gt=0)
    receipt_outcome: Literal["accepted", "partial", "rejected"] = "accepted"
    auto_consume_inventory: bool = True

    # Opt-in (#1028): a population of suppliers with contracts by SKU that buys the
    # reorders of a warehouse network, instead of the canonical happy path. Omitted
    # from the serialized configuration when unset, so canonical configurations are
    # unchanged.
    population: SupplierPopulation | None = None
    # Opt-in (#1077): the population also buys the ``p2p.material_requested`` v1
    # demands of these domains. Needs ``population``; omitted when unset.
    material_intake: MaterialIntake | None = None

    @model_validator(mode="after")
    def _population_reads_its_own_fields(self) -> "P2PConfig":
        if self.population is None:
            if self.material_intake is not None:
                raise ValueError("material_intake needs population: the supplier population buys the demands")
            return self
        for name, default in _HAPPY_PATH_ONLY.items():
            if getattr(self, name) != default:
                raise ValueError(f"population ignores {name}: the supplier population buys the reorder's "
                                 "quantity and receives it whole")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_population(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in ("population", "material_intake"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data
