from datetime import datetime, timedelta
from typing import Any, Literal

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

# The reference journal's fields, which the posting intake does not read.
_REFERENCE_ONLY = {"amount": 1000.0, "currency": "USD", "reconciliation_outcome": "match",
                   "close_delay": timedelta(hours=2)}


class PostingIntake(BaseModel):
    """Opt-in (#1077): journal the ``ledger.postable_fact`` messages of any domain.

    It has no parameter yet: the chart is ``sose.reference`` and the period of a
    fact is the month of its instant.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


class RecordToReportConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 420
    amount: float = Field(default=1000.0, gt=0)
    currency: str = "USD"
    reconciliation_outcome: Literal["match", "unmatched"] = "match"
    close_delay: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))

    # Opt-in (#1077): journal the postable facts other domains hand over, instead of
    # the reference journal. Omitted from the serialized configuration when unset,
    # so canonical configurations are unchanged.
    posting_intake: PostingIntake | None = None

    @model_validator(mode="after")
    def _intake_reads_its_own_fields(self) -> "RecordToReportConfig":
        if self.posting_intake is None:
            return self
        for name, default in _REFERENCE_ONLY.items():
            if getattr(self, name) != default:
                raise ValueError(f"posting_intake ignores {name}: each journal entry takes the amount and "
                                 "currency of its fact")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.posting_intake is None:
            data.pop("posting_intake", None)
        return data
