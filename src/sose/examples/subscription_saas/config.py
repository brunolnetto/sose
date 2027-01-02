from datetime import datetime, timedelta
from typing import Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .sales_intake import SalesIntake
from .simulation import ORIGIN


class SubscriptionSaaSConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 1531

    customer_id: str = "customer-1"
    initial_plan: str = "basic"
    term_duration: timedelta = Field(
        default=timedelta(days=30),
        gt=timedelta(0),
    )
    target_plan: str | None = "pro"
    plan_change_after: timedelta = Field(
        default=timedelta(days=5),
        gt=timedelta(0),
    )
    auto_progress_plan_change: bool = True

    # Opt-in (#1079): subscribe the customers of the contracts the Sales Pipeline
    # wins, received by boundary message, instead of the configured customer.
    # Omitted from the serialized configuration when unset, so canonical
    # configurations are unchanged.
    sales_intake: SalesIntake | None = None

    @model_validator(mode="after")
    def _intake_progresses(self) -> "SubscriptionSaaSConfig":
        if self.sales_intake is not None and not self.auto_progress_plan_change:
            raise ValueError("sales_intake requires auto_progress_plan_change=true: a paused job "
                             "would receive no won contract")
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_intake(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.sales_intake is None:
            data.pop("sales_intake", None)
        return data
