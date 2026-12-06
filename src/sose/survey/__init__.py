"""Behavioral survey response contract v1 (ADR-0014).

Versioned, explicitly ASSUMED models of how simulated operational experience
drives survey responses and non-response. Synthetic scores are labeled as such and
are never empirical sentiment. Pure: nothing here reads persistence or writes files.
Domain adapters (#746-#748) build on these models.

Provisional public API under ADR-0011 until it is re-exported by ``sose.api``.
"""

from sose.survey.instruments import (
    CANONICAL_SCALES,
    RESPONDENT_ROLES,
    Instrument,
    InstrumentKind,
    Population,
    RespondentRole,
    Scale,
    SurveyContractError,
    metric_value,
)
from sose.survey.model import (
    CONTRACT,
    CONTRACT_VERSION,
    BehavioralResponseModel,
    Effect,
    NonResponseMechanism,
    ResponseModel,
    ScoreModel,
    ScoreTerm,
    Signal,
    SignalKind,
    parse_model,
)
from sose.survey.response import (
    ALLOWED_CLAIM_KINDS,
    Provenance,
    ResponseStatus,
    Subject,
    SurveyResponse,
    SurveySummary,
    check_claim_kind,
    draw_key,
    respond,
    response_id,
    summarize,
)

__all__ = [
    "ALLOWED_CLAIM_KINDS",
    "CANONICAL_SCALES",
    "CONTRACT",
    "CONTRACT_VERSION",
    "RESPONDENT_ROLES",
    "BehavioralResponseModel",
    "Effect",
    "Instrument",
    "InstrumentKind",
    "NonResponseMechanism",
    "Population",
    "Provenance",
    "RespondentRole",
    "ResponseModel",
    "ResponseStatus",
    "Scale",
    "ScoreModel",
    "ScoreTerm",
    "Signal",
    "SignalKind",
    "Subject",
    "SurveyContractError",
    "SurveyResponse",
    "SurveySummary",
    "check_claim_kind",
    "draw_key",
    "metric_value",
    "parse_model",
    "respond",
    "response_id",
    "summarize",
]
