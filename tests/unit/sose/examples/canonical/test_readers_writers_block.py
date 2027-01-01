"""The keyed readers/writers block: policies, restart and embedding (ADR-0025 §3, #1093)."""

from __future__ import annotations

from datetime import datetime

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.canonical.readers_writers_lock import (
    LockPort,
    ReadersWritersBlockConfig,
    admitted,
    readers_writers_block,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.support.behavioral_conformance import assert_restart_equivalent
from tests.support.canonical_block_host import definition_for

TICKS = 10


def _run(policy: str, scenario: str, *, ticks: int = TICKS, **blocks) -> MemoryPersistence:
    persistence = MemoryPersistence()
    job = SimulationJob(
        job_id="rw-host",
        definition=definition_for(),
        persistence=persistence,
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    job.initialize({"scenario": scenario, "count_locks": {"policy": policy}, **blocks})
    for index in range(ticks):
        job.run_tick(trigger_id=f"rw-{index}")
    return persistence


def _all_requests(persistence) -> list[dict]:
    return sorted(
        (
            {**entity.attributes, "state": entity.state, "id": entity.id}
            for entity in persistence.entities()
            if entity.entity_type == "count_locks__rw_request"
        ),
        key=lambda entry: (entry["requested_at"], entry["sequence"]),
    )


def _requests(persistence) -> dict[str, dict]:
    """The latest request of each holder."""
    return {entry["holder"]: entry for entry in _all_requests(persistence)}


def _host(persistence, scenario: str, tick: int):
    from tests.support.canonical_block_host import build_runtime, host_blocks

    config = definition_for().config_model(scenario=scenario, count_locks={"policy": "fifo"})
    _, engine = build_runtime(persistence, config, config.start_at, tick, owner_id="rw-host")
    block = host_blocks(config)["count_locks"]
    return block, block.port(persistence, engine, object(), config.count_locks), config


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value)


def test_reader_preference_starves_a_writer_while_readers_overlap():
    requests = _requests(_run("reader_preference", "reader_stream"))
    last_read = max(
        _at(entry["released_at"]) for holder, entry in requests.items() if holder != "count"
    )
    # Every reader was let in at once; the writer waited until the stream of reads ended.
    assert all(
        entry["granted_at"] == entry["requested_at"]
        for holder, entry in requests.items()
        if holder != "count"
    )
    assert _at(requests["count"]["granted_at"]) >= last_read


def test_writer_preference_holds_new_readers_back_behind_a_waiting_writer():
    requests = _requests(_run("writer_preference", "reader_stream"))
    count = requests["count"]
    assert _at(count["granted_at"]) == _at(requests["pick-1"]["released_at"])
    for holder in ("pick-2", "pick-3"):  # asked while the writer waited or wrote
        assert _at(requests[holder]["requested_at"]) < _at(count["released_at"])
        assert _at(requests[holder]["granted_at"]) >= _at(count["released_at"])


def test_fifo_grants_in_request_order():
    fifo = _requests(_run("fifo", "mixed_queue"))
    order = sorted(fifo, key=lambda holder: fifo[holder]["granted_at"])
    assert order == ["count-a", "pick", "count-b"]
    assert [fifo[holder]["sequence"] for holder in order] == [0, 1, 2]
    writer_first = _requests(_run("writer_preference", "mixed_queue"))
    assert sorted(writer_first, key=lambda holder: writer_first[holder]["granted_at"]) == [
        "count-a",
        "count-b",
        "pick",
    ]


def test_a_holder_reacquires_after_a_release_with_a_new_request():
    persistence = _run("fifo", "reacquire")
    counts = [entry for entry in _all_requests(persistence) if entry["holder"] == "count"]
    assert [entry["acquisition"] for entry in counts] == [0, 1]
    assert counts[0]["id"] != counts[1]["id"]
    assert all(entry["state"] == "released" for entry in counts)
    assert counts[1]["granted_at"] == counts[1]["requested_at"]
    assert _at(counts[1]["granted_at"]) > _at(counts[0]["released_at"])
    # A read held until the host released it kept the writer of its key waiting.
    requests = _requests(persistence)
    assert requests["count-2"]["granted_at"] == requests["pick"]["released_at"]
    assert _at(requests["pick"]["released_at"]) > _at(requests["pick"]["granted_at"])


def test_asking_again_while_active_returns_the_same_request():
    persistence = _run("fifo", "reacquire", ticks=1)
    _block, port, _config = _host(persistence, "reacquire", 1)
    request = port.active("sku2", "pick", "read")
    assert port.read("sku2", "pick") == request
    assert port.active("sku2", "pick", "write") is None
    assert port.active("missing", "pick", "read") is None
    with pytest.raises(ValueError, match="mode must be one of"):
        port._request("append", "sku2", "pick")


def test_restart_equals_a_continuous_run(tmp_path):
    assert_restart_equivalent(
        definition=definition_for(
            count_locks=ReadersWritersBlockConfig(policy="writer_preference"),
            scenario="reader_stream",
        ),
        directory=tmp_path,
        ticks=6,
        restart_at=(2, 4),
    )


def test_a_crash_between_lock_and_request_is_repaired():
    persistence = _run("fifo", "mixed_queue", ticks=1)
    lock = next(
        entity for entity in persistence.entities() if entity.entity_type == "count_locks__rw_lock"
    )
    assert lock.attributes["writer"] is not None
    # Undo the request half of the grant, as a crash after the lock step would leave it.
    request = next(
        entity
        for entity in persistence.entities()
        if entity.entity_type == "count_locks__rw_request"
        and entity.id == lock.attributes["writer"]
    )
    request.state, request.attributes["granted_at"] = "waiting", None
    with persistence.transaction() as uow:
        uow.save_entity(request)
    from tests.support.canonical_block_host import build_runtime, host_blocks

    config = definition_for().config_model(scenario="mixed_queue", count_locks={"policy": "fifo"})
    _, engine = build_runtime(persistence, config, config.start_at, 2, owner_id="rw-host")
    backend = SimPyBackend(origin=config.start_at)
    block = host_blocks(config)["count_locks"]
    block.reconcile(persistence, engine, backend, config.count_locks)
    assert persistence.entity("count_locks__rw_request", request.id).state == "granted"


def test_a_crash_between_request_and_lock_release_is_repaired():
    persistence = _run("fifo", "mixed_queue", ticks=6)
    lock = next(
        entity for entity in persistence.entities() if entity.entity_type == "count_locks__rw_lock"
    )
    released = _requests(persistence)
    assert lock.state == "free" and all(entry["state"] == "released" for entry in released.values())
    writer = next(
        entity.id
        for entity in persistence.entities()
        if entity.entity_type == "count_locks__rw_request"
        and entity.attributes["holder"] == "count-b"
    )
    # Put the lock back as a crash after the request's release would leave it.
    facts = released["count-b"]
    lock.state, lock.attributes["writer"] = "exclusive", writer
    lock.attributes["requests"] = {
        writer: {
            "holder": "count-b",
            "mode": "write",
            "acquisition": 0,
            "sequence": facts["sequence"],
            "requested_at": facts["requested_at"],
        }
    }
    with persistence.transaction() as uow:
        uow.save_entity(lock)
    from tests.support.canonical_block_host import build_runtime, host_blocks

    config = definition_for().config_model(scenario="mixed_queue", count_locks={"policy": "fifo"})
    _, engine = build_runtime(persistence, config, config.start_at, 7, owner_id="rw-host")
    host_blocks(config)["count_locks"].reconcile(persistence, engine, object(), config.count_locks)
    repaired = persistence.entity("count_locks__rw_lock", lock.id)
    assert repaired.state == "free" and repaired.attributes["writer"] is None


class Interrupted(RuntimeError):
    pass


def _snapshot(persistence):
    entities = sorted(
        (
            entity.entity_type,
            entity.id,
            entity.state,
            entity.version,
            repr(sorted(entity.attributes.items())),
        )
        for entity in persistence.entities()
    )
    transitions = [
        (event.entity_id, event.payload["trigger"], event.occurred_at)
        for event in persistence.events()
        if event.name == "entity.state_transition"
    ]
    return entities, transitions


def _crashing_run(scenario: str):
    """Run ``scenario``; a tick that raises ``Interrupted`` is recovered once."""
    persistence = MemoryPersistence()
    job = SimulationJob(
        job_id="rw-host",
        definition=definition_for(),
        persistence=persistence,
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    job.initialize({"scenario": scenario, "count_locks": {"policy": "fifo"}})
    interrupted = 0
    for index in range(TICKS):
        try:
            job.run_trigger(trigger_id=f"rw-{index}")
        except Interrupted:
            interrupted += 1
            job.run_trigger(trigger_id=f"rw-{index}", recover=True)
    return _snapshot(persistence), interrupted


def _crash_after(monkeypatch, step: str, nth: int) -> dict:
    """Raise ``Interrupted`` right after the ``nth`` committed ``step`` of the port."""
    seen = {"count": 0}
    send, request = LockPort._send, LockPort._request

    def hit() -> None:
        seen["count"] += 1
        if seen["count"] == nth:
            raise Interrupted(step)

    def crashing_send(self, entity, event, **payload):
        send(self, entity, event, **payload)
        if event == step:
            hit()

    def crashing_request(self, *args):
        result = request(self, *args)
        if step == "request":
            hit()
        return result

    monkeypatch.setattr(LockPort, "_send", crashing_send)
    monkeypatch.setattr(LockPort, "_request", crashing_request)
    return seen


STEPS = [
    "request",
    "share",
    "exclude",
    "grant",
    "release",
    "withdraw",
    "unshare",
    "unexclude",
    "dequeue",
]


@pytest.mark.parametrize("scenario", ["reacquire", "mixed_queue"])
@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("nth", [1, 2])
def test_a_crash_after_any_step_recovers_to_the_continuous_run(monkeypatch, scenario, step, nth):
    expected, _ = _crashing_run(scenario)
    seen = _crash_after(monkeypatch, step, nth)
    snapshot, interrupted = _crashing_run(scenario)
    assert interrupted == (1 if seen["count"] >= nth else 0)
    assert snapshot == expected


def test_a_retried_release_after_a_crash_after_unshare_is_a_no_op(monkeypatch):
    """The review's case: tick 3 of ``reacquire`` releases ``pick``, then crashes after unshare."""
    expected, _ = _crashing_run("reacquire")
    seen = _crash_after(monkeypatch, "unshare", 1)
    snapshot, interrupted = _crashing_run("reacquire")
    assert seen["count"] >= 1 and interrupted == 1
    assert snapshot == expected


def test_releasing_none_is_a_no_op():
    persistence = _run("fifo", "reacquire", ticks=1)
    _block, port, _config = _host(persistence, "reacquire", 1)
    before = _snapshot(persistence)
    port.release(None)
    assert _snapshot(persistence) == before


def test_the_policy_is_checked():
    with pytest.raises(ValueError, match="policy must be one of"):
        readers_writers_block("locks", "random")


def test_release_is_idempotent_and_unknown_requests_fail():
    persistence = _run("fifo", "reacquire", ticks=5)
    _block, port, _config = _host(persistence, "reacquire", 5)
    request = _requests(persistence)["pick"]["id"]
    before = persistence.entity("count_locks__rw_request", request)
    assert before.state == "released"
    port.release(request)
    assert persistence.entity("count_locks__rw_request", request) == before
    assert not port.granted(request)
    assert port.facts(request)["state"] == "released"
    with pytest.raises(KeyError, match="unknown count_locks__rw_request"):
        port.granted("missing")


def test_a_waiting_request_is_withdrawn_by_release():
    persistence = _run("fifo", "mixed_queue", ticks=1)
    _block, port, _config = _host(persistence, "mixed_queue", 1)
    waiting = port.active("sku1", "pick", "read")
    assert not port.granted(waiting)
    port.release(waiting)
    assert port.facts(waiting)["state"] == "released"
    assert port.active("sku1", "pick", "read") is None


class _Lock:
    def __init__(self, readers=(), writer=None):
        self.attributes = {"readers": list(readers), "writer": writer}


class _Request:
    def __init__(self, mode):
        self.attributes = {"mode": mode}


@pytest.mark.parametrize(
    ("policy", "lock", "modes", "granted"),
    [
        ("fifo", _Lock(writer="w"), ["read"], []),
        ("fifo", _Lock(), [], []),
        ("fifo", _Lock(readers=["r"]), ["write", "read"], []),
        ("fifo", _Lock(readers=["r"]), ["read", "read", "write", "read"], [0, 1]),
        ("reader_preference", _Lock(readers=["r"]), ["write"], []),
        ("reader_preference", _Lock(), ["write", "write"], [0]),
        ("writer_preference", _Lock(readers=["r"]), ["read", "write"], []),
        ("writer_preference", _Lock(readers=["r"]), ["read"], [0]),
    ],
)
def test_admission_by_policy(policy, lock, modes, granted):
    waiting = [_Request(mode) for mode in modes]
    assert admitted(policy, lock, waiting) == [waiting[index] for index in granted]
