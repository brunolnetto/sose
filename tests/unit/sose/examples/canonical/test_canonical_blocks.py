"""Canonical blocks: names, collisions and a host that embeds them (ADR-0025 §1, #1093)."""

from __future__ import annotations

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.identity import deterministic_id
from sose.examples.canonical import (
    dining_philosophers,
    job_shop,
    producer_consumer,
    sleeping_barber,
)
from sose.examples.canonical.blocks import LEGACY_NAMES, Namespace, check_collisions, host_blocks
from sose.examples.canonical.readers_writers_lock import readers_writers_block
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job, write_bindings
from tests.support.canonical_block_host import HOST_TYPE, HostConfig, definition_for

FACTORIES = (
    producer_consumer.producer_consumer_block,
    sleeping_barber.sleeping_barber_block,
    dining_philosophers.dining_philosophers_block,
    job_shop.job_shop_block,
    readers_writers_block,
)


def test_the_standalone_namespace_keeps_the_legacy_literals():
    legacy = Namespace(None)
    assert legacy.name("actions") == "__canonical_actions__"
    assert legacy.name("case") == "canonical_case"
    assert legacy.name("fork-3") == "fork-3"
    assert legacy.key("job_shop") == ("canonical", "job_shop")
    assert legacy.action_item("job_shop", 4) == "job_shop:tick:4"
    block = producer_consumer.producer_consumer_block(None)
    assert block.stream_scope == ("canonical", "producer_consumer")
    assert block.case_id == deterministic_id(
        "entity", "canonical_case", "canonical", "producer_consumer"
    )


def test_an_embedded_namespace_prefixes_every_name():
    embedded = Namespace("inbound")
    assert embedded.name("buffer") == "inbound__buffer"
    assert embedded.name("actions") == "inbound__actions"
    assert embedded.key("producer_consumer") == ("inbound", "producer_consumer")
    assert embedded.action_item("producer_consumer", 2) == "inbound__producer_consumer:tick:2"
    assert producer_consumer.producer_consumer_block("inbound").stream_scope == (
        "inbound",
        "producer_consumer",
    )


@pytest.mark.parametrize("prefix", ["Inbound", "in__bound", "_inbound", "1inbound", "inbound_", ""])
def test_a_prefix_starts_with_a_letter_and_holds_no_double_underscore(prefix):
    with pytest.raises(ValueError, match="block prefix"):
        Namespace(prefix)


@pytest.mark.parametrize("factory", FACTORIES)
def test_no_embedded_name_equals_a_legacy_one(factory):
    block = factory("inbound_2")
    config = block.config_model()
    names = set(block.names(config))
    assert all(name.startswith("inbound_2__") for name in names)
    assert names.isdisjoint(LEGACY_NAMES.values())
    assert names.isdisjoint(factory(None).names(config))


def test_two_canonicals_and_one_canonical_twice_never_collide():
    config = HostConfig(count_locks={"policy": "fifo"}, inbound={}, outbound={})
    blocks = check_collisions({HOST_TYPE}, config)
    assert list(blocks) == ["count_locks", "inbound", "outbound"]
    names = [set(block.names(getattr(config, field))) for field, block in blocks.items()]
    assert all(
        left.isdisjoint(right) for index, left in enumerate(names) for right in names[index + 1 :]
    )


def test_a_collision_with_a_host_name_names_the_field():
    config = HostConfig(inbound={})
    with pytest.raises(
        ValueError, match="block field 'inbound': name 'inbound__buffer' collides with the host"
    ):
        check_collisions({"inbound__buffer"}, config)


def test_an_unset_block_is_not_a_block():
    assert host_blocks(HostConfig()) == {}


def test_a_host_runs_its_blocks_end_to_end_and_exports_them(tmp_path):
    persistence = MemoryPersistence()
    job = SimulationJob(
        job_id="block-host",
        definition=definition_for(),
        persistence=persistence,
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    job.initialize(
        {"count_locks": {"policy": "writer_preference"}, "inbound": {"capacity": 3}, "outbound": {}}
    )
    for index in range(4):
        job.run_tick(trigger_id=f"host-{index}")

    definitions = {entry.name: entry for entry in persistence.store_definitions()}
    assert definitions["inbound__buffer"].capacity == 3
    assert definitions["outbound__buffer"].capacity == 2
    taken = {result.store_name for result in persistence.store_get_results()}
    assert taken == {"inbound__buffer", "outbound__buffer"}
    assert {entity.entity_type for entity in persistence.entities()} == {
        HOST_TYPE,
        "count_locks__case",
        "count_locks__rw_lock",
        "count_locks__rw_request",
        "inbound__case",
        "outbound__case",
    }
    assert not any(entity.entity_type == "canonical_case" for entity in persistence.entities())

    result = export_job(job, tmp_path / "export")
    datasets = {entry.schema.name for entry in result.manifest.datasets}
    assert {
        "entity.count_locks__rw_request",
        "entity.count_locks__rw_lock",
        "state_entry.count_locks__rw_request",
    } <= datasets
    write_bindings(result.path, tmp_path / "bindings.json", job.definition.export_attributes)
    assert (tmp_path / "bindings.json").exists()
