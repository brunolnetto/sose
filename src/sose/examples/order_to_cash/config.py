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
_RETRY_DEFAULTS = (timedelta(hours=1), timedelta(hours=6))
_COLLECTION_ONLY = {"auto_collect": True, "collection_promise": False, "overdue_delay": timedelta(hours=2)}


class CardBilling(BaseModel):
    """Opt-in (#1077): pay the due receivable by card, retrying a declined payment.

    Assumed model parameters (EvidenceClass ``assumed``): ``max_attempts`` card
    payments at most, the next one requested ``retry_after_min`` to
    ``retry_after_max`` (a seeded draw) after a decline. After the last decline the
    receivable is overdue and goes to collection.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_attempts: int = Field(default=3, ge=1, le=10)
    retry_after_min: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    retry_after_max: timedelta = Field(default=timedelta(hours=6), gt=timedelta(0))

    @model_validator(mode="after")
    def _retries_are_usable(self) -> "CardBilling":
        if self.retry_after_min > self.retry_after_max:
            raise ValueError("retry_after_min must not exceed retry_after_max")
        if self.max_attempts == 1 and (self.retry_after_min, self.retry_after_max) != _RETRY_DEFAULTS:
            raise ValueError("retry_after_min and retry_after_max need max_attempts > 1: a single attempt "
                             "is never retried")
        return self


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
                raise ValueError(f"card_billing ignores {name}: the receivable is collected on a card "
                                 "authorization and goes to collection after the last decline")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_billing(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.card_billing is None:
            data.pop("card_billing", None)
        return data
