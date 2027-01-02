"""Configuration of the canonical Sales Pipeline reference run (#732).

The canonical run is deterministic: each configured case states its path
(won, lost at a stage, or disqualified), and the stage delays state when each step
happens. These values are assumed, synthetic parameters, never empirical
frequencies or durations. Quotas are exogenous targets supplied as input (#710);
the simulation never produces or changes them.

Amounts are integers in minor units of ``currency``; a discount is in basis points.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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

from . import vocabulary as v
from .forecast_config import SalesForecastConfig
from .intake_config import MarketingIntake

ORIGIN = datetime(2026, 1, 5, 9, tzinfo=UTC)
DAY = timedelta(days=1)

Outcome = Literal["won", "lost", "disqualified"]
OpenStage = Literal["qualification", "proposal", "negotiation"]
LossReason = Literal["competitor", "price", "no_decision", "timing"]
Kind = Literal["new_business", "expansion"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StageDelays(_Frozen):
    """Time a case spends in a step before its next event (assumed parameters)."""

    work: timedelta = Field(default=DAY, gt=timedelta(0))
    qualify: timedelta = Field(default=2 * DAY, gt=timedelta(0))
    propose: timedelta = Field(default=3 * DAY, gt=timedelta(0))
    negotiate: timedelta = Field(default=4 * DAY, gt=timedelta(0))
    sign: timedelta = Field(default=3 * DAY, gt=timedelta(0))
    expected_cycle: timedelta = Field(default=30 * DAY, gt=timedelta(0))


class MarketingLeadLink(_Frozen):
    """The ``marketing_funnel`` lead a sales lead was created from (#962), never guessed.

    ``owner`` names who holds the marketing lead (the ``marketing_funnel`` run or job
    id), ``provenance`` how the link was established (for example the SQL handoff).
    """

    marketing_lead_id: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    provenance: str = Field(min_length=1)


class SalesCase(_Frozen):
    """One prospect or customer the pipeline works, and the path it takes.

    ``marketing_lead`` is opt-in (#962): when unset it is omitted from the serialized
    case, so canonical configurations and their bytes are unchanged.
    """

    account: str = Field(min_length=1)
    rep: str = Field(min_length=1)
    kind: Kind = "new_business"
    arrives_after: timedelta = Field(default=timedelta(0), ge=timedelta(0))
    amount_minor: int = Field(gt=0)
    outcome: Outcome = "won"
    lost_at: OpenStage = "negotiation"
    loss_reason: LossReason = "no_decision"
    revised_amount_minor: int | None = Field(default=None, gt=0)
    discount_bp: int = Field(default=0, ge=0, lt=10_000)
    term_months: int = Field(default=12, gt=0)
    marketing_lead: MarketingLeadLink | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_marketing_lead(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.marketing_lead is None:
            data.pop("marketing_lead", None)
        return data

    @model_validator(mode="after")
    def _expansion_has_no_lead(self) -> SalesCase:
        if self.kind == v.EXPANSION and self.outcome == "disqualified":
            raise ValueError("an expansion opportunity has no lead to disqualify")
        if self.kind == v.EXPANSION and self.marketing_lead is not None:
            raise ValueError("an expansion opportunity has no lead to bridge to marketing")
        return self


_ASSUMED_LIFECYCLE = ("assumed synthetic subscription lifecycle of the sales_pipeline "
                      "configuration: MRR = signed contract value / term_months, renewal "
                      "decisions drawn with the configured probabilities")


class SubscriptionLifecycle(_Frozen):
    """Opt-in subscription lifecycle of the customer accounts (#963).

    Without it the run records no subscription, so canonical configurations and
    their bytes are unchanged. With it, every account's signed contracts become one
    co-termed subscription: the first signed contract starts it, a contract signed
    while it is active expands it, and at the end of each term (the starting
    contract's ``term_months``) one seeded draw decides churn (``churn_probability``),
    contraction by ``contraction_bp`` (``contraction_probability``) or renewal.
    ``owner`` answers for the subscriptions (for example the billing system of
    record, or the organization whose books carry the revenue); ``provenance`` says
    where the lifecycle comes from. The probabilities are assumed model parameters,
    never empirical frequencies.
    """

    owner: str = Field(min_length=1)
    provenance: str = Field(default=_ASSUMED_LIFECYCLE, min_length=1)
    churn_probability: float = Field(default=0.2, ge=0.0, le=1.0)
    contraction_probability: float = Field(default=0.2, ge=0.0, le=1.0)
    contraction_bp: int = Field(default=2_000, gt=0, lt=10_000)

    @model_validator(mode="after")
    def _probabilities_sum_to_at_most_one(self) -> SubscriptionLifecycle:
        if self.churn_probability + self.contraction_probability > 1.0:
            raise ValueError("churn_probability + contraction_probability exceeds 1")
        return self


class QuotaInput(_Frozen):
    """An exogenous sales target for one rep over a half-open period."""

    rep: str = Field(min_length=1)
    period_start: datetime
    period_end: datetime
    amount_minor: int = Field(gt=0)

    @model_validator(mode="after")
    def _period_is_ordered(self) -> QuotaInput:
        if self.period_start.tzinfo is None or self.period_end.tzinfo is None:
            raise ValueError("quota periods are timezone-aware")
        if self.period_end <= self.period_start:
            raise ValueError("a quota period ends after it starts")
        return self


DEFAULT_CASES = (
    SalesCase(account="account-a", rep="rep-1", amount_minor=5_000_000,
              revised_amount_minor=4_500_000, discount_bp=1_000),
    SalesCase(account="account-b", rep="rep-1", amount_minor=3_000_000, outcome="lost",
              lost_at="negotiation", loss_reason="competitor"),
    SalesCase(account="account-c", rep="rep-1", arrives_after=DAY, amount_minor=2_000_000,
              discount_bp=500),
    SalesCase(account="account-d", rep="rep-2", arrives_after=DAY, amount_minor=1_000_000,
              outcome="disqualified"),
    SalesCase(account="account-e", rep="rep-2", arrives_after=2 * DAY, amount_minor=4_000_000,
              outcome="lost", lost_at="proposal", loss_reason="timing"),
    SalesCase(account="account-a", rep="rep-2", kind="expansion", arrives_after=2 * DAY,
              amount_minor=1_500_000),
)
QUARTER_END = datetime(2026, 4, 1, tzinfo=UTC)
DEFAULT_QUOTAS = (
    QuotaInput(rep="rep-1", period_start=datetime(2026, 1, 1, tzinfo=UTC),
               period_end=QUARTER_END, amount_minor=10_000_000),
    QuotaInput(rep="rep-2", period_start=datetime(2026, 1, 1, tzinfo=UTC),
               period_end=QUARTER_END, amount_minor=8_000_000),
)


class SalesPipelineConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = DAY
    random_seed: int = 42
    currency: str = Field(default="USD", min_length=3, max_length=3)
    reps: tuple[str, ...] = ("rep-1", "rep-2")
    rep_capacity: int = Field(default=2, gt=0)
    delays: StageDelays = StageDelays()
    cases: tuple[SalesCase, ...] = DEFAULT_CASES
    quotas: tuple[QuotaInput, ...] = DEFAULT_QUOTAS
    # Opt-in pipeline forecast (#757), read by workload mode only; omitted from the
    # serialized configuration when unset, so canonical configurations are unchanged.
    forecast: SalesForecastConfig | None = None
    # Opt-in subscription lifecycle of the customer accounts (#963); omitted from the
    # serialized configuration when unset, so canonical configurations are unchanged.
    subscriptions: SubscriptionLifecycle | None = None
    # Opt-in (#1079): work the leads the Marketing funnel accepts, received by boundary
    # message, instead of the configured cases. Omitted from the serialized
    # configuration when unset, so canonical configurations are unchanged.
    marketing_intake: MarketingIntake | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_options(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for name in ("forecast", "subscriptions", "marketing_intake"):
            if getattr(self, name) is None:
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def _forecast_on_the_tick_grid(self) -> SalesPipelineConfig:
        if self.forecast is not None and self.forecast.period % self.tick_step:
            raise ValueError("forecast period must be a multiple of tick_step: a forecast is "
                             "issued at the tick that starts its cutoff bucket")
        return self

    @model_validator(mode="after")
    def _intake_works_no_configured_case(self) -> SalesPipelineConfig:
        if self.marketing_intake is not None:
            for name in ("forecast", "subscriptions"):
                if getattr(self, name) is not None:
                    raise ValueError(f"{name} reads the configured cases, which marketing_intake replaces: "
                                     f"unset {name} or marketing_intake")
        return self

    @model_validator(mode="after")
    def _references_are_known(self) -> SalesPipelineConfig:
        if len(set(self.reps)) != len(self.reps) or not self.reps:
            raise ValueError("reps are unique and non-empty")
        unknown = sorted({item.rep for item in (*self.cases, *self.quotas)} - set(self.reps))
        if unknown:
            raise ValueError(f"unknown reps: {unknown}")
        for index, case in enumerate(self.cases):
            if case.kind == v.EXPANSION and not _wins_before(self.cases[:index], case.account):
                raise ValueError(f"expansion case {index} needs an earlier won case of its account")
        return self


def _wins_before(cases: tuple[SalesCase, ...], account: str) -> bool:
    return any(case.account == account and case.outcome == "won"
               and case.kind == v.NEW_BUSINESS for case in cases)
