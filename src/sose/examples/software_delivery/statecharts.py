"""StateCharts of the Software delivery domain (#735).

The charts are the legal topology of the delivery process; their states,
events and guards are documented in section 5 of the specification. Every
transition is deterministic: canonical mode reads each outcome from the
configuration, workload mode samples it on its own case chart (``workload.py``),
and the reconciler dispatches the event the outcome names.

Guards read event keywords (what the caller observed) and the entity's own
attributes, never another aggregate. An event the state or a guard does not
allow is an error (``allow_event_without_transition = False``):

- a change merges only with a passed CI run of its current build, and returns
  to revision only with a failed one;
- a CI run starts only while it holds a ``ci_runner``;
- a deployment begins only while it holds the ``production_deploy_lock``;
- an incident is engaged only by a responder holding ``on_call_responder`` and
  with a recovery method; it is restored only by its own remediation.
"""

from __future__ import annotations

from statemachine import State, StateChart

from .identity import (
    HOTFIX,
    ROLLBACK,
    hotfix_change_id,
    release_id,
    rollback_deployment_id,
    run_id,
)

RECOVERY_METHODS = frozenset({ROLLBACK, HOTFIX})


def _given(value: object) -> bool:
    return isinstance(value, str) and bool(value)


class ChangeChart(StateChart):
    """A change request: reviewed, built by CI, merged, then deployed to production."""

    allow_event_without_transition = False

    drafted = State(initial=True)
    in_review = State()
    revising = State()
    approved = State()
    merged = State()
    deployed = State()
    abandoned = State(final=True)
    withdrawn = State(final=True)
    reverted = State(final=True)

    submit = drafted.to(in_review)
    approve = in_review.to(approved)
    request_changes = in_review.to(revising)
    resubmit = revising.to(in_review, on="next_round")
    abandon = in_review.to(abandoned) | revising.to(abandoned)
    merge = approved.to(merged, cond="build_passed", on="count_build")
    reject_build = approved.to(revising, cond="build_failed", on="count_build")
    deploy = merged.to(deployed, cond="has_deployment", on="record_deployment")
    withdraw = merged.to(withdrawn, cond="release_withdrawn")
    revert = deployed.to(reverted, cond="has_rollback", on="record_revert")

    def _current_build(self, pipeline_run_id: object) -> bool:
        attributes = self.model.attributes
        return pipeline_run_id == run_id(self.model.id, int(attributes["builds"]))

    def build_passed(self, pipeline_run_id: object = None, run_state: object = None,
                     **_kwargs: object) -> bool:
        return self._current_build(pipeline_run_id) and run_state == "passed"

    def build_failed(self, pipeline_run_id: object = None, run_state: object = None,
                     **_kwargs: object) -> bool:
        return self._current_build(pipeline_run_id) and run_state == "failed"

    def count_build(self, **_kwargs: object) -> None:
        self.model.attributes["builds"] = int(self.model.attributes["builds"]) + 1

    def next_round(self, **_kwargs: object) -> None:
        self.model.attributes["round"] = int(self.model.attributes["round"]) + 1

    def has_deployment(self, deployment_id: object = None, **_kwargs: object) -> bool:
        return _given(deployment_id)

    def record_deployment(self, deployment_id: str, **_kwargs: object) -> None:
        self.model.attributes["deployment_id"] = deployment_id

    def release_withdrawn(self, release_state: object = None, **_kwargs: object) -> bool:
        return release_state == "withdrawn"

    def has_rollback(self, rollback_id: object = None, **_kwargs: object) -> bool:
        return _given(rollback_id)

    def record_revert(self, rollback_id: str, **_kwargs: object) -> None:
        self.model.attributes["reverted_by"] = rollback_id


