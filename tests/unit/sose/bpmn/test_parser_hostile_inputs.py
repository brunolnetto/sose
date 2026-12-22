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
    # The declaration is UTF-16 text: it is read after the byte order mark and refused
    # before expat or any Python codec sees it (#940).
    document = _example().replace(
        DECLARATION, '<?xml version="1.0" encoding="x-bogus"?>', 1).encode("utf-16")
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "is not one of" in result.diagnostics[0].message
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


# ------------------------------------------------- decoding before expat (#940)


def _declared(encoding: str) -> str:
    return _example().replace(DECLARATION, f'<?xml version="1.0" encoding="{encoding}"?>', 1)


@pytest.mark.parametrize("alias", ["utf8", "latin1", "cp1252", "UTF_8"])
def test_an_encoding_alias_is_refused(alias: str) -> None:
    # Extension §4.2: only the four names expat decodes natively are accepted.
    result = parse_collaboration(_with_encoding(alias))
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "is not one of" in result.diagnostics[0].message


@pytest.mark.parametrize("codec", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_utf16_file_is_read_with_or_without_its_byte_order_mark(codec: str) -> None:
    result = parse_collaboration(_declared("UTF-16").encode(codec))
    assert result.diagnostics == () and result.model is not None


def test_a_utf8_file_with_its_byte_order_mark_is_read() -> None:
    result = parse_collaboration(_example().encode("utf-8-sig"))
    assert result.diagnostics == () and result.model is not None


@pytest.mark.parametrize(("text", "codec"), [
    ("UTF-8", "utf-16"),       # UTF-16 bytes declaring UTF-8
    ("UTF-16", "utf-8-sig"),   # a UTF-8 byte order mark declaring UTF-16
    ("UTF-16", "utf-8"),       # single-byte text declaring UTF-16
], ids=["utf16-says-utf8", "utf8-bom-says-utf16", "ascii-says-utf16"])
def test_a_declaration_contradicting_the_bytes_is_refused(text: str, codec: str) -> None:
    result = parse_collaboration(_declared(text).encode(codec))
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "contradicts" in result.diagnostics[0].message


@pytest.mark.parametrize(("document", "codec"), [
    (_example().encode() + "<!-- \xe9 -->".encode("latin-1"), "utf-8"),
    (_declared("US-ASCII").encode() + "<!-- \xe9 -->".encode("latin-1"), "ascii"),
    (_declared("UTF-16").encode("utf-16") + b"\x00", "utf-16"),
], ids=["bad-utf8", "bad-ascii", "odd-utf16"])
def test_bytes_the_codec_cannot_decode_are_a_diagnostic(document: bytes, codec: str) -> None:
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert result.diagnostics[0].message.startswith(f"the document cannot be read as {codec}")


def test_a_handler_failure_is_not_reported_as_an_encoding_problem(monkeypatch) -> None:
    # Only decoding is caught: a bug in an element handler surfaces as the bug it is.
    from sose.modeling.bpmn import reader

    def broken(self, name, attributes):
        raise ValueError("handler bug")

    monkeypatch.setattr(reader._Builder, "start", broken)
    with pytest.raises(ValueError, match="handler bug"):
        reader.read(_example().encode())


@pytest.mark.parametrize("document", [
    b"\xef\xbb\xbf" + _declared("rot13").encode("utf-16-le"),
    b"\xef\xbb\xbf" + _declared("rot13").encode("utf-16-be"),
    b"\xff\xfe" + _declared("cp1252").encode("utf-32-le"),
    b"\xff\xfe" + _declared("hex").encode("utf-32-le"),
], ids=["utf8-bom-utf16le-body", "utf8-bom-utf16be-body", "utf16-bom-utf32-cp1252",
        "utf16-bom-utf32-hex"])
def test_a_body_in_another_encoding_than_its_mark_is_refused(document: bytes) -> None:
    # Review of #940: expat, given text, would still detect "<" NUL as UTF-16.
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "U+0000" in result.diagnostics[0].message
    assert result.model is None


def test_a_nul_after_the_head_is_refused() -> None:
    document = _example().encode() + b"<!--\x00-->"
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert "U+0000" in result.diagnostics[0].message


@pytest.mark.parametrize(("declaration", "reason"), [
    (f'<?xml version="1.0" encoding="{"u" * 65}"?>', "cannot be read"),
    (f'<?xml version="1.0"{" " * 520} encoding="rot13"?>', "does not close"),
    ('<?xml version="1.0" encoding=rot13?>', "cannot be read"),
], ids=["name-over-64", "declaration-over-512-bytes", "unquoted-name"])
def test_an_unreadable_declared_encoding_is_refused(declaration: str, reason: str) -> None:
    document = _example().replace(DECLARATION, declaration, 1).encode()
    result = parse_collaboration(document)
    assert [d.code for d in result.diagnostics] == [INVALID_BPMN]
    assert reason in result.diagnostics[0].message
