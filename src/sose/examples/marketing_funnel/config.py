"""Configuration of the Marketing funnel domain (#733).

Every behavioural number here is an assumed model parameter (EvidenceClass
``assumed``), not an empirical fact; the specification lists them. Day-based
windows count whole days from ``start_at``, so the day grid must line up with
the tick grid: ``tick_step`` must divide one day.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.domain.config import DomainConfig

from .foundation import DAY, DIRECT, ORIGIN

Channel = Literal["paid_search", "paid_social", "display", "email", "organic_social"]
EmailResponse = Literal["ignore", "open", "click", "unsubscribe", "bounce"]
ConversionKind = Literal["lead", "signup"]
PAID_CHANNELS = frozenset({"paid_search", "paid_social", "display"})


class CampaignSpec(BaseModel):
    """One campaign: its channel, its daily budget and the days it is live."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    channel: Channel
    daily_budget_minor: int = Field(ge=0)
    launch_day: int = Field(default=0, ge=0)
    end_day: int | None = None

    @model_validator(mode="after")
    def _window(self) -> CampaignSpec:
        if self.key == DIRECT:
            raise ValueError(f"{DIRECT!r} is reserved for unattributed traffic")
        if self.end_day is not None and self.end_day <= self.launch_day:
            raise ValueError("a campaign must end after it launches")
        return self


DEFAULT_CAMPAIGNS = (
    CampaignSpec(key="paid_search_spring", channel="paid_search", daily_budget_minor=40_000),
    CampaignSpec(key="lifecycle_nurture", channel="email", daily_budget_minor=1_500),
)


class MarketingFunnelConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(hours=1)
    random_seed: int = 7331

    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    campaigns: tuple[CampaignSpec, ...] = DEFAULT_CAMPAIGNS
    nurture_campaign: str = "lifecycle_nurture"
    session_minutes: float = Field(default=6.0, gt=0, lt=24 * 60, allow_inf_nan=False)

    # Lead scoring and nurture (a configured definition of an MQL).
    form_score: int = Field(default=10, ge=0)
    open_score: int = Field(default=5, ge=0)
    click_score: int = Field(default=15, ge=0)
    mql_threshold: int = Field(default=30, ge=1)
    nurture_days: int = Field(default=14, ge=1, le=366)
    nurture_email_days: tuple[int, ...] = (1, 3, 5, 8)
    email_send_offset: timedelta = Field(default=timedelta(hours=1), ge=timedelta(0))
    email_open_after: timedelta = Field(default=timedelta(hours=2), gt=timedelta(0))
    email_click_after: timedelta = Field(default=timedelta(hours=3), gt=timedelta(0))
    sales_review_days: int = Field(default=1, ge=0, le=366)

    # Canonical journey of the one configured visitor (workload mode samples instead).
    visitor_key: str = "visitor-1"
    visit_days: tuple[int, ...] = (0, 2)
    visit_sources: tuple[str, ...] = ("paid_search_spring", DIRECT)
    session_start_offset: timedelta = Field(default=timedelta(hours=1), ge=timedelta(0))
    conversion_day: int | None = 2
    conversion_kind: ConversionKind = "lead"
    email_responses: tuple[EmailResponse, ...] = ("click", "open", "ignore", "ignore")
    sales_decision: Literal["accept", "reject"] = "accept"
    auto_progress: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> MarketingFunnelConfig:
        if self.tick_step > DAY or DAY % self.tick_step:
            raise ValueError("tick_step must divide one day so day boundaries are tick boundaries")
        _check_campaigns(self)
        _check_nurture(self)
        _check_journey(self)
        return self

    @property
    def session_duration(self) -> timedelta:
        return timedelta(minutes=self.session_minutes)

    def campaign(self, key: str) -> CampaignSpec:
        return next(campaign for campaign in self.campaigns if campaign.key == key)

    def campaign_keys(self) -> frozenset[str]:
        return frozenset(campaign.key for campaign in self.campaigns)


def _check_campaigns(config: MarketingFunnelConfig) -> None:
    keys = [campaign.key for campaign in config.campaigns]
    if len(set(keys)) != len(keys):
        raise ValueError("campaign keys must be unique")
    if config.nurture_campaign not in keys or config.campaign(config.nurture_campaign).channel != "email":
        raise ValueError("nurture_campaign must name a configured email campaign")


def _check_nurture(config: MarketingFunnelConfig) -> None:
    days = config.nurture_email_days
    if any(day < 1 for day in days) or list(days) != sorted(set(days)):
        raise ValueError("nurture_email_days must be strictly increasing days >= 1")
    if days and days[-1] >= config.nurture_days:
        raise ValueError("every nurture email must be sent before the nurture window ends")
    if config.email_open_after >= config.email_click_after:
        raise ValueError("an email is opened before it is clicked")
    if config.email_send_offset + config.email_click_after >= DAY:
        raise ValueError("an email's responses must fall within its send day")


def _check_journey(config: MarketingFunnelConfig) -> None:
    days = config.visit_days
    if not days or days[0] != 0 or list(days) != sorted(set(days)):
        raise ValueError("visit_days must be strictly increasing and start with day 0")
    if len(config.visit_sources) != len(days):
        raise ValueError("visit_sources needs one source per visit day")
    unknown = sorted(set(config.visit_sources) - config.campaign_keys() - {DIRECT})
    if unknown:
        raise ValueError(f"visit_sources names unknown campaigns: {unknown}")
    if config.conversion_day is not None and config.conversion_day != days[-1]:
        raise ValueError("conversion_day must be the last visit day: a converted visitor stops visiting")
    if len(config.email_responses) != len(config.nurture_email_days):
        raise ValueError("email_responses needs one response per nurture email")
    if config.session_start_offset + config.session_duration > DAY:
        raise ValueError("a canonical session must end within its day")