class PipelineRunChart(StateChart):
    """One CI pipeline run of a change's current build, on a ``ci_runner``."""

    allow_event_without_transition = False

    queued = State(initial=True)
    running = State()
    passed = State(final=True)
    failed = State(final=True)

    start = queued.to(running, cond="holds_runner", on="record_runner")
    succeed = running.to(passed)
    fail = running.to(failed)

    def holds_runner(self, reservation_id: object = None, **_kwargs: object) -> bool:
        return _given(reservation_id)

    def record_runner(self, reservation_id: str, **_kwargs: object) -> None:
        self.model.attributes["runner_reservation_id"] = reservation_id


class ReleaseChart(StateChart):
    """A versioned artifact built from one merged change, until it is stable or removed."""

    allow_event_without_transition = False

    candidate = State(initial=True)
    live = State()
    faulty = State()
    stable = State(final=True)
    withdrawn = State(final=True)
    rolled_back = State(final=True)
    patched = State(final=True)

    promote = candidate.to(live, cond="has_deployment")
    certify = live.to(stable)
    fault = live.to(faulty, cond="has_deployment")
    withdraw = candidate.to(withdrawn)
    roll_back = faulty.to(rolled_back, cond="has_rollback")
    patch = faulty.to(patched, cond="has_hotfix_release", on="record_patch")

    def has_deployment(self, deployment_id: object = None, **_kwargs: object) -> bool:
        return _given(deployment_id)

    def has_rollback(self, rollback_id: object = None, **_kwargs: object) -> bool:
        return _given(rollback_id)

    def has_hotfix_release(self, hotfix_release_id: object = None, **_kwargs: object) -> bool:
        return _given(hotfix_release_id) and hotfix_release_id != self.model.id

    def record_patch(self, hotfix_release_id: str, **_kwargs: object) -> None:
        self.model.attributes["patched_by"] = hotfix_release_id


class DeploymentChart(StateChart):
    """One rollout to production under the deploy lock, then its bake window."""

    allow_event_without_transition = False

    queued = State(initial=True)
    rolling_out = State()
    baking = State()
    aborted = State(final=True)
    verified = State(final=True)
    failed = State(final=True)

    begin = queued.to(rolling_out, cond="holds_lock", on="record_lock")
    go_live = rolling_out.to(baking)
    abort = rolling_out.to(aborted)
    verify = baking.to(verified)
    fail = baking.to(failed)

    def holds_lock(self, reservation_id: object = None, **_kwargs: object) -> bool:
        return _given(reservation_id)

    def record_lock(self, reservation_id: str, **_kwargs: object) -> None:
        self.model.attributes["lock_reservation_id"] = reservation_id


class IncidentChart(StateChart):
    """A production failure caused by one deployment, until service is restored."""

    allow_event_without_transition = False

    open = State(initial=True)
    mitigating = State()
    restored = State(final=True)

    engage = open.to(mitigating, cond="holds_responder", on="record_engagement")
    fall_back = mitigating.to.itself(cond="hotfix_failed", on="record_fallback")
    restore = mitigating.to(restored, cond="is_remediation", on="record_restore")

    def holds_responder(self, reservation_id: object = None, method: object = None,
                        **_kwargs: object) -> bool:
        return _given(reservation_id) and method in RECOVERY_METHODS

    def record_engagement(self, reservation_id: str, method: str, **_kwargs: object) -> None:
        self.model.attributes["responder_reservation_id"] = reservation_id
        self.model.attributes["method"] = method

    def hotfix_failed(self, **_kwargs: object) -> bool:
        return self.model.attributes["method"] == HOTFIX

    def record_fallback(self, **_kwargs: object) -> None:
        self.model.attributes["method"] = ROLLBACK
        self.model.attributes["fell_back"] = True

    def is_remediation(self, deployment_id: object = None, release: object = None,
                       **_kwargs: object) -> bool:
        if self.model.attributes["method"] == ROLLBACK:
            return deployment_id == rollback_deployment_id(self.model.id)
        return _given(deployment_id) and release == release_id(hotfix_change_id(self.model.id))

    def record_restore(self, deployment_id: str, **_kwargs: object) -> None:
        self.model.attributes["restored_by"] = deployment_id
