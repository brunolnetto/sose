"""Lead, opportunity and contract lifecycles of the Sales Pipeline domain (#732).

``SubscriptionEventChart`` (#1034) is the one-step chart of an opt-in subscription
event: ``record`` is its run-owned ``entity.state_transition``, the evidence the
canonical export needs to attribute the event to the run. It is registered only when
``subscriptions`` is configured, so canonical runs keep their registry and bytes.

The charts are the legal topology of the process; their states, events, guards and
invariants are documented in ``docs/examples/sales-pipeline/specification.md``,
section 5. They are deterministic: in the canonical reference the configuration
chooses each case's path, and the reconciler dispatches the event that path takes.

Guards read event keywords, never other aggregates: the caller passes what it
observed (the opportunity a lead was converted into, whether the contract of an
opportunity is signed), and the Engine hands the same keywords to the guard and to
the executed action. An event the state or a guard does not allow is an error.

Three transitions write attributes, each exactly once per transition:

- ``convert`` records the opportunity the lead became;
- ``revise`` appends one revision of the opportunity's amount or expected close
  date to ``revisions`` (an append-only history, so an earlier value stays
  readable as of its own time);
- ``win`` records the signed contract, ``lose`` the loss reason, and
  ``disqualify`` the disqualification reason.
"""

from __future__ import annotations

from datetime import datetime

from statemachine import State, StateChart

from .vocabulary import DISQUALIFICATION_REASONS, LOSS_REASONS


def _iso(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


class LeadChart(StateChart):
    """Lifecycle of one ``sales_lead``: worked, then qualified or disqualified."""

    allow_event_without_transition = False

    new = State(initial=True)
    working = State()
    qualified = State()
    converted = State(final=True)
    disqualified = State(final=True)

    work = new.to(working)
    qualify = working.to(qualified)
    disqualify = (
        new.to(disqualified, cond="has_disqualification", on="record_disqualification")
        | working.to(disqualified, cond="has_disqualification", on="record_disqualification")
        | qualified.to(disqualified, cond="has_disqualification", on="record_disqualification")
    )
    convert = qualified.to(converted, cond="has_opportunity", on="record_opportunity")

    def has_disqualification(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in DISQUALIFICATION_REASONS

    def record_disqualification(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["disqualification_reason"] = reason

    def has_opportunity(self, opportunity_id: object = None, **_kwargs: object) -> bool:
        return isinstance(opportunity_id, str) and bool(opportunity_id)

    def record_opportunity(self, opportunity_id: str, **_kwargs: object) -> None:
        self.model.attributes["opportunity_id"] = opportunity_id


class OpportunityChart(StateChart):
    """Lifecycle of one ``sales_opportunity`` through the pipeline stages.

    ``revise_proposal`` is a stage regression (negotiation back to proposal).
    ``revise`` keeps the stage and records a new amount or expected close date.
    ``win`` needs the signed contract (``contract_signed``); ``lose`` needs a reason,
    and is refused in negotiation once the contract is signed.
    """

    allow_event_without_transition = False

    qualification = State(initial=True)
    proposal = State()
    negotiation = State()
    closed_won = State(final=True)
    closed_lost = State(final=True)

    propose = qualification.to(proposal)
    negotiate = proposal.to(negotiation)
    revise_proposal = negotiation.to(proposal)
    revise = (
        qualification.to.itself(cond="is_revision", on="record_revision")
        | proposal.to.itself(cond="is_revision", on="record_revision")
        | negotiation.to.itself(cond="is_revision", on="record_revision")
    )
    win = negotiation.to(closed_won, cond="contract_is_signed", on="record_win")
    lose = (
        qualification.to(closed_lost, cond="has_loss_reason", on="record_loss")
        | proposal.to(closed_lost, cond="has_loss_reason", on="record_loss")
        | negotiation.to(closed_lost, cond="has_loss_reason", unless="has_signed_contract",
                         on="record_loss")
    )

    def is_revision(self, revised_at: object = None, amount_minor: object = None,
                    expected_close_at: object = None, **_kwargs: object) -> bool:
        if not _iso(revised_at) or (amount_minor is None and expected_close_at is None):
            return False
        amount_ok = amount_minor is None or (type(amount_minor) is int and amount_minor > 0)
        close_ok = expected_close_at is None or _iso(expected_close_at)
        return amount_ok and close_ok

    def record_revision(self, revised_at: str, amount_minor: int | None = None,
                        expected_close_at: str | None = None, **_kwargs: object) -> None:
        attributes = self.model.attributes
        if amount_minor is not None:
            attributes["amount_minor"] = amount_minor
        if expected_close_at is not None:
            attributes["expected_close_at"] = expected_close_at
        attributes["revisions"] = [
            *attributes["revisions"],
            [revised_at, attributes["amount_minor"], attributes["expected_close_at"]],
        ]

    def contract_is_signed(self, contract_id: object = None, contract_signed: bool = False,
                           **_kwargs: object) -> bool:
        return contract_signed is True and isinstance(contract_id, str) and bool(contract_id)

    def record_win(self, contract_id: str, **_kwargs: object) -> None:
        self.model.attributes["contract_id"] = contract_id

    def has_signed_contract(self, contract_signed: bool = False, **_kwargs: object) -> bool:
        return contract_signed is True

    def has_loss_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in LOSS_REASONS

    def record_loss(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["loss_reason"] = reason


class ContractChart(StateChart):
    """Lifecycle of one ``sales_contract``: drafted, issued (``sent``), then signed or withdrawn."""

    allow_event_without_transition = False

    drafted = State(initial=True)
    sent = State()
    signed = State(final=True)
    withdrawn = State(final=True)

    issue = drafted.to(sent)
    sign = sent.to(signed)
    withdraw = drafted.to(withdrawn) | sent.to(withdrawn)


class SubscriptionEventChart(StateChart):
    """One ``sales_subscription_event``: saved ``pending``, then ``recorded`` once (#1034)."""

    allow_event_without_transition = False

    pending = State(initial=True)
    recorded = State(final=True)

    record = pending.to(recorded)
