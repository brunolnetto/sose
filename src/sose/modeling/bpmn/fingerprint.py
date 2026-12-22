"""The semantic fingerprint of a profile file (extension specification §4).

Only elements of the BPMN model and SOSE namespaces count, and of their attributes only the
unqualified ones, the SOSE ones and ``xsi:type``: layout (BPMN DI, DC, DI), vendor and tool
content, formatting, namespace prefixes and sibling order do not. Names, labels, ids,
attributes and extension values do. QName values arrive already resolved by the reader.

The canonical form is built bottom-up without recursion: each element's JSON text is
written once, from its children's texts sorted as strings, and is byte for byte what
``json.dumps(form, ensure_ascii=False, separators=(",", ":"))`` writes for the nested form
``[name, attributes, text, children]`` of §4 step 5.
"""

from __future__ import annotations

import hashlib
import json
from xml.etree import ElementTree

from sose.modeling.bpmn.namespaces import BPMN, SOSE, split
from sose.modeling.bpmn.qnames import XSI_TYPE

MODEL_NAMESPACES = frozenset({BPMN, SOSE})
TOOL_ATTRIBUTES = frozenset({"exporter", "exporterVersion"})


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _counts(name: str, root: bool) -> bool:
    namespace = split(name)[0]
    if namespace:
        return namespace == SOSE or name == XSI_TYPE
    return not (root and name in TOOL_ATTRIBUTES)


def _kept(element: ElementTree.Element) -> list[ElementTree.Element]:
    return [child for child in element if split(child.tag)[0] in MODEL_NAMESPACES]


def _head(element: ElementTree.Element, root: bool) -> str:
    attributes = sorted((n, v) for n, v in element.attrib.items() if _counts(n, root))
    text = ((element.text or "") + "".join(child.tail or "" for child in element)).strip()
    return f"{_encode(element.tag)},{_encode(attributes)},{_encode(text)}"


def canonical_json(root: ElementTree.Element) -> str:
    """The canonical form of §4 step 5 as the JSON text of step 6."""
    written: dict[ElementTree.Element, str] = {}
    stack = [(root, False)]
    while stack:
        element, children_written = stack.pop()
        if not children_written:
            stack.append((element, True))
            stack.extend((child, False) for child in _kept(element))
            continue
        children = ",".join(sorted(written.pop(child) for child in _kept(element)))
        written[element] = f"[{_head(element, element is root)},[{children}]]"
    return written[root]


def semantic_fingerprint(root: ElementTree.Element) -> str:
    """``sha256:<hex>`` of the canonical form of the tree rooted at ``root``."""
    return "sha256:" + hashlib.sha256(canonical_json(root).encode("utf-8")).hexdigest()
