"""The semantic fingerprint of a profile file (extension specification §4).

Layout (BPMN DI, DC, DI), tool metadata, formatting, namespace prefixes and sibling order
do not count; names, labels, attributes and extension values do.
"""

from __future__ import annotations

import hashlib
import json
from xml.etree import ElementTree

from sose.modeling.bpmn.namespaces import LAYOUT, split

TOOL_ATTRIBUTES = frozenset({"exporter", "exporterVersion"})


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _canonical(element: ElementTree.Element, root: bool) -> list:
    attributes = sorted(
        (name, value) for name, value in element.attrib.items()
        if not (root and name in TOOL_ATTRIBUTES)
    )
    children = sorted(
        (_canonical(child, False) for child in element if split(child.tag)[0] not in LAYOUT),
        key=_encode,
    )
    return [element.tag, attributes, (element.text or "").strip(), children]


def semantic_fingerprint(root: ElementTree.Element) -> str:
    """``sha256:<hex>`` of the canonical form of the tree rooted at ``root``."""
    encoded = _encode(_canonical(root, True)).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
