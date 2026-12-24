"""Revenue per employee derived only when revenue and workforce share one owner (#964).

The owner is the admitted organization both jobs are components of, read from
their job attestations. Without ownership facts no owner is established and the
value stays a proxy; with them, any doubt about the owner is not calculable.
"""

from __future__ import annotations

import dataclasses
from fractions import Fraction

import pytest

from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from sose.unit_economics import (
    Derivability,
    OrganizationBinding,
    RevenueFigure,
    SourceRef,
    Status,
    measure_unit_economics,
)
from sose.unit_economics.ownership import organization_binding, ownership
from sose.unit_economics.sources import workforce_employees
from tests.support.unit_economics import WINDOW
from tests.support.unit_economics_organization import (
    ORGANIZATION,
    OTHER_ORGANIZATION,
    OTHER_PEOPLE,
    PEOPLE,
    SELLER,
    run_organizations,
)
from tests.unit.sose.unit_economics.test_unit_economics_productivity import (
    ADMITTED,
    REVENUE,
    SHARED,
    WORKFORCE,
)
from tests.unit.sose.unit_economics.test_unit_economics_productivity import (
    WINDOW as APRIL,
)

METRICS = ("hr.revenue_per_employee", "hr.revenue_per_fte")
DAY_SHARE = Fraction(16, 25)  # the canonical employee is hired 14 January, 16 of 25 days


def _measure(ownership_facts, revenue=REVENUE, workforce=WORKFORCE, window=APRIL):
    return measure_unit_economics(window, revenue=revenue, workforce=workforce,
                                  ownership=ownership_facts)


def test_without_ownership_no_owner_is_established_and_the_value_stays_a_proxy() -> None:
    results = _measure(None)
    for metric_id in METRICS:
        result = results[metric_id]
        assert result.status is Status.VALUE and result.value == _measure(SHARED)[metric_id].value
        assert result.derivability is Derivability.PROXY
        assert "no composition binds revenue and workforce to one owner" in result.reason
        assert "owner_bound_sources" not in result.coverage
    assert _measure(SHARED)["hr.revenue_per_employee"].derivability is Derivability.DERIVED


def _seller(**changes) -> OrganizationBinding:
    return dataclasses.replace(SHARED.revenue, **changes)


def _people(**changes) -> OrganizationBinding:
    return dataclasses.replace(SHARED.workforce, **changes)


@pytest.mark.parametrize(("facts", "reason"), [
    (dataclasses.replace(SHARED, revenue=None), "job 'org-1' is not a component"),
    (dataclasses.replace(SHARED, workforce=None), "job 'wf-1' is not a component"),
    (dataclasses.replace(SHARED, workforce=_people(organization_id="org:other")),
     "different owners"),
    (dataclasses.replace(SHARED, workforce=_people(definition_fingerprint="b" * 64)),
     "different owners"),
    (dataclasses.replace(SHARED, revenue=_seller(config_epoch=1)), "different owners"),
    (dataclasses.replace(SHARED, revenue=_seller(domain="sales_pipeline")),
     "not as the order_to_cash source"),
    (dataclasses.replace(SHARED, workforce=_people(domain="order_to_cash")),
     "not as the workforce_recruiting source"),
    (dataclasses.replace(SHARED, revenue=_seller(job_id="org-2")), "bound as"),
    (dataclasses.replace(SHARED, revenue_job_id="org-2"), "the revenue source is 'org-1'"),
    (dataclasses.replace(SHARED, workforce_job_id="wf-2"), "the workforce source is 'wf-1'"),
])
def test_revenue_and_workforce_without_one_owner_are_not_calculable(facts, reason) -> None:
    for result in (_measure(facts)[metric_id] for metric_id in METRICS):
        assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
        assert result.derivability is Derivability.PROXY  # the metric's state on main
        assert reason in result.reason


def test_a_binding_names_its_owner_and_provenance() -> None:
    with pytest.raises(ValueError, match="organization_id"):
        OrganizationBinding("j", "order_to_cash", "c", "", *ADMITTED[1:])
    with pytest.raises(ValueError, match="provenance"):
        OrganizationBinding("j", "order_to_cash", "c", *ADMITTED, provenance="")


@pytest.fixture(scope="module")
def store():
    persistence = MemoryPersistence()
    run_organizations(persistence)
    return persistence


def _recognized(owner: str) -> RevenueFigure:
    """Recognized revenue of the order_to_cash posting owner for the window."""
    return RevenueFigure("recognized", "USD", WINDOW, 800_000, SourceRef(
        "accounting", f"{owner}:2026-01", EvidenceClass.OBSERVED, WINDOW.end))


def test_a_composition_binds_revenue_and_workforce_to_one_owner(store) -> None:
    facts = ownership(store, revenue_job_id=SELLER, workforce_job_id=PEOPLE)
    assert (facts.revenue.organization_id, facts.revenue.domain) == (ORGANIZATION, "order_to_cash")
    assert (facts.workforce.organization_id, facts.workforce.domain) == (
        ORGANIZATION, "workforce_recruiting")
    assert facts.revenue.admission == facts.workforce.admission
    workforce = workforce_employees(store, PEOPLE)
    results = measure_unit_economics(WINDOW, revenue=_recognized(SELLER), workforce=workforce,
                                     ownership=facts)
    per_employee = results["hr.revenue_per_employee"]
    assert (per_employee.status, per_employee.value) == (Status.VALUE, 800_000 / DAY_SHARE)
    assert per_employee.derivability is Derivability.DERIVED
    assert f"share owner {ORGANIZATION}" in per_employee.reason
    assert per_employee.coverage == {"employees_in_window": 1, "owner_bound_sources": 2}
    # The canonical workforce records no contract terms: no FTE, never 1.
    assert results["hr.revenue_per_fte"].status is Status.NOT_CALCULABLE


def test_a_workforce_of_another_organization_is_not_calculable(store) -> None:
    other = ownership(store, revenue_job_id=SELLER, workforce_job_id=OTHER_PEOPLE)
    assert other.workforce.organization_id == OTHER_ORGANIZATION
    workforce = workforce_employees(store, PEOPLE)
    moved = dataclasses.replace(workforce, source=dataclasses.replace(
        workforce.source, source_id=OTHER_PEOPLE))
    result = measure_unit_economics(WINDOW, revenue=_recognized(SELLER), workforce=moved,
                                    ownership=other)["hr.revenue_per_employee"]
    assert (result.status, result.value) == (Status.NOT_CALCULABLE, None)
    assert "different owners" in result.reason and OTHER_ORGANIZATION in result.reason


def test_a_job_outside_any_composition_has_no_binding(store) -> None:
    assert organization_binding(store, "never-ran") is None
    facts = ownership(store, revenue_job_id="never-ran", workforce_job_id=PEOPLE)
    result = measure_unit_economics(WINDOW, revenue=_recognized("never-ran"),
                                    workforce=workforce_employees(store, PEOPLE),
                                    ownership=facts)["hr.revenue_per_employee"]
    assert result.status is Status.NOT_CALCULABLE
    assert "'never-ran' is not a component of an admitted organization" in result.reason
