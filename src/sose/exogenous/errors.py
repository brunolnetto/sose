"""Errors of the exogenous input contract."""

from __future__ import annotations


class ExogenousInputError(ValueError):
    """A series, binding or document breaks the exogenous input contract."""


class IncompatibleInputError(ExogenousInputError):
    """Operands differ in unit, currency, period or dimensions and were not combined."""


class ExogenousConflictError(ExogenousInputError):
    """A durable series version already exists with other content, or breaks the version order."""
