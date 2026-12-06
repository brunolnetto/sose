"""Software delivery reference domain (#735, child of #711).

A change request is reviewed, built by a CI pipeline on a shared runner and
merged; its release is rolled out to production under the production deploy
lock and observed through a bake window. A deployment that fails in production
opens an incident; the on-call responder restores service by a rollback or by a
hotfix change that goes through the same pipeline. See
``docs/examples/software-delivery/specification.md``.
"""
