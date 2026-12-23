"""A sales lead stores its marketing lead id only when the case names one (#962)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import (
    DEFAULT_CASES,
    MarketingLeadLink,
    SalesCase,
    SalesPipelineConfig,
)
from sose.examples.sales_pipeline.entities import SalesEntityError, new_entity
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

AT = datetime(2026, 1, 5, 9, tzinfo=UTC)
LINK = MarketingLeadLink(marketing_lead_id="m-1", owner="mkt", provenance="SQL handoff")
JOB = "sales-bridge"


def _lead(**changes) -> dict[str, object]:
    return {"pipeline_id": "p", "ordinal": 0, "account_id": "a", "rep_id": "r", **changes}


def test_an_unset_link_is_omitted_from_the_serialized_configuration() -> None:
    dumped = SalesPipelineConfig().model_dump(mode="json")
    assert all("marketing_lead" not in case for case in dumped["cases"])
    linked = SalesCase(account="x", rep="rep-1", amount_minor=1, marketing_lead=LINK)
    assert linked.model_dump(mode="json")["marketing_lead"] == {
        "marketing_lead_id": "m-1", "owner": "mkt", "provenance": "SQL handoff"}
    assert SalesCase.model_validate(linked.model_dump(mode="json")) == linked


def test_the_link_is_validated() -> None:
    with pytest.raises(ValidationError, match="no lead to bridge"):
        SalesCase(account="x", rep="rep-1", kind="expansion", amount_minor=1, marketing_lead=LINK)
    with pytest.raises(ValidationError):
        MarketingLeadLink(marketing_lead_id="m-1", owner="", provenance="p")


@pytest.mark.parametrize("bad", [
    {"lead_id": "m-1", "owner": "mkt"},
    {"lead_id": "m-1", "owner": "mkt", "provenance": ""},
    "m-1",
])
def test_a_lead_refuses_a_malformed_marketing_lead(bad) -> None:
    assert new_entity(v.LEAD, "l", _lead(), AT).attributes.get("marketing_lead") is None
    with pytest.raises(SalesEntityError, match="marketing_lead"):
        new_entity(v.LEAD, "l", _lead(marketing_lead=bad), AT)


def _run(config: dict) -> MemoryPersistence:
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config)
    for index in range(3):
        job.run_tick(trigger_id=f"sales-{index}")
    return store


def test_only_the_linked_case_records_a_marketing_lead() -> None:
    cases = [case.model_dump(mode="json") for case in DEFAULT_CASES]
    cases[0]["marketing_lead"] = LINK.model_dump(mode="json")
    leads = sorted((entity for entity in _run({"cases": cases}).entities()
                    if entity.entity_type == v.LEAD), key=lambda entity: entity.attributes["ordinal"])
    assert leads[0].attributes["marketing_lead"] == {
        "lead_id": "m-1", "owner": "mkt", "provenance": "SQL handoff"}
    assert all("marketing_lead" not in lead.attributes for lead in leads[1:])
