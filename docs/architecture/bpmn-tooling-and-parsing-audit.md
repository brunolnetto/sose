# BPMN 2.0.2 tooling, schema and safe-parsing audit (#915)

- **Status:** Decision note; D1–D3 decided by the maintainer on 2026-12-19 (see §6).
- **Date:** 2026-12-14
- **Umbrella:** #911 / #912. Blocks #918 (extension namespace) and #922 (profile parser).
- **Scope:** how SOSE reads, validates and preserves `.bpmn` files. No `.bpmn` is ever
  executed, interpreted at runtime, or turned into a handler, capability, entity or
  StateChart. Nothing here changes `pyproject.toml`.

## 1. Starting evidence

`pyproject.toml` declares no XML dependency (`python-statemachine`, `pydantic`, `PyYAML`);
optional extras exist for storage engines and `attestation`. There is no BPMN code in the
repository. So the question is open: stdlib only, or a new dependency, and where it lives.

A decisive constraint narrows it: the conformance validator (#914/#922/#923) only **reads**
`.bpmn` files. SOSE never writes them — the diagrams are authored in a BPMN modeller and
committed. A read-only consumer does not need a serialiser that preserves prefixes, and
does not need to round-trip.

## 2. Candidate matrix

Measured on the fixture `tests/fixtures/bpmn/profile_roundtrip_sample.bpmn` (collaboration
with two participants, one message flow, `sose:*` extension elements on collaboration,
participant and message flow, and a `bpmndi:` diagram with `dc:Bounds` and `di:waypoint`).

| Library | License | New dep | XXE / DTD | Keeps foreign-namespace extensions on read | Keeps DI on read | Re-serialisation | XSD validation |
|---|---|---|---|---|---|---|---|
| `xml.etree.ElementTree` (stdlib) | PSF (bundled) | no | external entities and undefined entities **rejected** by the parser (`ParseError`) | yes | yes | lossy: `bpmn:`/`sose:` prefixes rewritten to `ns0:`…, so output is not diff-stable against the authored file | none |
| `defusedxml` | PSF-style | yes (pure-Python, ~25 KB) | **EntitiesForbidden** raised for any entity, internal or external | yes | yes | same as stdlib (same serialiser) | none |
| `lxml` | BSD-3 (libxml2: MIT) | yes (compiled; wheels for CPython 3.12–3.14) | safe only when hardened explicitly: `XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False)` | yes | yes | prefix- and structure-preserving; byte-identical across repeated serialisations of the same tree | yes, `XMLSchema`, ~0.00 s on the fixture |
| `xmlschema` | MIT | yes (pure-Python, pulls `elementpath`) | DTD not processed; uses stdlib/`defusedxml` parsing underneath | yes | yes | not a serialiser for this purpose | yes, ~0.06–0.11 s on the fixture (schema build dominates) |

Evidence (PoC run 2026-12-14, macOS, CPython 3.13, `lxml` 6.2.1, `defusedxml` 0.7.1,
`xmlschema` 4.2.0):

```
stdlib ET:            raised ParseError      reference to external entity in attribute
defusedxml:           raised EntitiesForbidden (name='xxe', system_id='file:///etc/passwd')
lxml default:         raised XMLSyntaxError  Entity 'xxe' not defined
lxml hardened:        raised XMLSyntaxError  Attribute references external entity 'xxe'
stdlib ET round-trip: sose ext kept=True  DI kept=True  'bpmn:' prefix kept=False
lxml round-trip:      sose ext kept=True  DI kept=True  'bpmn:' prefix kept=True
lxml determinism:     3 serialisations -> 1 distinct sha256
```

`lxml` without hardening resolves entities and may load DTDs; the one-line `XMLParser`
configuration above is therefore mandatory wherever `lxml` is used, and must be covered by
a test, not by convention.

## 3. Independent-tool round-trip

Round-tripped the same fixture through **`bpmn-moddle` 10.4.0** — the XML read/write layer
used by bpmn.io / Camunda Modeler, so this exercises exactly what a modeller would do to a
file a human opens and saves.

- `warnings: []` (no unknown-element warnings for the `sose:` namespace).
- `sose:profile`, `sose:component` and `sose:binding` preserved, attributes intact.
- `bpmndi:BPMNShape`, `dc:Bounds`, `bpmndi:BPMNEdge`, `di:waypoint` preserved.
- Diff against the authored file: whitespace and self-closing-tag spacing only; no
  element, attribute, namespace declaration or ordering change. The whole diff, with the
  repeated self-closing-tag hunks elided:

```diff
--- tests/fixtures/bpmn/profile_roundtrip_sample.bpmn
+++ bpmn-moddle-10.4.0-output.bpmn
@@ -1,45 +1,40 @@
 <?xml version="1.0" encoding="UTF-8"?>
-<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
-  xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
-  xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
-  xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
-  xmlns:sose="https://github.com/brunolnetto/sose/spec/bpmn-profile/1.0"
-  id="Definitions_1" targetNamespace="https://github.com/brunolnetto/sose/collaboration">
+<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" xmlns:sose="https://github.com/brunolnetto/sose/spec/bpmn-profile/1.0" id="Definitions_1" targetNamespace="https://github.com/brunolnetto/sose/collaboration">
   <bpmn:collaboration id="Collab_A">
     <bpmn:extensionElements>
-      <sose:profile version="1.0" organizationId="trading_company"/>
+      <sose:profile version="1.0" organizationId="trading_company" />
     </bpmn:extensionElements>
     <bpmn:participant id="P_O2C" name="Order to Cash" processRef="Proc_O2C">
       <bpmn:extensionElements>
-        <sose:component ref="order_to_cash" owner="o2c" kind="process_component"/>
+        <sose:component ref="order_to_cash" owner="o2c" kind="process_component" />
       </bpmn:extensionElements>
     </bpmn:participant>
     <bpmn:messageFlow id="MF_1" name="fulfillment.request" sourceRef="P_O2C" targetRef="P_WF">
       <bpmn:extensionElements>
-        <sose:binding contract="warehouse.fulfillment_requested.v1" classification="implemented"/>
+        <sose:binding contract="warehouse.fulfillment_requested.v1" classification="implemented" />
       </bpmn:extensionElements>
     </bpmn:messageFlow>
@@ (identical ` />` spacing hunks for startEvent, task, sequenceFlow, participant) @@
       <bpmndi:BPMNShape id="Shape_P_O2C" bpmnElement="P_O2C" isHorizontal="true">
-        <dc:Bounds x="130" y="80" width="600" height="250"/>
+        <dc:Bounds x="130" y="80" width="600" height="250" />
       </bpmndi:BPMNShape>
       <bpmndi:BPMNEdge id="Edge_MF_1" bpmnElement="MF_1">
-        <di:waypoint x="400" y="230"/>
-        <di:waypoint x="400" y="420"/>
+        <di:waypoint x="400" y="230" />
+        <di:waypoint x="400" y="420" />
       </bpmndi:BPMNEdge>
```

Conclusion: extension elements in an own namespace survive an external modeller, so the
#918 extension design is viable. The modeller normalises formatting, so the repository must
not assert byte equality of `.bpmn` files; #924 fixtures should compare parsed structure, or
accept a modeller-normalised file as the committed form.

## 4. XSD

The OMG download endpoints answer `403` to non-browser clients
(`https://www.omg.org/spec/BPMN/20100524/BPMN20.xsd` → 403), and CI runs without network, so
schema validation is only possible with the XSDs committed to the repository. The schema set
redistributed by bpmn-io (`bpmn-io/bpmn-moddle`, `resources/bpmn/xsd`) is the BPMN 2.0
schema set, identical in namespace and content to what 2.0.2 publishes
(2.0.2 is an errata release; the schema namespace stays `…/20100524/MODEL`):

```
4c5e3d2c8e14c9e51cd0fc9f857ab9f53d761d04ba405be0e652efe8953204a7  BPMN20.xsd
aa37542753e49d53838fc91da3581cf2de28dabd0244ce71ace1baaa707fdadc  Semantic.xsd
1bfaab6a1e3b4184055100b15d1404e3414601fd47768feb7e932b4cd49fe77f  BPMNDI.xsd
b325cd3c0d03628d5a4e10f78a1e8816b4344a2b35c459b4f5ca1a9c71097590  DC.xsd
62fa0d89138ac5de62152061be07c899a74e7b983c0486dc6803113e1a5f94a2  DI.xsd
```

Validating the fixture against `BPMN20.xsd` passes with both `lxml` and `xmlschema`, before
and after the `bpmn-moddle` round-trip. This also confirms that `extensionElements` accepts
foreign-namespace children (`xsd:any`), i.e. a `sose:`-extended file is schema-valid BPMN.

Licence caveat, unresolved and for the maintainer: the OMG specification documents carry
OMG's own copyright and licence terms, which are not the MIT licence of the repository that
redistributes the files. This note does **not** assert that vendoring them is permitted.

## 5. Recommendation

1. **Validator parses with the standard library, read-only, no new dependency.** It reads
   extensions and DI correctly and rejects external entities. SOSE never writes `.bpmn`,
   so the prefix-rewriting weakness never applies.
2. **BPMN schema validity is not SOSE admission** and is not needed to run the profile
   checks. Treat XSD validation as an *optional* extra (`[bpmn]` → `lxml`), skipped when the
   extra is absent, rather than a core dependency.
3. **Safe parsing is enforced by a test**, not by a comment: see
   `tests/unit/sose/bpmn/test_bpmn_parsing_security.py`.

## 6. Maintainer decisions

Decided on 2026-12-19:

- **D1:** stdlib-only, read-only parsing; `lxml` only as the optional `[bpmn]` extra for XSD
  validation. No core dependency.
- **D2:** vendor the five XSDs with the checksums in §4 and a provenance file. Clearing OMG's
  licence terms is still a precondition of the vendoring PR (#918).
- **D3:** committed `.bpmn` files are stored as emitted by the modeller and compared
  structurally, not byte-wise.

The options as they were put to the maintainer:

- **D1 — dependency:** accept the stdlib-only, read-only recommendation, or admit `lxml`
  (and under which extra). No dependency is added by this PR either way.
- **D2 — XSD:** vendor the five XSDs with the checksums in §4 plus a provenance file, after
  clearing OMG's licence terms; or drop XSD validation and rely on the profile parser alone.
  Not vendoring means CI cannot schema-validate, since CI has no network.
- **D3 — fixture form:** whether committed `.bpmn` files are stored as emitted by the
  modeller (recommended, matches §3) and compared structurally rather than byte-wise.

## 7. Limits of this audit

- The round-trip used `bpmn-moddle`, the library behind bpmn.io/Camunda Modeler, driven
  headlessly; no GUI modeller was operated by hand, and no other vendor's modeller
  (Signavio, Bizagi, Visio) was tested.
- Performance figures come from one small fixture on one machine; they bound nothing for
  large collaborations.
- The OMG licence question (§4) is open and is not a legal opinion.
