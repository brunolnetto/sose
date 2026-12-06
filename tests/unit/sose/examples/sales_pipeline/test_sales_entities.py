"""Sales Pipeline entities, identities, configuration and registration (#732)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.domain.entity import Entity
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import (
    DEFAULT_CASES,
    QuotaInput,
    SalesCase,
    SalesPipelineConfig,
)
from sose.examples.sales_pipeline.definition import definition
from sose.examples.sales_pipeline.entities import (
    ENTITY_CLASSES,
    SalesEntityError,
    build_registry,
    new_entity,
    validate_entity,
)

AT = datetime(2026, 1, 5, 9, tzinfo=UTC)
CLOSE = "2026-02-05T09:00:00+00:00"


def _opportunity(**changes) -> dict[str, object]:
    attributes: dict[str, object] = {
        "pipeline_id": "p", "ordinal": 0, "kind": v.NEW_BUSINESS, "account_id": "a",
        "rep_id": "r", "lead_id": "l", "currency": "USD", "amount_minor": 10,
        "expected_close_at": CLOSE, "revisions": [[AT.isoformat(), 10, CLOSE]],
    }
    attributes.update(changes)
    return attributes


def test_new_entities_are_typed_and_in_their_initial_state() -> None:
    lead = new_entity(v.LEAD, "l", {"pipeline_id": "p", "ordinal": 0, "account_id": "a",
                                    "rep_id": "r"}, AT)
    assert (type(lead), lead.state, lead.created_at) == (ENTITY_CLASSES[v.LEAD], "new", AT)
    opportunity = new_entity(v.OPPORTUNITY, "o", _opportunity(), AT)
    assert opportunity.state == "qualification"
    assert validate_entity(opportunity) is opportunity


@pytest.mark.parametrize("changes", [
    {"kind": "renewal"}, {"amount_minor": 0}, {"amount_minor": 1.0}, {"lead_id": ""},
    {"expected_close_at": "2026-02-05T09:00:00"}, {"expected_close_at": "soon"},
    {"expected_close_at": 3}, {"revisions": []}, {"revisions": [[AT.isoformat(), 10]]},
    {"ordinal": -1}, {"pipeline_id": None},
])
def test_bad_attributes_are_refused(changes) -> None:
    with pytest.raises(SalesEntityError, match="bad attributes"):
        new_entity(v.OPPORTUNITY, "o", _opportunity(**changes), AT)


def test_recorded_attributes_belong_to_their_state() -> None:
    opportunity = Entity(id="o", entity_type=v.OPPORTUNITY, state=v.WON,
                         attributes=_opportunity())
    with pytest.raises(SalesEntityError, match="records contract_id wrongly"):
        validate_entity(opportunity)
    opportunity.attributes["contract_id"] = "c"
    assert validate_entity(opportunity) is opportunity
    opportunity.state = "proposal"
    with pytest.raises(SalesEntityError, match="records contract_id wrongly"):
        validate_entity(opportunity)
    lost = Entity(id="o", entity_type=v.OPPORTUNITY, state=v.LOST,
                  attributes=_opportunity(loss_reason="weather"))
    with pytest.raises(SalesEntityError, match="records loss_reason wrongly"):
        validate_entity(lost)


def test_unknown_types_and_states_are_refused() -> None:
    with pytest.raises(SalesEntityError, match="not a Sales Pipeline entity type"):
        validate_entity(Entity(id="x", entity_type="fleet_vehicle"))
    with pytest.raises(SalesEntityError, match="has state"):
        validate_entity(Entity(id="x", entity_type=v.CONTRACT, state="pending"))


def test_identities_are_deterministic_and_scoped() -> None:
    assert identity.lead_id("p", 0) == identity.lead_id("p", 0) != identity.lead_id("q", 0)
    assert identity.opportunity_id("p", 0) != identity.lead_id("p", 0)
    assert identity.contract_id("o") != identity.contract_id("o2")
    assert identity.quota_id("p", "rep-1", AT) != identity.quota_id("p", "rep-1",
                                                                     AT + timedelta(days=1))
    assert identity.rep_request_id("rep-1", "o") == "sales-rep:rep-1:o"
    assert v.rep_resource("rep-1") == "sales_rep:rep-1"
    for bad in (-1, True, 1.0):
        with pytest.raises(ValueError, match="ordinal"):
            identity.lead_id("p", bad)


def test_the_configuration_refuses_inconsistent_cases() -> None:
    assert SalesPipelineConfig().cases == DEFAULT_CASES
    with pytest.raises(ValidationError, match="unknown reps"):
        SalesPipelineConfig(reps=("rep-1",))
    with pytest.raises(ValidationError, match="unique and non-empty"):
        SalesPipelineConfig(reps=("rep-1", "rep-1"))
    with pytest.raises(ValidationError, match="unique and non-empty"):
        SalesPipelineConfig(reps=(), cases=(), quotas=())
    with pytest.raises(ValidationError, match="earlier won case"):
        SalesPipelineConfig(cases=(SalesCase(account="x", rep="rep-1", kind="expansion",
                                             amount_minor=1),))
    with pytest.raises(ValidationError, match="no lead to disqualify"):
        SalesCase(account="x", rep="rep-1", kind="expansion", amount_minor=1,
                  outcome="disqualified")
    with pytest.raises(ValidationError, match="ends after it starts"):
        QuotaInput(rep="rep-1", period_start=AT, period_end=AT, amount_minor=1)
    with pytest.raises(ValidationError, match="timezone-aware"):
        QuotaInput(rep="rep-1", period_start=datetime(2026, 1, 1),
                   period_end=datetime(2026, 2, 1), amount_minor=1)


def test_the_domain_is_admitted_by_the_metric_domain_catalog_only() -> None:
    assert metric_domain_catalog().names() == (v.DOMAIN_NAME,)
    assert metric_domain_catalog().get(v.DOMAIN_NAME) is definition
    assert v.DOMAIN_NAME not in builtin_catalog().names()
    assert set(metric_domain_catalog().names()).isdisjoint(builtin_catalog().names())
    assert [item.name for item in definition.registered_entity_types] == list(v.LIFECYCLE_TYPES)
    registry = build_registry()
    assert [registry.get(name).name for name in v.LIFECYCLE_TYPES] == list(v.LIFECYCLE_TYPES)
    described = definition.describe_config()
    assert described["name"] == v.DOMAIN_NAME
    assert described["workload"]["case_entity_type"] == "sales_workload_deal"
    assert definition.parse_config({"rep_capacity": 3}).rep_capacity == 3
