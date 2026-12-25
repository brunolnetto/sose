"""Configuration of the opt-in campaign contacts of the Storefront workload (#1024).

Every number here is an assumed model parameter (EvidenceClass ``assumed``).
The campaign identity (``key``, ``channel``) is the one ``marketing_funnel``
exports for its ``marketing_campaign``; the storefront only names it.
"""

from __future__ import annotations

from datetime import timedelta
from math import isfinite
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

KEY = r"^[a-z][a-z0-9_]*$"
MAX_CONTACTS = 10


class ContactCampaign(BaseModel):
    """One campaign a visit can be contacted by (#1024), with the identity ``marketing_funnel`` exports.

    ``key`` and ``channel`` are the ``campaign_key`` and ``channel`` of a
    ``marketing_campaign``; ``weight`` is its assumed share of the contacts
    (EvidenceClass ``assumed``). :meth:`of` copies a campaign specification of
    any domain that has a ``key`` and a ``channel``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=KEY, max_length=64)
    channel: str = Field(pattern=KEY, max_length=64)
    weight: float = Field(default=1.0, ge=0, allow_inf_nan=False)

    @classmethod
    def of(cls, spec: Any, weight: float = 1.0) -> ContactCampaign:
        return cls(key=spec.key, channel=spec.channel, weight=weight)


# The campaigns of marketing_funnel's default configuration (#733), so default runs of
# both domains export the same campaign identities.
DEFAULT_CONTACT_CAMPAIGNS = (
    ContactCampaign(key="paid_search_spring", channel="paid_search", weight=3.0),
    ContactCampaign(key="lifecycle_nurture", channel="email", weight=1.0),
)


class CampaignContacts(BaseModel):
    """Opt-in campaign contacts of workload mode (#1024).

    When its session starts, a visit draws how many campaign contacts led to it:
    ``count_weights[n]`` is the assumed weight of ``n`` contacts (0 keeps the
    visit unattributed). Each contact's campaign is drawn from ``campaigns``. The
    last contact brought the visit, at its session start; the earlier ones fall
    within ``prior_window`` before it. An order is linked to the contacts that
    precede it: its account's, or its visit's for a guest. No attribution weight
    is computed (ADR-0023): the consumer derives it from the exported contacts.
    Assumed model parameters (EvidenceClass ``assumed``).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    campaigns: tuple[ContactCampaign, ...] = DEFAULT_CONTACT_CAMPAIGNS
    count_weights: tuple[float, ...] = (0.4, 0.35, 0.25)
    prior_window: timedelta = Field(default=timedelta(days=7), gt=timedelta(0), le=timedelta(days=366))

    @model_validator(mode="after")
    def _consistent(self) -> CampaignContacts:
        _check_campaigns(self.campaigns)
        _check_count_weights(self.count_weights)
        return self


def _check_campaigns(campaigns: tuple[ContactCampaign, ...]) -> None:
    keys = [campaign.key for campaign in campaigns]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("campaign_contacts.campaigns must be a non-empty set of unique keys")
    if not any(campaign.weight > 0 for campaign in campaigns):
        raise ValueError("campaign_contacts.campaigns needs a campaign with a positive weight")


def _check_count_weights(weights: tuple[float, ...]) -> None:
    finite = all(isfinite(weight) and weight >= 0 for weight in weights)
    if not 1 <= len(weights) <= MAX_CONTACTS + 1 or not finite or not sum(weights) > 0:
        raise ValueError(f"campaign_contacts.count_weights needs 1 to {MAX_CONTACTS + 1} finite, "
                         "non-negative weights with a positive total")
