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

# The reference payment's fields, which the payment intake does not read.
_REFERENCE_ONLY = {"amount": 125.0, "currency": "USD", "processor_capacity": 1,
                   "settlement_delay": timedelta(hours=2)}


class PaymentIntake(BaseModel):
    """Opt-in (#1077): authorize or decline the payments billing domains request.

    ``decline_probability`` is an assumed model parameter (EvidenceClass ``assumed``):
    the chance that one request is declined.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    decline_probability: float = Field(default=0.05, ge=0.0, le=1.0, allow_inf_nan=False)


class CardsPaymentsConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 168

    amount: float = Field(default=125.0, gt=0)
    currency: str = "USD"
    processor_capacity: int = Field(default=1, ge=1)
    settlement_delay: timedelta = Field(
        default=timedelta(hours=2),
        gt=timedelta(0),
    )

    # Opt-in (#1077): decide the payments other domains request by boundary message,
    # instead of the reference payment. Omitted from the serialized configuration
    # when unset, so canonical configurations are unchanged.
    payment_intake: PaymentIntake | None = None

    @model_validator(mode="after")
    def _intake_reads_its_own_fields(self) -> "CardsPaymentsConfig":
        if self.payment_intake is None:
            return self
        for name, default in _REFERENCE_ONLY.items():
            if getattr(self, name) != default:
                raise ValueError(f"payment_intake ignores {name}: each payment takes the amount and "
                                 "currency of its request, and is not captured or settled")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.payment_intake is None:
            data.pop("payment_intake", None)
        return data
