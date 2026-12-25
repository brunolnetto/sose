# Open Data Contract Standard (ODCS) v3.2.0 JSON Schema — vendored

`odcs-json-schema-v3.2.0.json` is an unmodified copy of the official ODCS JSON Schema,
published by the Bitol project (a Linux Foundation AI & Data project) under the Apache
License 2.0. `LICENSE` is the project's license file, copied from the same tag.

- Source: https://github.com/bitol-io/open-data-contract-standard
- File: `schema/odcs-json-schema-v3.2.0.json` at tag `v3.2.0`
  (commit `f0bdad95346905d500be5ef4b2c2d9b1d95223b7`)
- SHA-256: `edb41f33ec46e84780e99872ab2bd67f074959d2bf3e9c9fc54e61f8982b0d93`

SOSE uses it only in tests (`tests/unit/sose/export/test_odcs_contracts.py`): every
generated contract (#1031) must validate against it, offline. The test pins the digest
above, so a hand edit fails. To move to a newer ODCS release, vendor that release's
schema next to this one and raise `sose.export.contracts.ODCS_API_VERSION` in the same
change.
