"""Survey instruments, their fixed v1 scales and populations (ADR-0014 section 2)."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

STRICT = ConfigDict(extra="forbid", frozen=True)
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]*$", max_length=64)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SurveyContractError(ValueError):
    """A model, response or claim breaks the behavioral response contract."""


class InstrumentKind(StrEnum):
    """Survey instruments. They are not interchangeable and share no common scale."""

    CSAT = "csat"
    NPS = "nps"
    CES = "ces"
    ENGAGEMENT = "engagement"


class RespondentRole(StrEnum):
    CUSTOMER = "customer"
    EMPLOYEE = "employee"


class Scale(BaseModel):
    """An integer response scale ``low..high``; higher is always the favourable end."""

    model_config = STRICT
    low: int
    high: int

    @model_validator(mode="after")
    def _ordered(self) -> Scale:
        if not self.low < self.high:
            raise ValueError("scale requires low < high")
        return self

    @property
    def points(self) -> int:
        return self.high - self.low + 1

    def contains(self, score: int) -> bool:
        return self.low <= score <= self.high


CANONICAL_SCALES: dict[InstrumentKind, Scale] = {
    InstrumentKind.CSAT: Scale(low=1, high=5),
    InstrumentKind.NPS: Scale(low=0, high=10),
    InstrumentKind.CES: Scale(low=1, high=7),
    InstrumentKind.ENGAGEMENT: Scale(low=1, high=5),
}
"""v1 fixes one scale per instrument; another scale is another instrument version."""

RESPONDENT_ROLES: dict[InstrumentKind, RespondentRole] = {
    InstrumentKind.CSAT: RespondentRole.CUSTOMER,
    InstrumentKind.NPS: RespondentRole.CUSTOMER,
    InstrumentKind.CES: RespondentRole.CUSTOMER,
    InstrumentKind.ENGAGEMENT: RespondentRole.EMPLOYEE,
}


class Population(BaseModel):
    """Who is eligible: one entity type of one domain, after one trigger.

    ``trigger`` names the persisted state or event that makes a case eligible
    (``incident.closed``, for example). Eligibility is decided from persisted
    experience, never from a drawn response.
    """

    model_config = STRICT
    domain: Slug
    entity_type: Slug
    trigger: Slug
    description: Text


class Instrument(BaseModel):
    model_config = STRICT
    instrument_id: Slug
    question_id: Slug
    kind: InstrumentKind
    wording: Text
    scale: Scale
    respondent_role: RespondentRole
    population: Population

    @model_validator(mode="after")
    def _canonical(self) -> Instrument:
        if self.scale != CANONICAL_SCALES[self.kind]:
            expected = CANONICAL_SCALES[self.kind]
            raise ValueError(f"{self.kind} uses the {expected.low}..{expected.high} scale in v1")
        if self.respondent_role is not RESPONDENT_ROLES[self.kind]:
            raise ValueError(f"{self.kind} respondents are {RESPONDENT_ROLES[self.kind]}")
        return self


def metric_value(kind: InstrumentKind, scores: Sequence[int]) -> float | None:
    """The v1 headline metric of one instrument over respondents' scores.

    - CSAT: share of 4 and 5 (top-two-box), 0..1;
    - NPS: percent of 9-10 minus percent of 0-6, -100..100;
    - CES and engagement: mean score on their own scale.

    Returns ``None`` without respondents. Non-response is never imputed.
    """
    scale = CANONICAL_SCALES[kind]
    if any(not scale.contains(score) for score in scores):
        raise SurveyContractError(f"{kind} score outside {scale.low}..{scale.high}")
    if not scores:
        return None
    count = len(scores)
    if kind is InstrumentKind.CSAT:
        return sum(score >= 4 for score in scores) / count
    if kind is InstrumentKind.NPS:
        promoters = sum(score >= 9 for score in scores)
        detractors = sum(score <= 6 for score in scores)
        return 100.0 * (promoters - detractors) / count
    return sum(scores) / count


__all__ = [
    "CANONICAL_SCALES",
    "RESPONDENT_ROLES",
    "STRICT",
    "Instrument",
    "InstrumentKind",
    "Population",
    "RespondentRole",
    "Scale",
    "Slug",
    "SurveyContractError",
    "Text",
    "metric_value",
]
