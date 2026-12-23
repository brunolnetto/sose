"""Contracted hours of the workforce run are opt-in and validated (#960)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from sose.examples.workforce_recruiting.config import ContractTerms, WorkforceRecruitingConfig


def test_the_default_run_records_no_contract_terms() -> None:
    assert WorkforceRecruitingConfig().contract_terms is None


def test_contract_terms_name_an_owner_and_default_their_provenance() -> None:
    terms = ContractTerms(weekly_hours=Decimal("37.5"), owner="hr-system")
    assert terms.standard_weekly_hours == 40 and "assumed" in terms.provenance
    with pytest.raises(ValidationError):
        ContractTerms(weekly_hours=Decimal(30))  # no owner


@pytest.mark.parametrize("fields", [
    {"weekly_hours": Decimal(0)},
    {"weekly_hours": Decimal(41)},
    {"weekly_hours": Decimal(40), "weekly_hours_after_role_change": Decimal(45)},
])
def test_hours_are_positive_and_within_the_standard_week(fields) -> None:
    with pytest.raises(ValidationError):
        ContractTerms(owner="hr-system", **fields)
