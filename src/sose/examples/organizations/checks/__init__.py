"""The rules of the referential check, one small module per domain or boundary contract (#1078).

A domain or contract declaration (``domains/*.toml``, ``contracts/*.toml``) names
its rules as ``module:function``; each function takes a
:class:`~sose.examples.organization_run.references.Check`. A contract module may
also wire its consumer's configuration to its producer (``[wire]``), or build a
producer's source (``[source]``, such as ``finance``).
"""
