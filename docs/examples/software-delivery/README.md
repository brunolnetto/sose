# Software delivery Reference

## Status

**Executable reference domain (#735, child of #711).** It is admitted by
`sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog()`,
whose domain set is pinned by the canonical byte-identity baseline (#702).
For the same reason it is not yet in the reference conformance catalog, the
domain organization matrix or the built-in process audit; its process
evidence is `sose.examples.software_delivery.process_audit.process_manifest()`.

The domain supplies the process behind the nine software-delivery Engineering
metrics of the meta_metrics catalog
([metric-catalog-derivation.md](../../architecture/metric-catalog-derivation.md)):
change review, CI builds on shared runners, releases rolled out to production
under a deploy lock and watched through a bake window, failed deployments,
incidents and their recovery by rollback or hotfix.

## Executable slice

- Canonical mode runs the configured changes, each with a scripted path, and no sampling.
- Workload mode (ADR-0012, TRD-0007) runs a seeded population of changes with
  five sampled decision points: review, build, rollout, bake and recovery.
- Three finite resources bind: `ci_runner`, `production_deploy_lock` and
  `on_call_responder`; the process audits at PC5.
- 7 of the 9 metrics are derived from persisted events, `service_availability`
  is a labelled proxy and `error_rate` is not derivable (no request traffic).
- `change_fail_rate` and `release_success_rate` have mechanistic ground truth
  in workload mode (`ground_truth.py`).

See [specification.md](specification.md).
