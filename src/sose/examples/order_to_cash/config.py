from datetime import datetime, timedelta
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from sose.domain.config import DomainConfig

from .simulation import ORIGIN

# The collection fields card billing does not read: it collects on the authorization.
_COLLECTION_ONLY = {"auto_collect": True, "collection_promise": False, "overdue_delay": timedelta(hours=2)}


class CardBilling(BaseModel):
    """Opt-in (#1077): collect the receivable on the card outcome Cards & Payments sends back.

    It has no parameter yet.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


class OrderToCashConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 336
    amount: float = Field(default=250.0, gt=0)
    currency: str = "USD"
    partial_fulfillment: bool = False
    due_delay: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))
    overdue_delay: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))
    auto_collect: bool = True
    collection_promise: bool = False

    # Opt-in (#1077): the due receivable waits for a card payment outcome instead of
    # collecting at once. Omitted from the serialized configuration when unset, so
    # canonical configurations are unchanged.
    card_billing: CardBilling | None = None

    @model_validator(mode="after")
    def _billing_reads_its_own_fields(self) -> "OrderToCashConfig":
        if self.card_billing is None:
            return self
        for name, default in _COLLECTION_ONLY.items():
            if getattr(self, name) != default:
                raise ValueError(f"card_billing ignores {name}: the receivable is collected on the card "
                                 "authorization and marked overdue on a decline")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_billing(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.card_billing is None:
            data.pop("card_billing", None)
        return data
