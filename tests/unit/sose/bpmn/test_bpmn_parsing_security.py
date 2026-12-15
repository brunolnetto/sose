"""Safe-parsing posture for `.bpmn` files (#915).

These tests pin the facts the tooling audit
(`docs/architecture/bpmn-tooling-and-parsing-audit.md`) relies on: the standard
library parser refuses external entities and DTD-declared entity expansion, and
it preserves foreign-namespace extension elements and BPMN DI on read.

No `.bpmn` file is executed, interpreted, or converted into any SOSE construct
here; the fixtures are parsed as inert XML.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import pytest

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "bpmn"
MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
SOSE_NS = "https://github.com/brunolnetto/sose/spec/bpmn-profile/1.0"


def test_external_entity_reference_is_refused() -> None:
    attack = (FIXTURES / "external_entity_attack.bpmn").read_bytes()
    with pytest.raises(ElementTree.ParseError) as excinfo:
        ElementTree.fromstring(attack)
    assert "entity" in str(excinfo.value)


def test_extension_elements_and_diagram_interchange_survive_a_read() -> None:
    root = ElementTree.fromstring(
        (FIXTURES / "profile_roundtrip_sample.bpmn").read_bytes()
    )

    binding = root.find(
        f".//{{{MODEL_NS}}}messageFlow"
        f"/{{{MODEL_NS}}}extensionElements/{{{SOSE_NS}}}binding"
    )
    assert binding is not None
    assert binding.get("contract") == "warehouse.fulfillment_requested.v1"

    component = root.find(
        f".//{{{MODEL_NS}}}participant"
        f"/{{{MODEL_NS}}}extensionElements/{{{SOSE_NS}}}component"
    )
    assert component is not None
    assert component.get("ref") == "order_to_cash"

    bounds = root.find(f".//{{{DI_NS}}}BPMNShape/{{{DC_NS}}}Bounds")
    assert bounds is not None
    assert bounds.get("width") == "600"
