# Security Operations metric derivations

The eight `security.*` metrics of the
[derivation plan](../../architecture/metric-catalog-derivation.md), as declared in
`src/sose/examples/security_operations/metric_catalog.py` and computed by `metrics.py`
over a half-open window `[start, end)`. An empty population is `undefined`, never 0;
a metric that is not derivable is reported as `not_derivable` with the missing source.

| Metric | Derivability | Evidence | Unit | Formula |
|---|---|---|---|---|
| `security.critical_vulnerability_count` | derivable | observed | count | count(vulnerabilities of severity critical open or remediating at t) |
| `security.mean_time_to_contain` | derivable | observed | hours | mean(incident.contained_at - detection.detected_at) over incidents contained |
| `security.mean_time_to_detect` | derivable | observed | hours | mean(detection.detected_at - threat.onset_at) over incidents opened with a threat |
| `security.mean_time_to_remediate` | derivable | observed | days | mean(remediated_at - discovered_at) over vulnerabilities remediated |
| `security.phishing_failure_rate` | not_derivable | none | ratio | users who failed a phishing simulation / users targeted |
| `security.security_control_compliance` | derivable | observed | ratio | controls whose latest test in the window passed / controls tested in the window |
| `security.security_incident_count` | derivable | observed | count | count(incidents opened) |
| `security.vulnerability_remediation_sla_rate` | derivable | observed | ratio | vulnerabilities remediated at or before sla_due_at / vulnerabilities due, less those accepted as a risk before their due date |

Timestamps:

- critical vulnerability count: snapshot at `t` = window end, from records at or before `t`;
- time to contain: the incident's `contain` transition in the window; it starts at the
  detection, so it includes the wait for an analyst;
- time to detect: incidents opened in the window. `onset_at` is the simulated true
  onset (ground truth); `detected_at` is the creation of the detection that was
  confirmed, so a threat first dismissed is measured to its confirmed detection.
  Incidents with no threat (a benign alert escalated in error) are excluded;
- time to remediate: the vulnerability's `remediate` transition in the window;
- control compliance: each control's latest `pass_test` or `fail_test` in the window;
- incident count: incidents opened (confirmed) in the window;
- SLA rate: vulnerabilities whose `sla_due_at` falls in the window, judged at that
  instant: one still open then counts as missed.

Evidence: every derivable metric reads recorded, simulated facts (`observed`). The
delays, SLA policy, verdicts and outcomes behind them are assumed parameters or
seeded decisions; no value is empirical truth. `security.phishing_failure_rate`
needs a workforce and phishing simulations, which no SOSE domain models yet (#734).

Workload mode ground truth: see the specification, section 12.
