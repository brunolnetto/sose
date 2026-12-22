"""Where an element sits, for diagnostics about elements without an id (#922).

``located`` walks the tree without recursion and yields each element with the id of its
nearest identified owner and its path, such as ``/definitions/process[2]/task[1]``: local
names, with a 1-based index among same-named siblings. Two id-less elements of one owner
therefore give two distinct diagnostics.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from xml.etree import ElementTree

from sose.modeling.bpmn.namespaces import split


def located(
    root: ElementTree.Element,
    skip: Callable[[ElementTree.Element], bool],
    prune: Callable[[ElementTree.Element], bool],
) -> Iterator[tuple[ElementTree.Element, str, str]]:
    """``(element, owner id, path)``; ``skip`` drops a child's subtree, ``prune`` its children."""
    stack = [(root, root.get("id", ""), f"/{split(root.tag)[1]}")]
    while stack:
        element, owner, path = stack.pop()
        yield element, owner, path
        if prune(element):
            continue
        seen: Counter[str] = Counter()
        for child in element:
            local = split(child.tag)[1]
            seen[local] += 1
            if not skip(child):
                stack.append((child, child.get("id", owner), f"{path}/{local}[{seen[local]}]"))


def where(element: ElementTree.Element, path: str) -> str:
    """`` at <path>`` for an element without an id, else nothing: the id already locates it."""
    return "" if element.get("id") else f" at {path}"
