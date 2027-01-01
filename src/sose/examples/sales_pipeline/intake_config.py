"""Opt-in marketing lead intake of the Sales Pipeline (#1079).

Every number here is an assumed model parameter (EvidenceClass ``assumed``):

- ``win_probability`` is the chance that the opportunity opened for an accepted
  lead is won, drawn per lead; otherwise it is lost, with a loss reason drawn
  with equal weights;
- the opportunity closes (won or lost) a delay drawn per lead in
  ``[decision_delay_min, decision_delay_max]`` after it is opened;
- its amount, in minor units of the pipeline's ``currency``, is drawn per lead
  in ``[amount_min_minor, amount_max_minor]``; a won opportunity's contract runs
  ``term_months``.
"""

from __future__ import annotations

from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator

DAY = timedelta(days=1)


class MarketingIntake(BaseModel):
    """Work the leads the Marketing funnel accepts, instead of configured cases."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The job whose messages this intake consumes (#1079): consumption is scoped to
    # one producer, so another organization's job on the same store is never read.
    source_job_id: str = Field(min_length=1, max_length=128)
    win_probability: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    decision_delay_min: timedelta = Field(default=3 * DAY, gt=timedelta(0))
    decision_delay_max: timedelta = Field(default=10 * DAY, gt=timedelta(0))
    amount_min_minor: int = Field(default=1_200_000, gt=0)
    amount_max_minor: int = Field(default=6_000_000, gt=0)
    term_months: int = Field(default=12, gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> MarketingIntake:
        if self.decision_delay_min > self.decision_delay_max:
            raise ValueError("decision_delay_min must not exceed decision_delay_max")
        if self.amount_min_minor > self.amount_max_minor:
            raise ValueError("amount_min_minor must not exceed amount_max_minor")
        return self
