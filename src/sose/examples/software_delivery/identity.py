"""Names and deterministic identities of the Software delivery domain (#735).

Every identity is derived from the identity of what caused the entity, so a
retried planning step finds the record it already saved instead of creating a
second one.
"""

from __future__ import annotations

from sose.core.identity import deterministic_id

DOMAIN = "software_delivery"
NAMESPACE = "software-delivery"

CHANGE = "delivery_change"
PIPELINE_RUN = "delivery_pipeline_run"
RELEASE = "delivery_release"
DEPLOYMENT = "delivery_deployment"
INCIDENT = "delivery_incident"

CI_RUNNER = "ci_runner"
DEPLOY_LOCK = "production_deploy_lock"
RESPONDER = "on_call_responder"

FEATURE = "feature"
HOTFIX = "hotfix"
RELEASE_KIND = "release"
ROLLBACK = "rollback"


def entity_id(entity_type: str, *key: object) -> str:
    return deterministic_id("entity", entity_type, NAMESPACE, *key)


def change_id(key: str) -> str:
    """The root change of a flow: a configured change key or a workload case id."""
    return entity_id(CHANGE, key)


def hotfix_change_id(incident: str) -> str:
    return entity_id(CHANGE, HOTFIX, incident)


def run_id(change: str, ordinal: int) -> str:
    """The ``ordinal``-th CI pipeline run of a change (0-based)."""
    return entity_id(PIPELINE_RUN, change, ordinal)


def release_id(change: str) -> str:
    """The one release (versioned artifact) built from a merged change."""
    return entity_id(RELEASE, change)


def deployment_id(release: str, attempt: int) -> str:
    """The ``attempt``-th rollout of a release to production (0-based)."""
    return entity_id(DEPLOYMENT, release, attempt)


def rollback_deployment_id(incident: str) -> str:
    return entity_id(DEPLOYMENT, ROLLBACK, incident)


def incident_id(deployment: str) -> str:
    """The production incident a failed deployment opens (at most one)."""
    return entity_id(INCIDENT, deployment)


def request_id(resource: str, holder: str) -> str:
    """The resource request of one holder (a run, a deployment or an incident)."""
    return f"{NAMESPACE}:{resource}:{holder}"
