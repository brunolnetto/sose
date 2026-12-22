"""Resolve QName-valued attributes and text against the namespaces in scope (§4 step 4).

The reader calls this while it builds the tree, so that every later check and the semantic
fingerprint see resolved values and no namespace prefix ever counts:

- ``xsi:type`` is an XML Schema QName and becomes ``{uri}local``; an unprefixed value takes
  the default namespace, if one is declared;
- a reference (``REFERENCE_ATTRIBUTES``, any other unqualified BPMN ``*Ref`` attribute,
  DI ``bpmnElement`` and the text of ``REFERENCE_ELEMENTS``) whose prefix is bound to the
  file's ``targetNamespace`` or to the BPMN model namespace becomes the bare id; one bound
  elsewhere becomes ``{uri}local``.

An unbound prefix, or a reference that must name an id but points outside the file, is
``INVALID_BPMN``; the value is then kept as written.
"""

from __future__ import annotations

from collections.abc import Mapping

from sose.modeling.bpmn.diagnostics import PROFILE_RULES, Diagnostic, invalid
from sose.modeling.bpmn.namespaces import BPMN, BPMNDI, XSI, qualified, split

XSI_TYPE = qualified(XSI, "type")
# References that must name an element of this file by its id.
REFERENCE_ATTRIBUTES = frozenset({
    "sourceRef", "targetRef", "processRef", "dataObjectRef", "dataStoreRef",
    "messageRef", "attachedToRef", "default", "calledElement",
})
DI_REFERENCE_ATTRIBUTES = frozenset({"bpmnElement"})
REFERENCE_ELEMENTS = frozenset({"incoming", "outgoing", "flowNodeRef", "sourceRef",
                                "targetRef"})


class QNameResolver:
    """Resolves the values of one document and collects the problems it finds."""

    def __init__(self, target_namespace: str) -> None:
        self._own = frozenset({target_namespace, BPMN}) - {""}
        self.diagnostics: list[Diagnostic] = []

    def attributes(
        self, tag: str, attributes: dict[str, str], scope: Mapping[str, str], owner: str
    ) -> dict[str, str]:
        namespace = split(tag)[0]
        for name, value in attributes.items():
            if name == XSI_TYPE:
                attributes[name] = self._schema_qname(value, scope, owner)
            elif namespace == BPMN and (name in REFERENCE_ATTRIBUTES or name.endswith("Ref")):
                attributes[name] = self._reference(
                    name, value, scope, owner, name in REFERENCE_ATTRIBUTES)
            elif namespace == BPMNDI and name in DI_REFERENCE_ATTRIBUTES:
                attributes[name] = self._reference(name, value, scope, owner, True)
        return attributes

    def text(self, tag: str, text: str | None, scope: Mapping[str, str], owner: str) -> str | None:
        namespace, local = split(tag)
        if namespace != BPMN or local not in REFERENCE_ELEMENTS or text is None:
            return text
        return self._reference(local, text.strip(), scope, owner, True)

    def _schema_qname(self, value: str, scope: Mapping[str, str], owner: str) -> str:
        prefix, colon, local = value.partition(":")
        if not colon:
            default = scope.get("", "")
            return f"{{{default}}}{value}" if default else value
        uri = scope.get(prefix)
        if uri is None:
            return self._unbound("xsi:type", value, prefix, owner)
        return f"{{{uri}}}{local}"

    def _reference(
        self, what: str, value: str, scope: Mapping[str, str], owner: str, internal: bool
    ) -> str:
        prefix, colon, local = value.partition(":")
        if not colon:
            return value
        uri = scope.get(prefix)
        if uri is None:
            return self._unbound(what, value, prefix, owner)
        if uri in self._own:
            return local
        if internal:
            self.diagnostics.append(invalid(
                owner, f"{what}={value!r} points into namespace {uri!r}, outside this file; "
                       "it must name an id of this file", PROFILE_RULES))
            return value
        return f"{{{uri}}}{local}"

    def _unbound(self, what: str, value: str, prefix: str, owner: str) -> str:
        self.diagnostics.append(invalid(
            owner, f"{what}={value!r} uses the prefix {prefix!r}, which is not bound",
            PROFILE_RULES))
        return value
