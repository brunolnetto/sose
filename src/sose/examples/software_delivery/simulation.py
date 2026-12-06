"""Canonical run of the Software delivery domain (#735): the configured changes.

Each configured change is drafted at ``start_at`` and submitted at the first
planning boundary at or after ``start_at + submit_after``. Every outcome on its
path (review rounds, CI builds, rollout attempts, the bake window, the recovery
method and the hotfix's own outcomes) is read from its ``ChangeSpec``. Nothing
is sampled in this mode.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

from .config import ChangeSpec
from .delivery import open_change
from .foundation import build_runtime, seed_resources
from .identity import FEATURE, HOTFIX, change_id
from .progress import Step, advance, flow_done, load_flow


@dataclass(frozen=True, slots=True)
class SoftwareDeliveryEntities:
    """The root change of every configured flow, in configuration order."""

    change_ids: tuple[str, ...]


def _pick(outcomes: tuple[str, ...], index: int) -> str:
    return outcomes[min(index, len(outcomes) - 1)]


class ScriptedPath:
    """One configured change's path, read from its ``ChangeSpec``."""

    def __init__(self, spec: ChangeSpec) -> None:
        self.spec = spec

    def review(self, change) -> str:
        return _pick(self.spec.reviews, int(change.attributes["round"]))

    def build(self, change, run) -> str:
        if change.attributes["kind"] == HOTFIX:
            return self.spec.hotfix_build
        return _pick(self.spec.builds, int(run.attributes["ordinal"]))

    def rollout(self, release, deployment) -> str:
        outcomes = self.spec.hotfix_rollouts if release.attributes["kind"] == HOTFIX else self.spec.rollouts
        return _pick(outcomes, int(deployment.attributes["attempt"]))

    def bake(self, release, deployment) -> str:
        return self.spec.hotfix_bake if release.attributes["kind"] == HOTFIX else self.spec.bake

    def recovery(self, incident) -> str:
        return self.spec.recovery


def seed_reference(persistence, config, *, owner_id: str) -> SoftwareDeliveryEntities:
    """Define the resources and draft every configured change at ``start_at``."""
    seed_resources(persistence, config)
    _, engine = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    step = Step(persistence, engine, None, config, None)
    for spec in config.changes:
        open_change(step, key=(spec.key,), flow_id=None, kind=FEATURE,
                    submit_at=config.start_at + spec.submit_after)
    return SoftwareDeliveryEntities(tuple(change_id(spec.key) for spec in config.changes))


def reconcile_reference(persistence, engine, backend, config, entities: SoftwareDeliveryEntities) -> None:
    """One planning boundary of every configured flow that is not done."""
    if not config.auto_progress:
        return
    flows = []
    for spec in config.changes:
        root_id = change_id(spec.key)
        if not flow_done(load_flow(persistence, root_id)):
            flows.append((root_id, Step(persistence, engine, backend, config, ScriptedPath(spec))))
    advance(flows)


def run_happy_path(*, owner_id: str = "software-delivery-happy-path", ticks: int = 64, config=None):
    """Run the canonical changes through the job runner for ``ticks`` boundaries."""
    from .definition import definition

    persistence = MemoryPersistence()
    job = SimulationJob(job_id=owner_id, definition=definition, persistence=persistence,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    state = job.initialize({} if config is None else config)
    for index in range(ticks):
        job.run_trigger(trigger_id=f"{owner_id}-{index}")
    return persistence, state.bootstrap_state


__all__ = ["ScriptedPath", "SoftwareDeliveryEntities", "reconcile_reference",
           "run_happy_path", "seed_reference"]
