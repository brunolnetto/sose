"""#735: durable helpers of the Software delivery domain."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.examples.software_delivery import entities as e
from sose.examples.software_delivery.config import ORIGIN
from sose.examples.software_delivery.foundation import (
    build_runtime,
    create,
    planned,
    require,
    save_once,
    schedule_once,
)
from sose.examples.software_delivery.identity import PIPELINE_RUN
from sose.persistence.memory import MemoryPersistence


def test_a_missing_record_is_an_error():
    with pytest.raises(RuntimeError, match="was not persisted"):
        require(MemoryPersistence(), PIPELINE_RUN, "nothing")


def test_an_outcome_already_due_is_dispatched_now_and_a_later_one_is_scheduled_once():
    store = MemoryPersistence()
    _, engine = build_runtime(store, owner_id="helpers", now=ORIGIN)
    run = save_once(store, engine, create(engine, e.DeliveryPipelineRun, ("c", 0), "running",
                                          {"flow_id": "f"}))
    schedule_once(engine, run, "succeed", ORIGIN + timedelta(minutes=30))
    schedule_once(engine, run, "succeed", ORIGIN + timedelta(minutes=30))
    assert planned(engine, run, "succeed", "fail") and not planned(engine, run, "fail")
    assert len(engine.scheduler.pending()) == 1
    schedule_once(engine, run, "fail", ORIGIN)
    assert require(store, PIPELINE_RUN, run.id).state == "failed"
