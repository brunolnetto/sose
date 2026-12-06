"""Vocabulary of the Security Operations domain (#736).

The names below are the contract shared by the StateCharts, the entities, the
reconcilers, the history reader and the metric derivations. They are documented
in ``docs/examples/security-operations/specification.md``.
"""

from __future__ import annotations

DOMAIN_NAME = "security_operations"

# Entity types. A control has no lifecycle; the other five do.
THREAT = "secops_threat"
DETECTION = "secops_detection"
INCIDENT = "secops_incident"
VULNERABILITY = "secops_vulnerability"
CONTROL = "secops_control"
CONTROL_TEST = "secops_control_test"
ENTITY_TYPES = (THREAT, DETECTION, INCIDENT, VULNERABILITY, CONTROL, CONTROL_TEST)
LIFECYCLE_TYPES = (THREAT, DETECTION, INCIDENT, VULNERABILITY, CONTROL_TEST)

# Threat (ground truth): it begins at its true onset, then is contained and eradicated
# by the response to its incident. Defenders never read it.
THREAT_STATES = ("pending", "active", "contained", "eradicated")
THREAT_EVENTS = ("onset", "contain", "eradicate")

# Detection (an observation): fired by an alert or found by a hunt, then triaged.
DETECTION_STATES = ("new", "triaging", "confirmed", "dismissed")
DETECTION_FINAL_STATES = frozenset({"confirmed", "dismissed"})
DETECTION_EVENTS = ("assign", "confirm", "dismiss")
DETECTION_SOURCES = ("alert", "hunt")

# Incident: opened by a confirmed detection.
INCIDENT_STATES = ("investigating", "contained", "eradicated", "closed")
INCIDENT_EVENTS = ("contain", "eradicate", "close")

# Vulnerability: discovered by a scan, remediated (fix verified by a rescan) or
# accepted as a risk by an approver.
VULNERABILITY_STATES = ("open", "remediating", "remediated", "risk_accepted")
VULNERABILITY_FINAL_STATES = frozenset({"remediated", "risk_accepted"})
VULNERABILITY_EVENTS = ("start_remediation", "remediate", "accept_risk")
SEVERITIES = ("critical", "high", "medium", "low")

# Control test: a scheduled test of one control, passed or failed.
CONTROL_TEST_STATES = ("scheduled", "passed", "failed")
CONTROL_TEST_EVENTS = ("pass_test", "fail_test")

DISMISSAL_REASONS = ("benign_activity", "duplicate", "insufficient_evidence")
CONTAINMENT_ACTIONS = ("isolate_host", "disable_account", "block_indicator")

# The analysts are one pooled, durable resource: a detection holds one analyst from
# the start of its triage until it is dismissed or its incident is contained.
ANALYST_RESOURCE = "secops_analysts"
