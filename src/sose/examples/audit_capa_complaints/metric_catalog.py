"""How each catalog metric this domain serves derives from it (#738).

The derivation plan (``docs/architecture/metric-catalog-derivation.md``) assigns
three ``quality.*`` metrics to an audit/CAPA and complaint domain. Each is declared
here with its formula, the timestamp that places it in a period, its evidence
class and its derivability:

- ``derivable``: computed from recorded transitions and recorded attributes;
- ``input_dependent``: needs an input the simulation does not produce. The
  complaint rate is normalized by a delivery volume this domain does not simulate
  (``delivered_units_per_day``, an exogenous, assumed input; #710). Without it the
  result is ``input_missing``, never zero.

No metric here is a proxy: each computes the quantity its name states. The
evidence class is ``observed`` when the metric reads only recorded facts and
``assumed`` when it rests on an assumed or supplied input (the weakest part
decides). Recorded facts are simulated: the schedules, delays, grades, verdicts
and outcomes of a run are assumed configuration or seeded decisions, never
empirical truth. No metric reads an attribute that encodes its own outcome: a
CAPA's due date is the policy deadline set at its opening, and whether it was met
is computed from its closing transition.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sose.organizational.model_spec import EvidenceClass


class Derivability(StrEnum):
    DERIVABLE = "derivable"
    INPUT_DEPENDENT = "input_dependent"


class Unit(StrEnum):
    RATIO = "ratio"
    PER_UNIT = "complaints_per_delivered_unit"


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    evidence: EvidenceClass
    unit: Unit
    formula: str
    timestamp: str
    inputs: tuple[str, ...] = ()
    note: str = ""

    def __post_init__(self) -> None:
        if (self.derivability is Derivability.INPUT_DEPENDENT) != bool(self.inputs):
            raise ValueError(f"{self.metric_id}: exactly the input-dependent metrics name inputs")


D, I = Derivability.DERIVABLE, Derivability.INPUT_DEPENDENT
OBS, ASM = EvidenceClass.OBSERVED, EvidenceClass.ASSUMED

DEFINITIONS: tuple[MetricDefinition, ...] = (
    MetricDefinition("quality.audit_nonconformity_rate", D, OBS, Unit.RATIO,
                     "nonconformities confirmed in audits reported, less those withdrawn before "
                     "t / requirements audited by those audits",
                     "occurred_at of the audit's report transition, in the window; t = window end",
                     note="observations are findings but not nonconformities; a nonconformity "
                          "withdrawn after a dispute no longer counts once withdrawn"),
    MetricDefinition("quality.corrective_action_on_time_rate", D, OBS, Unit.RATIO,
                     "CAPAs closed effective at or before due_at / CAPAs due, less those "
                     "cancelled at or before their due date",
                     "due_at, in the window",
                     note="a CAPA is closed by the effectiveness check that passes; a submission "
                          "or a failed check is not closure. A CAPA still open at its due date "
                          "counts as missed, so no outcome after the window is read"),
    MetricDefinition("quality.customer_complaint_rate", I, ASM, Unit.PER_UNIT,
                     "complaints received, less those merged as duplicates before t / "
                     "(delivered_units_per_day * window days)",
                     "complaint.received_at, in the window; t = window end",
                     inputs=("delivered_units_per_day",),
                     note="the numerator is observed; the denominator is an exogenous, assumed "
                          "delivery volume that this domain does not simulate"),
)
BY_ID: Mapping[str, MetricDefinition] = {item.metric_id: item for item in DEFINITIONS}
