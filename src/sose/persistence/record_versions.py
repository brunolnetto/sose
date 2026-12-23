"""Codec and auxiliary-table versions of the record-oriented adapters (#993).

Each record store keeps one small version table, ``<namespace>_record_version``
(``sose_record_version`` for DuckDB and DuckLake), with one row per versioned
component: ``codec`` for the record payload codec, and one row per auxiliary
table group. A store's schema version covers the layout of its metadata and
record tables. These rows cover what the schema version does not.

Opening a store reads every row before writing any. A component newer than this
release supports, or one this release does not know, is refused. A missing row
is stamped with the current version: every store that predates the version table
was written with these formats (records that are not owner-qualified are refused
by ``records_to_state`` when the store is read).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .codec import CODEC_VERSION

CODEC_COMPONENT = "codec"

# One entry per auxiliary table group. Bump an entry when that group's table
# format changes, and add a migration from the previous version.
AUXILIARY_TABLE_VERSIONS: Mapping[str, int] = {
    # <namespace>_writer_scope (SQLite incremental, PostgreSQL; #637)
    "writer_scope": 1,
    # <namespace>_recovery_owner (SQLite incremental, PostgreSQL; #637)
    "recovery_owner": 1,
    # <namespace>_resource_pool, _resource_booking, _resource_outage, _resource_event
    "resource_ledger": 1,
    # <namespace>_resource_intent_wait, _resource_intent_link, _resource_org_position
    "resource_intents": 1,
    # domain_entity, domain_mutation (SQLite) and <namespace>_entity, _mutation
    # (PostgreSQL) of the domain warehouses, versioned in domain_version and
    # <namespace>_version
    "domain_store": 1,
}

KNOWN_VERSIONS: Mapping[str, int] = {CODEC_COMPONENT: CODEC_VERSION, **AUXILIARY_TABLE_VERSIONS}


def expected_versions(*auxiliary: str) -> dict[str, int]:
    """The rows a store opened with ``auxiliary`` table groups must hold."""
    return {
        CODEC_COMPONENT: CODEC_VERSION,
        **{name: AUXILIARY_TABLE_VERSIONS[name] for name in auxiliary},
    }


def missing_versions(
    adapter: str,
    stored: Iterable[tuple[object, object]],
    expected: Mapping[str, int],
) -> list[tuple[str, int]]:
    """Refuse newer or unknown components; return the rows still to stamp."""
    recorded = {str(name): int(version) for name, version in stored}
    for name, version in sorted(recorded.items()):
        supported = KNOWN_VERSIONS.get(name)
        if supported is None:
            raise RuntimeError(f"unknown {adapter} versioned component: {name} (version {version})")
        if version > supported:
            raise RuntimeError(
                f"{adapter} {name} version is newer than this runtime: "
                f"store={version}, runtime={supported}"
            )
    return [(name, version) for name, version in expected.items() if name not in recorded]


# The JSONL journal has no tables: each line carries its versions.
# 2 adds ``codec_version`` to every line (#993). A journal may mix 1 and 2 lines:
# a schema 1 line was written with codec 2, the only codec record stores have used.
JOURNAL_SCHEMA_VERSION = 2
_CODEC_VERSION_OF_SCHEMA_1 = 2


def check_journal_entry(entry: dict) -> None:
    """Refuse a JSONL journal line from a newer or unknown schema, or with a newer codec."""
    schema_version = int(entry.get("schema_version", -1))
    if schema_version == 1:
        return
    if schema_version != JOURNAL_SCHEMA_VERSION:
        raise RuntimeError(
            f"unsupported JSONLJournalPersistence schema version: {entry.get('schema_version')}"
        )
    codec_version = entry.get("codec_version")
    if not isinstance(codec_version, int) or not (
        _CODEC_VERSION_OF_SCHEMA_1 <= codec_version <= CODEC_VERSION
    ):
        raise RuntimeError(
            f"unsupported JSONLJournalPersistence codec version: {entry.get('codec_version')}"
        )
