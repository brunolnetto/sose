"""Static modelling artefacts read for review and conformance, never for execution.

Nothing in this package is imported by runtime, kernel or composition code
(``tests/unit/sose/bpmn/test_bpmn_module_isolation.py``), so a diagram can never
become an input of a simulation.
"""
