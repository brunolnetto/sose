"""Record and change Sales Pipeline entities through the real ``Engine`` (#732).

Every state change is a ``LeadChart``, ``OpportunityChart`` or ``ContractChart``
transition run by ``Engine.dispatch(command, once=True)`` and recorded as an
``entity.state_transition`` event; nothing here assigns ``entity.state``. Creation
saves a validated record in the chart's initial state, as other domains do.

A command id is keyed by the entity, the version it was read at and the event, so
delivering the same observation twice commits it once. Steps that touch two
aggregates are ordered so that a retry completes an interrupted step:

- **conversion:** reserve the rep's capacity, save the opportunity, then
  ``convert`` the lead;
- **win:** ``sign`` the contract, then ``win`` the opportunity (its guard reads the
  signed contract), then release the rep's capacity;
- **loss:** ``lose`` the opportunity, then ``withdraw`` its open contract and
  release the rep's capacity.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from . import identity
from . import vocabulary as v
from .entities import new_entity

SCOPE = "sales"


class SalesLifecycleError(ValueError):
    """A step was asked of the wrong entity, in the wrong state, or breaks an invariant."""


def dispatch(engine: Any, entity: Entity, event: str, *, caused_by: Any = None,
             **payload: object) -> Entity:
    """Run one chart event of ``entity`` durably and return the stored result."""
    command = engine.context.commands.create(
        event, target=entity, caused_by=caused_by, payload=payload,
        key=(SCOPE, entity.entity_type, entity.id, entity.version, event),
    )
    engine.dispatch(command, once=True)
    return engine.persistence.entity(entity.entity_type, entity.id)


def _now(engine: Any) -> datetime:
    return engine.context.clock.now


def _save_once(engine: Any, entity: Entity, configured: tuple[str, ...]) -> Entity:
    stored = engine.persistence.entity(entity.entity_type, entity.id)
    if stored is not None:
        if any(stored.attributes.get(name) != entity.attributes.get(name) for name in configured):
            raise SalesLifecycleError(f"{entity.entity_type} {entity.id} is another record")
        return stored
    with engine.persistence.transaction() as uow:
        uow.save_entity(entity)
    return entity


def create_lead(engine: Any, *, pipeline: str, ordinal: int, account_id: str,
                rep_id: str, marketing_lead: dict[str, str] | None = None) -> Entity:
    """Record a ``new`` lead at the engine's logical ``now``; idempotent.

    ``marketing_lead`` (#962) is stored only when the case names one, so a lead
    without a marketing lead id has no such attribute and is never attributed.
    """
    attributes: dict[str, object] = {"pipeline_id": pipeline, "ordinal": ordinal,
                                     "account_id": account_id, "rep_id": rep_id}
    if marketing_lead is not None:
        attributes["marketing_lead"] = dict(marketing_lead)
    lead = new_entity(v.LEAD, identity.lead_id(pipeline, ordinal), attributes, _now(engine))
    return _save_once(engine, lead, ("account_id", "rep_id", "marketing_lead"))


def is_customer(persistence: Any, account_id: str) -> bool:
    """An account is a customer once one of its contracts is signed (derived, not stored)."""
    persistence = entity_reads_of(persistence)
    return any(entity.entity_type == v.CONTRACT and entity.state == "signed"
               and entity.attributes["account_id"] == account_id
               for entity in persistence.entities())


def open_opportunity(engine: Any, *, pipeline: str, ordinal: int, kind: str, account_id: str,
                     rep_id: str, lead: Entity | None, currency: str, amount_minor: int,
                     expected_close_at: datetime) -> Entity:
    """Record an opportunity in ``qualification``; idempotent.

    A new-business opportunity needs a ``qualified`` lead of the same account and rep
    (SALES-R2); an expansion opportunity has no lead and needs an account that is
    already a customer (SALES-R3).
    """
    opportunity_id = identity.opportunity_id(pipeline, ordinal)
    stored = engine.persistence.entity(v.OPPORTUNITY, opportunity_id)
    if stored is None:
        _check_origin(engine.persistence, kind, account_id, rep_id, lead)
    now = _now(engine)
    close = expected_close_at.isoformat()
    opportunity = new_entity(v.OPPORTUNITY, opportunity_id, {
        "pipeline_id": pipeline, "ordinal": ordinal, "kind": kind, "account_id": account_id,
        "rep_id": rep_id, "lead_id": None if lead is None else lead.id, "currency": currency,
        "amount_minor": amount_minor, "expected_close_at": close,
        "revisions": [[now.isoformat(), amount_minor, close]],
    }, now)
    return _save_once(engine, opportunity, ("kind", "account_id", "rep_id", "lead_id"))


def _check_origin(persistence: Any, kind: str, account_id: str, rep_id: str,
                  lead: Entity | None) -> None:
    if kind == v.EXPANSION:
        if lead is not None or not is_customer(persistence, account_id):
            raise SalesLifecycleError("an expansion opportunity needs a customer and no lead")
        return
    if lead is None or lead.state != "qualified":
        raise SalesLifecycleError("a new-business opportunity needs a qualified lead")
    if (lead.attributes["account_id"], lead.attributes["rep_id"]) != (account_id, rep_id):
        raise SalesLifecycleError("an opportunity keeps the account and rep of its lead")


def convert_lead(engine: Any, lead: Entity, opportunity: Entity) -> Entity:
    """``convert`` a qualified lead into ``opportunity``; replaying it does nothing."""
    if lead.state == "converted":
        return lead
    if opportunity.attributes["lead_id"] != lead.id:
        raise SalesLifecycleError(f"opportunity {opportunity.id} is not from lead {lead.id}")
    return dispatch(engine, lead, "convert", opportunity_id=opportunity.id)


def revise(engine: Any, opportunity: Entity, *, amount_minor: int | None = None,
           expected_close_at: datetime | None = None) -> Entity:
    """Record a new amount or expected close date of an open opportunity."""
    close = None if expected_close_at is None else expected_close_at.isoformat()
    return dispatch(engine, opportunity, "revise", revised_at=_now(engine).isoformat(),
                    amount_minor=amount_minor, expected_close_at=close)


def draft_contract(engine: Any, opportunity: Entity, *, discount_bp: int,
                   term_months: int) -> Entity:
    """Draft the contract of an opportunity in ``negotiation``, at its current amount."""
    if opportunity.state != "negotiation":
        raise SalesLifecycleError(f"opportunity {opportunity.id} is not in negotiation")
    if not 0 <= discount_bp < 10_000:
        raise SalesLifecycleError("discount_bp is in [0, 10000)")
    listed = opportunity.attributes["amount_minor"]
    contract = new_entity(v.CONTRACT, identity.contract_id(opportunity.id), {
        "pipeline_id": opportunity.attributes["pipeline_id"], "opportunity_id": opportunity.id,
        "account_id": opportunity.attributes["account_id"],
        "currency": opportunity.attributes["currency"], "list_amount_minor": listed,
        "contract_amount_minor": listed * (10_000 - discount_bp) // 10_000,
        "term_months": term_months,
    }, _now(engine))
    return _save_once(engine, contract, ("opportunity_id",))


def contract_of(persistence: Any, opportunity: Entity) -> Entity | None:
    persistence = entity_reads_of(persistence)
    return persistence.entity(v.CONTRACT, identity.contract_id(opportunity.id))


def win(engine: Any, opportunity: Entity) -> Entity:
    """``win`` an opportunity whose contract is signed (the chart's guard)."""
    contract = contract_of(engine.persistence, opportunity)
    signed = contract is not None and contract.state == "signed"
    return dispatch(engine, opportunity, "win", contract_id=None if contract is None
                    else contract.id, contract_signed=signed)


def lose(engine: Any, opportunity: Entity, reason: str) -> Entity:
    """``lose`` an open opportunity, then withdraw its contract if one is open.

    The chart refuses it once the contract is signed: that opportunity is won.
    """
    contract = contract_of(engine.persistence, opportunity)
    signed = contract is not None and contract.state == "signed"
    lost = dispatch(engine, opportunity, "lose", reason=reason, contract_signed=signed)
    withdraw_open_contract(engine, lost)
    return lost


def withdraw_open_contract(engine: Any, opportunity: Entity) -> bool:
    contract = contract_of(engine.persistence, opportunity)
    if contract is None or contract.state not in {"drafted", "sent"}:
        return False
    dispatch(engine, contract, "withdraw")
    return True


def request_rep(engine: Any, backend: Any, rep_key: str, opportunity_id: str) -> Any:
    """Ask for one unit of the rep's portfolio capacity; the reservation or ``None``."""
    return engine.resources.ensure_requested(
        backend, resource_name=v.rep_resource(rep_key),
        request_id=identity.rep_request_id(rep_key, opportunity_id),
        requested_at=_now(engine),
    )


def release_rep(engine: Any, backend: Any, rep_key: str, opportunity_id: str) -> bool:
    """Give the rep's capacity back once the opportunity is closed; idempotent."""
    request = identity.rep_request_id(rep_key, opportunity_id)
    if not engine.resources.has_request(request):
        return False
    return engine.resources.withdraw(backend, request)
