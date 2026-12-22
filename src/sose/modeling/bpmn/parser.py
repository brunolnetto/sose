"""Parse a BPMN-SOSE profile file into diagnostics, a model and a fingerprint (#922).

``parse_collaboration`` never raises on file content: every problem becomes a
diagnostic. The reader bounds the input (size and nesting depth, extension specification
§4.2) and nothing downstream recurses, so the fingerprint is computed safely even for a
file with errors. It consults no SOSE registry, so its success means only that the file is
well-formed BPMN within profile v1 and the extension's closed list. Whether components,
contracts, owners and admission agree with SOSE is #923's question.
"""

from __future__ import annotations

from dataclasses import dataclass

from sose.modeling.bpmn.builder import build
from sose.modeling.bpmn.constructs import construct_diagnostics
from sose.modeling.bpmn.diagnostics import Diagnostic, has_errors, report
from sose.modeling.bpmn.document import document_diagnostics
from sose.modeling.bpmn.extension import extension_diagnostics
from sose.modeling.bpmn.fingerprint import semantic_fingerprint
from sose.modeling.bpmn.model import Collaboration
from sose.modeling.bpmn.reader import read


@dataclass(frozen=True, slots=True)
class ParseResult:
    """``model`` is set only when no diagnostic is an error; warnings may remain."""

    diagnostics: tuple[Diagnostic, ...]
    model: Collaboration | None
    fingerprint: str | None

    @property
    def ok(self) -> bool:
        return not has_errors(self.diagnostics)


def parse_collaboration(document: bytes) -> ParseResult:
    root, problems = read(document)
    if root is None:
        return ParseResult(problems, None, None)
    diagnostics = report([
        *problems,
        *construct_diagnostics(root),
        *extension_diagnostics(root),
        *document_diagnostics(root),
    ])
    model = None if has_errors(diagnostics) else build(root)
    return ParseResult(diagnostics, model, semantic_fingerprint(root))
