"""XML namespaces of a BPMN-SOSE profile file."""

from __future__ import annotations

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
SOSE = "https://github.com/brunolnetto/sose/spec/bpmn-ext/v1"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XML = "http://www.w3.org/XML/1998/namespace"
LAYOUT = frozenset({BPMNDI, DC, DI})
# Attribute namespaces that standard BPMN files use and the profile does not interpret.
NEUTRAL_ATTRIBUTES = frozenset({XSI, XML})
TARGET_NAMESPACE_PREFIX = "https://github.com/brunolnetto/sose/collaborations/"


def split(name: str) -> tuple[str, str]:
    """``{namespace}local`` -> ``(namespace, local)``; a bare name has namespace ``""``."""
    if name.startswith("{"):
        namespace, _, local = name[1:].partition("}")
        return namespace, local
    return "", name


def qualified(namespace: str, local: str) -> str:
    return f"{{{namespace}}}{local}"
