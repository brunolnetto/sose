"""Check the hard invariants of a recorded Sales Pipeline (#732, specification section 7).

``check_invariants`` reads one pipeline back from the store and returns every
violation it finds, as ``"<invariant id>: <detail>"``; an empty tuple means the
pipeline satisfies them. It is meant to run after a completed job tick: a step
interrupted between its two transactions (section 6) is reported until the next
tick completes it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sose.core.entity_reads import entity_reads_of

from . import vocabulary as v
from .entities import SalesEntityError, validate_entity
from .history import PipelineFacts, open_pipeline, read_facts


def _records(persistence: Any, pipeline: str) -> dict[str, Any]:
    persistence = entity_reads_of(persistence)
    return {entity.id: entity for entity in persistence.entities()
            if entity.entity_type in v.ENTITY_TYPES
            and entity.attributes.get("pipeline_id") == pipeline}


def _types(records: dict[str, Any], entity_type: str) -> list[Any]:
    return [entity for entity in records.values() if entity.entity_type == entity_type]


def _schema(records: dict[str, Any]) -> Iterator[str]:
    for entity in records.values():
        try:
            validate_entity(entity)
        except SalesEntityError as exc:
            yield f"SALES-S1: {exc}"


_REFERENCES = {
    v.LEAD: {"account_id": v.ACCOUNT, "rep_id": v.REP},
    v.OPPORTUNITY: {"account_id": v.ACCOUNT, "rep_id": v.REP, "lead_id": v.LEAD},
    v.CONTRACT: {"opportunity_id": v.OPPORTUNITY, "account_id": v.ACCOUNT},
    v.QUOTA: {"rep_id": v.REP},
    v.SUBSCRIPTION_EVENT: {"account_id": v.ACCOUNT},
}


def _references(records: dict[str, Any]) -> Iterator[str]:
    for entity in records.values():
        for name, target in _REFERENCES.get(entity.entity_type, {}).items():
            value = entity.attributes.get(name)
            if value is None and name == "lead_id":
                continue
            if value not in records or records[value].entity_type != target:
                yield f"SALES-R1: {entity.entity_type} {entity.id} {name} is not of the pipeline"


def _origins(records: dict[str, Any], facts: PipelineFacts) -> Iterator[str]:
    for opportunity in _types(records, v.OPPORTUNITY):
        attributes = opportunity.attributes
        lead = records.get(attributes["lead_id"])
        if attributes["kind"] == v.NEW_BUSINESS:
            if lead is None or lead.attributes.get("opportunity_id") != opportunity.id or (
                    lead.attributes["account_id"], lead.attributes["rep_id"]) != (
                    attributes["account_id"], attributes["rep_id"]):
                yield f"SALES-R2: opportunity {opportunity.id} is not its converted lead's"
            elif lead.created_at > opportunity.created_at:
                yield f"SALES-T1: opportunity {opportunity.id} precedes its lead"
        elif lead is not None or not _customer_before(facts, records, opportunity):
            yield f"SALES-R3: expansion {opportunity.id} has a lead or no earlier customer"


def _customer_before(facts: PipelineFacts, records: dict[str, Any], opportunity: Any) -> bool:
    account = opportunity.attributes["account_id"]
    return any(contract.signed_at is not None and contract.signed_at <= opportunity.created_at
               and records[contract.opportunity_id].attributes["account_id"] == account
               for contract in facts.contracts)


def _outcomes(records: dict[str, Any], facts: PipelineFacts) -> Iterator[str]:
    contracts = {contract.opportunity_id: contract for contract in facts.contracts}
    for opportunity in facts.opportunities:
        yield from _outcome(records, opportunity, contracts.get(opportunity.id))
    for contract in facts.contracts:
        if contract.contract_amount_minor > contract.list_amount_minor:
            yield f"SALES-C1: contract {contract.id} exceeds its list amount"


def _outcome(records: dict[str, Any], opportunity: Any, contract: Any) -> Iterator[str]:
    signed = contract is not None and contract.signed_at is not None
    close = opportunity.close
    won = close is not None and close.to_state == v.WON
    if won != signed:
        yield f"SALES-X1: opportunity {opportunity.id} won={won} but contract signed={signed}"
    elif won and (contract.signed_at > close.at
                  or records[opportunity.id].attributes["contract_id"] != contract.id):
        yield f"SALES-T2: opportunity {opportunity.id} won before or without its contract"
    if close is not None and close is not opportunity.transitions[-1]:
        yield f"SALES-T3: opportunity {opportunity.id} changed after it closed"


def _capacity(records: dict[str, Any], facts: PipelineFacts) -> Iterator[str]:
    capacity = {rep.id: rep.attributes["capacity"] for rep in _types(records, v.REP)}
    for instant in sorted({item.created_at for item in facts.opportunities}):
        load: dict[str, int] = {}
        for item in open_pipeline(facts, instant):
            load[item.rep_id] = load.get(item.rep_id, 0) + 1
        for rep, count in sorted(load.items()):
            if count > capacity[rep]:
                yield f"SALES-X2: rep {rep} has {count} open opportunities at {instant}"


def check_invariants(persistence: Any, pipeline: str) -> tuple[str, ...]:
    """Every hard-invariant violation of one pipeline; empty when it holds them all."""
    records = _records(persistence, pipeline)
    facts = read_facts(persistence, pipeline)
    found = [*_schema(records), *_references(records)]
    if found:
        return tuple(found)
    return (*_origins(records, facts), *_outcomes(records, facts), *_capacity(records, facts))
