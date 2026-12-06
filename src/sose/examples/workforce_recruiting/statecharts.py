"""StateCharts of the workforce and recruiting domain (#734).

Every chart is strict: an event the current state does not allow raises instead
of being ignored, because a reconciler that sends it has observed something the
process cannot do. No canonical event is sampled. Canonical paths are chosen by
configuration (as in every other reference domain); the sampled variant of the
recruiting decisions lives in ``workload.py``.

The topology, guards and invariants are documented in
``docs/examples/workforce-recruiting/specification.md``.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

REQUISITION_EVENTS = ("extend_offer", "reopen", "fill", "cancel")
APPLICATION_EVENTS = (
    "begin_screening", "pass_screening", "begin_interview", "record_no_show",
    "complete_interview", "extend_offer", "hire", "decline_offer", "expire_offer",
    "reject", "withdraw",
)
OFFER_EVENTS = ("accept", "decline", "expire")
EMPLOYEE_EVENTS = (
    "complete_onboarding", "start_absence", "end_absence", "change_role", "resign",
    "dismiss", "separate",
)
ABSENCE_EVENTS = ("close",)
SEPARATION_EVENTS = ("complete",)

# Employee states that count towards headcount: employed, whatever the activity.
EMPLOYED_STATES = frozenset({"onboarding", "active", "on_leave", "serving_notice"})


@probabilistic_transitions({}, excluded_events=REQUISITION_EVENTS)
class JobRequisitionChart(StateChart):
    """One approved opening. At most one offer is outstanding at a time."""

    allow_event_without_transition = False

    open = State(initial=True)
    offer_pending = State()
    filled = State(final=True)
    cancelled = State(final=True)

    extend_offer = open.to(offer_pending)
    reopen = offer_pending.to(open)
    fill = offer_pending.to(filled)
    cancel = open.to(cancelled)


@probabilistic_transitions({}, excluded_events=APPLICATION_EVENTS)
class ApplicationChart(StateChart):
    """One candidate's application to one requisition."""

    allow_event_without_transition = False

    applied = State(initial=True)
    screening = State()
    interview_scheduled = State()
    interviewing = State()
    shortlisted = State()
    offered = State()
    hired = State(final=True)
    rejected = State(final=True)
    withdrawn = State(final=True)
    no_show = State(final=True)
    offer_declined = State(final=True)
    offer_expired = State(final=True)

    begin_screening = applied.to(screening)
    pass_screening = screening.to(interview_scheduled)
    begin_interview = interview_scheduled.to(interviewing)
    record_no_show = interview_scheduled.to(no_show)
    complete_interview = interviewing.to(shortlisted)
    extend_offer = shortlisted.to(offered)
    hire = offered.to(hired)
    decline_offer = offered.to(offer_declined)
    expire_offer = offered.to(offer_expired)
    reject = (
        applied.to(rejected)
        | screening.to(rejected)
        | interview_scheduled.to(rejected)
        | interviewing.to(rejected)
        | shortlisted.to(rejected)
    )
    withdraw = (
        applied.to(withdrawn)
        | interview_scheduled.to(withdrawn)
        | shortlisted.to(withdrawn)
    )


@probabilistic_transitions({}, excluded_events=OFFER_EVENTS)
class OfferChart(StateChart):
    """An offer extended to one shortlisted application; it ends exactly once."""

    allow_event_without_transition = False

    extended = State(initial=True)
    accepted = State(final=True)
    declined = State(final=True)
    expired = State(final=True)

    accept = extended.to(accepted)
    decline = extended.to(declined)
    expire = extended.to(expired)


@probabilistic_transitions({}, excluded_events=EMPLOYEE_EVENTS)
class EmployeeChart(StateChart):
    """Employment of one hired candidate, from onboarding to exit."""

    allow_event_without_transition = False

    onboarding = State(initial=True)
    active = State()
    on_leave = State()
    serving_notice = State()
    exited = State(final=True)

    complete_onboarding = onboarding.to(active)
    start_absence = active.to(on_leave)
    end_absence = on_leave.to(active)
    # A role change keeps the employee active; the event itself is the record.
    change_role = active.to.itself()
    resign = active.to(serving_notice)
    dismiss = active.to(serving_notice)
    separate = serving_notice.to(exited)


@probabilistic_transitions({}, excluded_events=ABSENCE_EVENTS)
class AbsenceChart(StateChart):
    """One absence spell of one employee; it starts ongoing and closes once."""

    allow_event_without_transition = False

    ongoing = State(initial=True)
    closed = State(final=True)

    close = ongoing.to(closed)


@probabilistic_transitions({}, excluded_events=SEPARATION_EVENTS)
class SeparationChart(StateChart):
    """The exit of one employee: notice is given, then the exit takes effect."""

    allow_event_without_transition = False

    notice_period = State(initial=True)
    completed = State(final=True)

    complete = notice_period.to(completed)
