"""A digital service provider that runs end to end (#1079).

Opt-in. :class:`DigitalServiceProvider` composes the Marketing funnel, Sales
Pipeline, Subscription / SaaS and Product usage jobs by ADR-0006 boundary
messages; :func:`check_digital_references` and :func:`trace_leads` read the
canonical export of its four jobs, and nothing else.
"""

from __future__ import annotations

from .organization import DigitalServiceProvider
from .references import DIGITAL_REFERENCES, check_digital_references, trace_leads

__all__ = ["DIGITAL_REFERENCES", "DigitalServiceProvider", "check_digital_references", "trace_leads"]
