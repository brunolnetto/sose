"""Hostile but well-formed inputs found in review: each is a diagnostic, never an exception (#922)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sose.modeling.bpmn import INVALID_BPMN, UNSUPPORTED_CONSTRUCT, parse_collaboration
from sose.modeling.bpmn.reader import SUPPORTED_ENCODINGS

ROOT = Path(__file__).resolve().parents[4]
EXAMPLE = ROOT / "docs/architecture/bpmn/examples/minimal-collaboration.bpmn"
DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>'
TIMER = ('<bpmn:timerEventDefinition{id}><bpmn:extensionElements>'
         '<sose:timer clock="logical" /></bpmn:extensionElements></bpmn:timerEventDefinition>')


def _example() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def _with_encoding(encoding: str) -> bytes:
    text = _example()
    assert text.startswith(DECLARATION)
    return text.replace(DECLARATION, f'<?xml version="1.0" encoding="{encoding}"?>', 1).encode()


@pytest.mark.parametrize("encoding", ["x-bogus", "rot13", "hex", "idna", "utf-32", "utf8 "])
def test_an_encoding_expat_does_not_decode_itself_is_refused(encoding: str) -> None:
    result = parse_collaboration(_with_encoding(encoding))
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "encoding" in result.diagnostics[0].message
    assert result.model is None


@pytest.mark.parametrize("encoding", sorted(SUPPORTED_ENCODINGS - {"utf-16"}))
def test_the_encodings_expat_decodes_itself_are_read(encoding: str) -> None:
    result = parse_collaboration(_with_encoding(encoding.upper()))
    assert result.diagnostics == () and result.model is not None


def test_a_utf16_file_hiding_a_codec_encoding_is_still_a_diagnostic() -> None:
    # The declaration is UTF-16 text, so the byte pre-check cannot see it; expat then
    # asks a Python codec, whose failure must still come back as a diagnostic.
    document = _example().replace(
        DECLARATION, '<?xml version="1.0" encoding="x-bogus"?>', 1).encode("utf-16")
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert result.model is None


@pytest.mark.parametrize("host", [
    '<bpmn:task id="T_timed" name="Timed">{timer}</bpmn:task>',
    '<bpmn:task name="Timed">{timer}</bpmn:task>',
    '<bpmn:subProcess>{timer}</bpmn:subProcess>',
], ids=["task-with-id", "task-without-id", "subprocess-without-id"])
@pytest.mark.parametrize("timer_id", ["", ' id="TED_9"'], ids=["timer-without-id", "timer-id"])
def test_a_timer_outside_a_catch_event_is_unsupported_not_an_exception(
    host: str, timer_id: str
) -> None:
    element = host.format(timer=TIMER.format(id=timer_id))
    anchor = '<bpmn:task id="T_pick" name="Pick and pack" />'
    document = _example().replace(anchor, anchor + element, 1).encode()
    result = parse_collaboration(document)
    assert UNSUPPORTED_CONSTRUCT in {d.code for d in result.diagnostics}
    assert any("timerEventDefinition" in d.message and "startEvent" in d.message
               for d in result.diagnostics)
    assert result.model is None and result.fingerprint is not None


def test_a_catch_event_timer_without_its_own_id_falls_back_to_the_event() -> None:
    document = _example().replace('<bpmn:timerEventDefinition id="TED_wait">',
                                  "<bpmn:timerEventDefinition>", 1).encode()
    result = parse_collaboration(document)
    assert result.diagnostics == ()
    (timer,) = result.model.timers
    assert timer.element_id == timer.event_id
