"""Safe read of a `.bpmn` document with the standard library (#915 D1, §5).

One expat pass builds the tree. Any document type declaration is refused before an element
is built, which closes both external entities (XXE) and internal entity expansion. No
network or file access happens. The profile limits of the extension specification §4.2
are enforced here: a document larger than ``MAX_DOCUMENT_BYTES`` is refused before it is
parsed, and one nested deeper than ``MAX_DEPTH`` as soon as the parser reaches that depth,
so nothing downstream ever meets an unbounded tree. While building, QName values are
resolved against the namespaces in scope (``qnames``).
"""

from __future__ import annotations

import re
from xml.etree import ElementTree
from xml.parsers import expat

from sose.modeling.bpmn.diagnostics import PARSING_RULES, PROFILE_LIMITS, Diagnostic, invalid
from sose.modeling.bpmn.namespaces import BPMN, XML, qualified, split
from sose.modeling.bpmn.qnames import QNameResolver

MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_DEPTH = 64
# Encodings expat decodes itself. Any other declared encoding would be handed to a
# Python codec (``rot13``, ``hex``, an unknown name), so it is refused before parsing.
SUPPORTED_ENCODINGS = frozenset({"utf-8", "utf-16", "us-ascii", "iso-8859-1"})
_DECLARED_ENCODING = re.compile(
    rb"""\A(?:\xef\xbb\xbf)?\s*<\?xml\s[^>]*?\bencoding\s*=\s*["']([^"']{0,64})["']""")


class _Refused(Exception):
    def __init__(self, message: str, evidence_ref: str) -> None:
        super().__init__(message)
        self.message = message
        self.evidence_ref = evidence_ref


def _clark(name: str) -> str:
    """expat writes ``uri}local`` with the separator below; ElementTree's form is Clark."""
    return f"{{{name}" if "}" in name else name


class _Builder:
    """expat handlers that build an ElementTree and track the namespaces in scope."""

    def __init__(self) -> None:
        self.tree = ElementTree.TreeBuilder()
        self.resolver: QNameResolver | None = None
        self._scopes: list[dict[str, str]] = [{"xml": XML}]
        self._owners = [""]
        self._pending: dict[str, str] = {}

    def doctype(self, *_args: object) -> None:
        raise _Refused("DOCTYPE declarations are refused: no DTD, no entities", PARSING_RULES)

    def namespace(self, prefix: str | None, uri: str | None) -> None:
        self._pending[prefix or ""] = uri or ""

    def start(self, name: str, attributes: dict[str, str]) -> None:
        if len(self._scopes) > MAX_DEPTH:
            raise _Refused(f"elements are nested deeper than {MAX_DEPTH} levels",
                           PROFILE_LIMITS)
        scope = {**self._scopes[-1], **self._pending}
        self._pending = {}
        tag = _clark(name)
        attrib = {_clark(key): value for key, value in attributes.items()}
        if self.resolver is None:
            self.resolver = QNameResolver(attrib.get("targetNamespace", ""))
        owner = attrib.get("id", self._owners[-1])
        self._scopes.append(scope)
        self._owners.append(owner)
        self.tree.start(tag, self.resolver.attributes(tag, attrib, scope, owner))

    def end(self, name: str) -> None:
        element = self.tree.end(_clark(name))
        element.text = self.resolver.text(
            element.tag, element.text, self._scopes.pop(), self._owners.pop())


def _parse(document: bytes) -> tuple[ElementTree.Element, list[Diagnostic]]:
    builder = _Builder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = builder.doctype
    parser.StartNamespaceDeclHandler = builder.namespace
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.tree.data
    parser.Parse(document, True)
    return builder.tree.close(), builder.resolver.diagnostics


def read(document: bytes) -> tuple[ElementTree.Element | None, tuple[Diagnostic, ...]]:
    """The root ``bpmn:definitions`` and the reading problems, or ``None`` with the reason."""
    if len(document) > MAX_DOCUMENT_BYTES:
        return None, (invalid("", f"the document is larger than {MAX_DOCUMENT_BYTES} bytes",
                              PROFILE_LIMITS),)
    refused = _unsupported_encoding(document)
    if refused is not None:
        return None, (refused,)
    try:
        root, problems = _parse(document)
    except _Refused as refusal:
        return None, (invalid("", refusal.message, refusal.evidence_ref),)
    except expat.ExpatError as error:
        return None, (invalid("", f"not well-formed XML: {error}", PARSING_RULES),)
    except (LookupError, UnicodeError, ValueError) as error:
        # A declaration the pre-check could not see (for example inside UTF-16 text)
        # still reaches a Python codec; its failure is the file's, never ours.
        return None, (invalid("", f"the declared encoding cannot be read: {error}",
                              PARSING_RULES),)
    if root.tag != qualified(BPMN, "definitions"):
        namespace, local = split(root.tag)
        message = (
            f"root element is {local!r} in namespace {namespace!r}; "
            f"expected 'definitions' in {BPMN!r}"
        )
        return None, (invalid("", message, PARSING_RULES),)
    return root, tuple(problems)


def _unsupported_encoding(document: bytes) -> Diagnostic | None:
    match = _DECLARED_ENCODING.match(document[:512])
    if match is None:
        return None
    declared = match.group(1).decode("ascii", "replace")
    if declared.lower() in SUPPORTED_ENCODINGS:
        return None
    return invalid("", f"declared encoding {declared!r} is not one of "
                       f"{sorted(SUPPORTED_ENCODINGS)}", PARSING_RULES)
