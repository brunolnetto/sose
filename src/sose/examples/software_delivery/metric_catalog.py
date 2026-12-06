"""What the Software delivery domain derives of the catalog's Engineering metrics (#735).

``docs/architecture/metric-catalog-derivation.md`` places nine Engineering
metrics in the new software-delivery domain; each is declared here exactly once,
as ``derived``, ``proxy`` or ``not_derivable``. A derived metric has a formula,
the timestamps it reads and an evidence class. Values are read from persisted
simulated records (``observed``); every behavioural parameter that generated
them is an assumed model parameter, so no value is empirical truth. A metric
that is not derivable names the missing source and is reported as not
derivable, never as 0. The three remaining Engineering metrics are owned by
``itsm`` (``OWNED_ELSEWHERE``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sose.organizational.model_spec import EvidenceClass

Derivability = Literal["derived", "proxy", "not_derivable"]

GO_LIVE = "occurred_at of the deployment's go_live transition"
SUBMIT = "occurred_at of the change's submit transition"
DEPLOY = "occurred_at of the change's deploy transition (same instant as its deployment's go_live)"
BAKE_END = "occurred_at of the deployment's verify or fail transition"
FAIL = "occurred_at of the causing deployment's fail transition (incident detection)"
RESTORE = "occurred_at of the incident's restore transition"
RELEASE_END = "occurred_at of the release's certify, roll_back, patch or withdraw transition"
_SUBMISSION = ("lead time starts at the change request's submission: the first commit is not "
               "modelled, so authoring time before review is not counted")
_REMEDIATION = ("a remediation deployment is one created for an incident (deployment.incident_id "
                "is set at creation): a rollback, or a hotfix release's rollout")
_DETECTION = ("impact starts at detection (the failing deployment's fail transition); the "
              "undetected time between go_live and detection is not observed")
_OUTAGES = ("only deployment-caused outages are modelled: no infrastructure, dependency or "
            "capacity outage exists in this domain, so the value is an upper bound of availability")


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    formula: str
    unit: str
    timestamps: tuple[str, ...] = ()
    evidence_class: EvidenceClass | None = EvidenceClass.OBSERVED
    assumptions: tuple[str, ...] = ()
    missing_source: str | None = None
    ground_truth: str = "none"

    def __post_init__(self) -> None:
        if (self.derivability == "not_derivable") != (self.missing_source is not None):
            raise ValueError(f"{self.metric_id}: only a non-derivable metric names a missing source")
        if (self.derivability == "not_derivable") != (self.evidence_class is None):
            raise ValueError(f"{self.metric_id}: a non-derivable metric has no evidence class")
        if self.derivability == "proxy" and not self.assumptions:
            raise ValueError(f"{self.metric_id}: a proxy must state the assumption it rests on")


def _d(metric_id, formula, unit, timestamps, *assumptions, ground_truth="none") -> MetricDefinition:
    return MetricDefinition(f"engineering.{metric_id}", "derived", formula, unit, tuple(timestamps),
                            assumptions=assumptions, ground_truth=ground_truth)


METRICS: tuple[MetricDefinition, ...] = (
    _d("change_fail_rate", "release deployments that failed in their bake window / release "
       "deployments whose bake window ended (verify or fail) in the window", "share of deployments",
       (BAKE_END,), "rollback deployments are excluded: they redeploy a known-good state",
       ground_truth="mechanistic: bake.fail_bake, from the normalized decision weights (workload mode)"),
    _d("change_lead_time", "median over changes deployed in the window of (deploy - submit)",
       "hours", (SUBMIT, DEPLOY), _SUBMISSION),
    _d("change_volume", "changes deployed to production in the window (feature and hotfix)",
       "changes", (DEPLOY,)),
    _d("deployment_frequency", "deployments that went live in the window (release and rollback) "
       "/ window length in days", "deployments per day", (GO_LIVE,)),
    _d("deployment_rework_rate", "remediation deployments that went live in the window / "
       "deployments that went live in the window", "share of deployments", (GO_LIVE,), _REMEDIATION),
    MetricDefinition("engineering.error_rate", "not_derivable",
                     "failed requests / requests served", "share of requests", evidence_class=None,
                     missing_source="no production request traffic is simulated (no request-load "
                                    "process, no per-request outcome); the domain's requests are "
                                    "change requests, not service requests"),
    _d("failed_deployment_recovery_time", "median over incidents restored in the window of "
       "(restore - fail of the deployment that caused it)", "hours", (FAIL, RESTORE), _DETECTION),
    _d("release_success_rate", "releases certified stable / releases concluded (certified, rolled "
       "back, patched or withdrawn) in the window", "share of releases", (RELEASE_END,),
       "a patched release (fixed forward by a hotfix) is not a success",
       ground_truth="mechanistic: (1 - rollout.abort_rollout ** max_rollout_attempts) * "
                    "(1 - bake.fail_bake), from the normalized decision weights (workload mode)"),
    MetricDefinition("engineering.service_availability", "proxy",
                     "1 - (time in the window with an open incident, from detection to restore) "
                     "/ window length", "share of time", (FAIL, RESTORE),
                     assumptions=(_DETECTION, _OUTAGES)),
)

BY_ID = {metric.metric_id: metric for metric in METRICS}

# Engineering metrics the derivation plan places in ``itsm`` (tier 1), with what this domain adds.
OWNED_ELSEWHERE: dict[str, str] = {
    "engineering.incident_count": "itsm incidents; delivery_incident counts deployment-caused "
                                  "incidents only, a subset",
    "engineering.incident_rate": "itsm incidents; delivery_incident counts deployment-caused "
                                 "incidents only, a subset",
    "engineering.mean_time_to_recover": "itsm incidents; failed_deployment_recovery_time is the "
                                        "deployment-caused counterpart",
}
