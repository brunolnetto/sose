"""Safe read of a `.bpmn` document with the standard library (#915 D1, §5).

One expat pass builds the tree. Any document type declaration is refused before an element
is built, which closes both external entities (XXE) and internal entity expansion. No
network or file access happens. The profile limits of the extension specification §4.2
are enforced here: a document larger than ``MAX_DOCUMENT_BYTES`` is refused before it is
parsed, and one nested deeper than ``MAX_DEPTH`` as soon as the parser reaches that depth,
so nothing downstream ever meets an unbounded tree. While building, QName values are
resolved against the namespaces in scope (``qnames``).

The bytes are decoded here, before expat sees them (#940): the encoding comes from the
byte order mark, the UTF-16 signature of ``<?`` or the declaration, and only the four of
``SUPPORTED_ENCODINGS`` are accepted. expat then receives text, so it never consults the
declaration or a Python codec, and a decoding failure is reported as one, never confused
with a failure of the element handlers.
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
# The encodings expat decodes natively (extension §4.2). Any other declared name, aliases
# such as ``utf8``, ``latin1`` or ``cp1252`` included, is refused before parsing.
SUPPORTED_ENCODINGS = frozenset({"utf-8", "utf-16", "us-ascii", "iso-8859-1"})
_CODECS = {"utf-8": "utf-8", "us-ascii": "ascii", "iso-8859-1": "latin-1"}
# (signature, encoding family, Python codec); the UTF-8 and UTF-16 codecs drop the mark.
_SIGNATURES = (
    (b"\xef\xbb\xbf", "utf-8", "utf-8-sig"),
    (b"\xff\xfe", "utf-16", "utf-16"),
    (b"\xfe\xff", "utf-16", "utf-16"),
    (b"<\x00?\x00", "utf-16", "utf-16-le"),
    (b"\x00<\x00?", "utf-16", "utf-16-be"),
)
_HEAD = 512  # the XML declaration must close within this many leading bytes
_DECLARATION = re.compile(r"\A\s*<\?xml\s")
_DECLARED_ENCODING = re.compile(r"""\bencoding\s*=\s*["']([^"']{0,64})["']""")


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


def _signature(document: bytes) -> tuple[str | None, str]:
    """The encoding family the first bytes fix, if any, and the codec that reads them."""
    for signature, family, codec in _SIGNATURES:
        if document.startswith(signature):
            return family, codec
    return None, "utf-8"


def _codec(family: str | None, codec: str, declared: str | None) -> str:
    """The codec for the whole document; ``_Refused`` for an unsupported declaration."""
    if declared is None:
        return codec
    name = declared.lower()
    if name not in SUPPORTED_ENCODINGS:
        raise _Refused(f"declared encoding {declared!r} is not one of "
                       f"{sorted(SUPPORTED_ENCODINGS)}", PARSING_RULES)
    if (family is None and name == "utf-16") or (family is not None and name != family):
        raise _Refused(f"declared encoding {declared!r} contradicts the document's "
                       f"{family or 'single-byte'} encoding", PARSING_RULES)
    return codec if family is not None else _CODECS[name]


def _without_nul(text: str) -> str:
    # XML forbids U+0000, and expat, given text, would still take a leading ``<`` NUL pair
    # for a UTF-16 signature and switch encoding (#940 review): refuse it before expat.
    if "\x00" in text:
        raise _Refused("the document contains U+0000, which XML forbids (is it in another "
                       "encoding than the one its byte order mark names?)", PARSING_RULES)
    return text


def _declared(head: str) -> str | None:
    """The encoding name the XML declaration in ``head`` declares, or ``None``.

    A declaration that does not close within ``_HEAD`` bytes, or that mentions
    ``encoding`` without a readable name of at most 64 characters, is refused rather
    than read as UTF-8.
    """
    if not _DECLARATION.match(head):
        return None
    end = head.find("?>")
    if end == -1:
        raise _Refused(f"the XML declaration does not close within its first {_HEAD} "
                       f"bytes", PARSING_RULES)
    declaration = head[:end]
    match = _DECLARED_ENCODING.search(declaration)
    if match is None and "encoding" in declaration:
        raise _Refused("the declared encoding cannot be read", PARSING_RULES)
    return match.group(1) if match else None


def _decoded(document: bytes) -> str:
    """``document`` as text, decoded with the only codec its encoding allows."""
    family, codec = _signature(document)
    head = _without_nul(document[:_HEAD].decode(codec, "replace"))
    codec = _codec(family, codec, _declared(head))
    try:
        return _without_nul(document.decode(codec))
    except UnicodeDecodeError as error:
        raise _Refused(f"the document cannot be read as {codec}: {error}",
                       PARSING_RULES) from None


def _parse(document: str) -> tuple[ElementTree.Element, list[Diagnostic]]:
    builder = _Builder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = builder.doctype
    parser.StartNamespaceDeclHandler = builder.namespace
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.tree.data
    # Text input: expat reads it as UTF-8 and ignores the declaration (already checked).
    parser.Parse(document, True)
    return builder.tree.close(), builder.resolver.diagnostics


def read(document: bytes) -> tuple[ElementTree.Element | None, tuple[Diagnostic, ...]]:
    """The root ``bpmn:definitions`` and the reading problems, or ``None`` with the reason."""
    if len(document) > MAX_DOCUMENT_BYTES:
        return None, (invalid("", f"the document is larger than {MAX_DOCUMENT_BYTES} bytes",
                              PROFILE_LIMITS),)
    try:
        root, problems = _parse(_decoded(document))
    except _Refused as refusal:
        return None, (invalid("", refusal.message, refusal.evidence_ref),)
    except expat.ExpatError as error:
        return None, (invalid("", f"not well-formed XML: {error}", PARSING_RULES),)
    if root.tag != qualified(BPMN, "definitions"):
        namespace, local = split(root.tag)
        message = (
            f"root element is {local!r} in namespace {namespace!r}; "
            f"expected 'definitions' in {BPMN!r}"
        )
        return None, (invalid("", message, PARSING_RULES),)
    return root, tuple(problems)
