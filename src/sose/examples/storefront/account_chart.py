"""Charts of the opt-in customer accounts (#1021).

Both charts are registered only when ``StorefrontConfig.accounts`` is set, so
canonical runs keep their chart registry and their bytes.

- An account is ``registered`` by its first linked visit. Its identity and birth
  year never change afterwards.
- Its region and segment live in revisions. A revision ``take_effect``\\ s at its
  logical instant and is ``supersede``\\ d at the instant its successor takes
  effect, so the exported ``state_entry`` rows of the revisions give each
  account's region and segment at any instant, with no gap and no overlap.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

ACCOUNT = "storefront_account"
ACCOUNT_REVISION = "storefront_account_revision"


@probabilistic_transitions({}, excluded_events={"register"})
class StorefrontAccountChart(StateChart):
    """A customer account: its first linked visit registers it."""

    allow_event_without_transition = False

    pending = State(initial=True)
    registered = State(final=True)

    register = pending.to(registered)


@probabilistic_transitions({}, excluded_events={"take_effect", "supersede"})
class StorefrontAccountRevisionChart(StateChart):
    """One version of an account's region and segment."""

    allow_event_without_transition = False

    pending = State(initial=True)
    effective = State()
    superseded = State(final=True)

    take_effect = pending.to(effective)
    supersede = effective.to(superseded)
