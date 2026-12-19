"""Safe read of a `.bpmn` document with the standard library (#915 D1, §5).

Any document type declaration is refused before the tree is built. That closes both
external entities (XXE) and internal entity expansion, and is stricter than the parser's
own defaults, which already refuse external entities. No network or file access happens.
"""

from __future__ import annotations

from xml.etree import ElementTree
from xml.parsers import expat

from sose.modeling.bpmn.diagnostics import PARSING_RULES, Diagnostic, invalid
from sose.modeling.bpmn.namespaces import BPMN, qualified, split


class _DoctypeRefused(Exception):
    pass


def _refuse_doctype(*_args: object) -> None:
    raise _DoctypeRefused


def _screen(document: bytes) -> str | None:
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _refuse_doctype
    try:
        parser.Parse(document, True)
    except _DoctypeRefused:
        return "DOCTYPE declarations are refused: no DTD, no entities"
    except expat.ExpatError as error:
        return f"not well-formed XML: {error}"
    return None


def read(document: bytes) -> tuple[ElementTree.Element | None, tuple[Diagnostic, ...]]:
    """The root ``bpmn:definitions`` element, or ``None`` with the reason."""
    refusal = _screen(document)
    if refusal is not None:
        return None, (invalid("", refusal, PARSING_RULES),)
    root = ElementTree.fromstring(document)
    if root.tag != qualified(BPMN, "definitions"):
        namespace, local = split(root.tag)
        message = (
            f"root element is {local!r} in namespace {namespace!r}; "
            f"expected 'definitions' in {BPMN!r}"
        )
        return None, (invalid("", message, PARSING_RULES),)
    return root, ()
