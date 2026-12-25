"""Scripted shopper sessions of canonical mode (#737).

A script is a list of actions, one per shopper step; step 0 starts the session
with its first action, a product view. Actions:

- ``view:<sku>``; ``add:<sku>`` or ``add:<sku>:<quantity>`` (only a viewed SKU);
  ``remove:<sku>`` (a whole line);
- ``checkout`` (a non-empty cart); ``pay:authorize`` or ``pay:decline:<reason>``
  (the one payment attempt of the open checkout and the provider's answer);
- ``leave``. A script that runs out of actions leaves at its next step.

``after_purchase`` is what the shopper does with the placed order: ``keep``,
``cancel:<reason>`` inside the cancellation window, or ``return:<reason>``
after delivery. The script is checked statically as if every checkout could
reserve its lines; at run time a refused reservation makes the next ``pay``
inapplicable, and an inapplicable step means the shopper gives up and leaves.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field

from .vocabulary import CANCEL_REASONS, DECLINE_REASONS, RETURN_REASONS


@dataclass(frozen=True, slots=True)
class Action:
    kind: str  # view, add, remove, checkout, authorize, decline, leave
    sku: str | None = None
    quantity: int = 1
    reason: str | None = None
    # Workload mode with the opt-in delivery promise (#1023): whole days promised at placement.
    promised_days: int | None = None


class ScriptedSession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", max_length=64)
    start_offset: timedelta = Field(ge=timedelta(0))
    actions: tuple[str, ...] = Field(min_length=1)
    after_purchase: str = "keep"


def _quantity(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise ValueError(f"quantity must be a positive integer, not {text!r}")
    return int(text)


def _reasoned(kind: str, reason: str, vocabulary: tuple[str, ...]) -> Action:
    if reason not in vocabulary:
        raise ValueError(f"unknown {kind} reason {reason!r}; expected one of {list(vocabulary)}")
    return Action(kind, reason=reason)


def _pay(rest: list[str]) -> Action | None:
    if rest == ["authorize"]:
        return Action("authorize")
    if len(rest) == 2 and rest[0] == "decline":
        return _reasoned("decline", rest[1], DECLINE_REASONS)
    return None


def _parse(head: str, rest: list[str]) -> Action | None:
    if head in {"checkout", "leave"}:
        return None if rest else Action(head)
    if head in {"view", "remove"}:
        return Action(head, sku=rest[0]) if len(rest) == 1 else None
    if head == "add" and len(rest) in {1, 2}:
        return Action("add", sku=rest[0], quantity=_quantity(rest[1]) if len(rest) == 2 else 1)
    return _pay(rest) if head == "pay" else None


def parse_action(text: str) -> Action:
    head, *rest = text.split(":")
    action = _parse(head, rest)
    if action is None:
        raise ValueError(f"unknown scripted action {text!r}")
    return action


def parse_after_purchase(text: str) -> Action:
    if text == "keep":
        return Action("keep")
    head, _, reason = text.partition(":")
    if head == "cancel":
        return _reasoned("cancel", reason, CANCEL_REASONS)
    if head == "return":
        return _reasoned("return", reason, RETURN_REASONS)
    raise ValueError(f"after_purchase must be keep, cancel:<reason> or return:<reason>, not {text!r}")


@dataclass(slots=True)
class _Walk:
    skus: set[str]
    viewed: set[str]
    cart: set[str]
    checking_out: bool = False
    ended: bool = False


def _browse_step(walk: _Walk, action: Action) -> None:
    if walk.checking_out:
        raise ValueError(f"{action.kind} is not possible during a checkout")
    if action.sku not in walk.skus:
        raise ValueError(f"unknown SKU {action.sku!r}")
    if action.kind == "view":
        walk.viewed.add(action.sku)
    elif action.kind == "add":
        if action.sku not in walk.viewed:
            raise ValueError(f"{action.sku!r} is added before it is viewed")
        walk.cart.add(action.sku)
    elif action.sku not in walk.cart:
        raise ValueError(f"{action.sku!r} is removed but not in the cart")
    else:
        walk.cart.discard(action.sku)


def _checkout_step(walk: _Walk, action: Action) -> None:
    if action.kind == "checkout":
        if walk.checking_out or not walk.cart:
            raise ValueError("a checkout needs a non-empty cart and no open checkout")
        walk.checking_out = True
        return
    if not walk.checking_out:
        raise ValueError("a payment needs an open checkout")
    walk.checking_out = False
    walk.ended = action.kind == "authorize"


def check_script(session: ScriptedSession, skus: set[str], timeout_steps: int) -> None:
    """Refuse a script no shopper could follow, as if every reservation succeeds."""
    actions = [parse_action(text) for text in session.actions]
    if actions[0].kind != "view":
        raise ValueError(f"session {session.key!r} must start with a product view")
    if len(actions) > timeout_steps:
        raise ValueError(f"session {session.key!r} is longer than session_timeout_steps")
    walk = _Walk(skus=skus, viewed=set(), cart=set())
    for action in actions:
        if walk.ended:
            raise ValueError(f"session {session.key!r} acts after it has ended")
        if action.kind in {"view", "add", "remove"}:
            _browse_step(walk, action)
        elif action.kind == "leave":
            walk.ended = True
        else:
            _checkout_step(walk, action)
    after = parse_after_purchase(session.after_purchase)
    if after.kind != "keep" and actions[-1].kind != "authorize":
        raise ValueError(f"session {session.key!r} cancels or returns an order it never places")
