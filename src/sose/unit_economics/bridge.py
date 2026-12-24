"""The marketing-to-sales lead bridge and its adapters (#962).

A ``sales_pipeline`` lead created from a ``marketing_funnel`` lead stores that
lead's id, with who owns the marketing lead and how the link was made
(``SalesCase.marketing_lead``, attribute ``marketing_lead`` of the sales lead). The
link is opt-in: a lead without it carries no such attribute, and it is never
inferred from an account, a time or a campaign.

- ``lead_bridge``: per contract of one pipeline, the sales lead it came from (an
  expansion has none), and every recorded bridge with its owner and provenance.
- ``marketing_leads``: the first-touch and converting campaign of every
  ``marketing_funnel`` lead of one run.

Nothing here writes, and nothing reads wall-clock time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from sose.organizational.model_spec import EvidenceClass

from .facts import SourceRef
from .sources import observed_until, stored_entities

Touch = Literal["converting", "first_touch"]
# Entity types of the source domains, read from stored records only: this module adds
# no import of ``sose.examples`` (ADR-0021 baseline). A test pins them to the domains'
# own vocabulary.
SALES_LEAD, SALES_OPPORTUNITY, SALES_CONTRACT = "sales_lead", "sales_opportunity", "sales_contract"
MARKETING_LEAD = "marketing_lead"


@dataclass(frozen=True, slots=True)
class LeadBridge:
    """One sales lead and the marketing lead it came from, with owner and provenance."""

    sales_lead_id: str
    marketing_lead_id: str
    owner: str
    provenance: str


@dataclass(frozen=True, slots=True)
class BridgeFacts:
    """The bridges of one sales pipeline, and the sales lead behind each contract.

    ``contract_leads`` maps a contract id to the lead of its opportunity, ``None``
    for an expansion (which has no lead).
    """

    source: SourceRef
    contract_leads: Mapping[str, str | None]
    bridges: tuple[LeadBridge, ...] = ()


@dataclass(frozen=True, slots=True)
class MarketingLead:
    """A marketing lead and its campaigns; ``None`` where the funnel recorded none."""

    lead_id: str
    first_touch_campaign_id: str | None
    converting_campaign_id: str | None

    def campaign(self, touch: Touch) -> str | None:
        return self.converting_campaign_id if touch == "converting" else self.first_touch_campaign_id


@dataclass(frozen=True, slots=True)
class MarketingLeads:
    """The leads of one ``marketing_funnel`` run; ``source.source_id`` is the run's owner."""

    source: SourceRef
    leads: tuple[MarketingLead, ...]


LINK = "marketing lead id, owner and provenance recorded on the sales lead at its creation"


def _pipeline(persistence: Any, pipeline_id: str, entity_type: str) -> dict[str, Any]:
    return {entity.id: entity.attributes for entity in stored_entities(persistence)
            if entity.entity_type == entity_type
            and entity.attributes.get("pipeline_id") == pipeline_id}


def lead_bridge(persistence: Any, pipeline_id: str) -> BridgeFacts:
    leads = _pipeline(persistence, pipeline_id, SALES_LEAD)
    opportunities = _pipeline(persistence, pipeline_id, SALES_OPPORTUNITY)
    contracts = _pipeline(persistence, pipeline_id, SALES_CONTRACT)
    bridges = tuple(LeadBridge(lead_id, link["lead_id"], link["owner"], link["provenance"])
                    for lead_id, attributes in sorted(leads.items())
                    if (link := attributes.get("marketing_lead")) is not None)
    contract_leads = {contract_id: opportunities[attributes["opportunity_id"]]["lead_id"]
                      for contract_id, attributes in sorted(contracts.items())}
    ref = SourceRef("sales_pipeline", pipeline_id, EvidenceClass.OBSERVED,
                    observed_until(persistence, pipeline_id), LINK)
    return BridgeFacts(ref, contract_leads, bridges)


def marketing_leads(persistence: Any, job_id: str) -> MarketingLeads:
    leads = tuple(MarketingLead(entity.id, entity.attributes["first_touch_campaign_id"],
                                entity.attributes["converting_campaign_id"])
                  for entity in sorted(stored_entities(persistence), key=lambda item: item.id)
                  if entity.entity_type == MARKETING_LEAD)
    ref = SourceRef("marketing_funnel", job_id, EvidenceClass.OBSERVED,
                    observed_until(persistence, job_id),
                    "first-touch and converting campaign recorded on each marketing lead")
    return MarketingLeads(ref, leads)
