"""Configuration of the canonical workforce and recruiting run (#734).

Every duration is an assumed, synthetic parameter, never an empirical value.
Reconciler actions happen at tick boundaries, so each duration is observed
rounded up to the next tick (``tick_step``); the offer expiry is the only
durable scheduled command and fires at its exact time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.domain.config import DomainConfig

from .foundation import ORIGIN

CandidatePath = Literal[
    "reject_at_screening",
    "withdraw",
    "no_show",
    "decline_offer",
    "let_offer_expire",
    "accept_offer",
]
AbsenceKind = Literal["sickness", "vacation"]
SeparationKind = Literal["none", "resignation", "dismissal"]

_POSITIVE = {"gt": timedelta(0)}
_ASSUMED_TERMS = "assumed synthetic contract terms of the workforce_recruiting configuration"


class ContractTerms(BaseModel):
    """Contracted weekly hours of the hire, recorded on the employee (#960).

    Opt-in: without it the run records no hours, so canonical records are
    unchanged. ``owner`` answers for the terms (for example the HR system of
    record); ``provenance`` says where the hours come from. The FTE of a term is
    ``weekly_hours / standard_weekly_hours``. ``weekly_hours_after_role_change``
    starts a second term, effective at the role change.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    weekly_hours: Decimal = Field(gt=0)
    standard_weekly_hours: Decimal = Field(default=Decimal(40), gt=0)
    owner: str = Field(min_length=1)
    provenance: str = Field(default=_ASSUMED_TERMS, min_length=1)
    weekly_hours_after_role_change: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _within_standard(self) -> ContractTerms:
        hours = (self.weekly_hours, self.weekly_hours_after_role_change)
        if any(item is not None and item > self.standard_weekly_hours for item in hours):
            raise ValueError("contracted weekly hours exceed standard_weekly_hours (FTE > 1)")
        return self


class WorkforceRecruitingConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = timedelta(days=1)
    random_seed: int = 734

    role: str = Field(default="analyst", min_length=1)
    department: str = Field(default="operations", min_length=1)
    # One path per candidate, in arrival order. The path is configuration only;
    # it is never stored on an entity, so no persisted attribute encodes an outcome.
    candidate_paths: tuple[CandidatePath, ...] = Field(
        default=("decline_offer", "accept_offer", "reject_at_screening"),
        min_length=1, max_length=20,
    )
    application_interval: timedelta = Field(default=timedelta(days=1), ge=timedelta(0))
    recruiter_capacity: int = Field(default=1, ge=1, le=20)
    interviewer_capacity: int = Field(default=1, ge=1, le=20)
    screening_duration: timedelta = Field(default=timedelta(days=1), **_POSITIVE)
    interview_lead: timedelta = Field(default=timedelta(days=2), ge=timedelta(0))
    interview_duration: timedelta = Field(default=timedelta(days=1), **_POSITIVE)
    offer_response_after: timedelta = Field(default=timedelta(days=2), **_POSITIVE)
    offer_validity: timedelta = Field(default=timedelta(days=5), **_POSITIVE)
    cancel_when_exhausted: bool = True

    onboarding_duration: timedelta = Field(default=timedelta(days=5), **_POSITIVE)
    absence_kind: AbsenceKind | None = "sickness"
    absence_after: timedelta = Field(default=timedelta(days=3), ge=timedelta(0))
    absence_duration: timedelta = Field(default=timedelta(days=2), **_POSITIVE)
    new_role: str | None = "senior_analyst"
    role_change_after: timedelta = Field(default=timedelta(days=10), ge=timedelta(0))
    separation: SeparationKind = "resignation"
    separation_after: timedelta = Field(default=timedelta(days=20), ge=timedelta(0))
    notice_period: timedelta = Field(default=timedelta(days=7), ge=timedelta(0))
    contract_terms: ContractTerms | None = None

    auto_progress: bool = True

    @model_validator(mode="after")
    def _offer_response_precedes_expiry(self) -> WorkforceRecruitingConfig:
        if self.offer_response_after >= self.offer_validity:
            raise ValueError("offer_response_after must be shorter than offer_validity")
        return self
