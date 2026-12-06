# Workforce and Recruiting Reference

## Status

**Reference implementation.**

`workforce_recruiting` (#734, child of #711) fills one job opening from a stream of
candidates and follows the hire through employment to exit: requisition,
screening, interviews, offers, hire, onboarding, absence, role change, notice and
exit. Recruiters and interviewers are finite resources; an unanswered offer
expires by durable schedule.

The domain is admitted by `sose.examples.catalog.metric_domain_catalog()`, not
by `builtin_catalog`, whose domain list the #702 byte-identity baseline pins.

It supports the twelve `hr.*` metrics of the catalog plan (#704): nine are
derived (eight exact, absenteeism as a labelled proxy) and three are reported as
not derivable (cost per hire, revenue per employee, employee engagement). An
opt-in workload mode samples screening, attendance and offer decisions with
ground-truth-eligible weights.

See [specification.md](specification.md).
