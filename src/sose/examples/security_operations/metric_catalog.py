"""How each Security metric of the catalog derives from this domain, or why it does not (#736).

The eight ``security.*`` metrics of ``docs/architecture/metric-catalog-derivation.md``
are declared here with their formula, the timestamp that places them in a period,
their evidence class and their derivability:

- ``derivable``: computed from recorded transitions and recorded attributes;
- ``not_derivable``: no SOSE record supports it; it is reported as not derivable,
  never as zero, and names what is missing.

The evidence class is ``observed``: each derivable metric reads only recorded
facts. Recorded facts are simulated: the onsets, delays, verdicts and outcomes of a
run are assumed, synthetic configuration or seeded decisions, never empirical
truth. The time to detect reads a threat's true onset (ground truth, available
only because the run simulates it); a real SOC estimates onset forensically. No
metric reads an attribute that encodes its own outcome: the SLA due date is the
policy deadline set at discovery, and whether it was met is computed from the
remediation transition.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sose.organizational.model_spec import EvidenceClass


class Derivability(StrEnum):
    DERIVABLE = "derivable"
    NOT_DERIVABLE = "not_derivable"


class Unit(StrEnum):
    COUNT = "count"
    RATIO = "ratio"
    HOURS = "hours"
    DAYS = "days"


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    evidence: EvidenceClass | None
    unit: Unit
    formula: str
    timestamp: str
    note: str = ""

    def __post_init__(self) -> None:
        if (self.derivability is Derivability.NOT_DERIVABLE) != (self.evidence is None):
            raise ValueError(f"{self.metric_id}: only a non-derivable metric has no evidence class")


D, N = Derivability.DERIVABLE, Derivability.NOT_DERIVABLE
OBS = EvidenceClass.OBSERVED

DEFINITIONS: tuple[MetricDefinition, ...] = (
    MetricDefinition("security.critical_vulnerability_count", D, OBS, Unit.COUNT,
                     "count(vulnerabilities of severity critical open or remediating at t)",
                     "snapshot instant t = window end; records at or before t only"),
    MetricDefinition("security.mean_time_to_contain", D, OBS, Unit.HOURS,
                     "mean(incident.contained_at - detection.detected_at) over incidents contained",
                     "occurred_at of the incident's contain transition, in the window",
                     note="from the observation that became the incident; includes the wait "
                          "for an analyst"),
    MetricDefinition("security.mean_time_to_detect", D, OBS, Unit.HOURS,
                     "mean(detection.detected_at - threat.onset_at) over incidents opened with "
                     "a threat", "incident.opened_at (confirm), in the window",
                     note="onset_at is the simulated true onset (ground truth); detected_at is "
                          "the creation of the detection that was confirmed; benign incidents "
                          "have no onset and are excluded"),
    MetricDefinition("security.mean_time_to_remediate", D, OBS, Unit.DAYS,
                     "mean(remediated_at - discovered_at) over vulnerabilities remediated",
                     "occurred_at of the vulnerability's remediate transition, in the window",
                     note="vulnerability remediation; incident eradication is a separate step"),
    MetricDefinition("security.phishing_failure_rate", N, None, Unit.RATIO,
                     "users who failed a phishing simulation / users targeted", "",
                     note="no workforce and no phishing simulation campaign are modelled; needs "
                          "a population of employees (#734) and simulated phishing emails"),
    MetricDefinition("security.security_control_compliance", D, OBS, Unit.RATIO,
                     "controls whose latest test in the window passed / controls tested in "
                     "the window", "occurred_at of the test's pass_test or fail_test transition, "
                     "in the window"),
    MetricDefinition("security.security_incident_count", D, OBS, Unit.COUNT,
                     "count(incidents opened)", "incident.opened_at (confirm), in the window",
                     note="confirmed incidents, including a benign alert escalated in error; "
                          "dismissed detections are not incidents"),
    MetricDefinition("security.vulnerability_remediation_sla_rate", D, OBS, Unit.RATIO,
                     "vulnerabilities remediated at or before sla_due_at / vulnerabilities due, "
                     "less those accepted as a risk before their due date",
                     "sla_due_at, in the window",
                     note="a vulnerability is judged at its due date, so one still open then "
                          "counts as missed and no outcome after the window is read"),
)
BY_ID: Mapping[str, MetricDefinition] = {item.metric_id: item for item in DEFINITIONS}
