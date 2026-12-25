"""Opt-in supplier population of Procure-to-Pay (#1028).

Every value here is an assumed model parameter (EvidenceClass ``assumed``):

- ``suppliers``: the population, each with an identity (``supplier``) and a
  display ``name``;
- ``contracts``: the supply contracts between a supplier and a SKU, each with a
  unit price in integer minor units of its ISO 4217 ``currency``, a fixed
  ``lead_time`` and a validity period ``[valid_from, valid_to)``. Either end may be
  missing: no ``valid_from`` means the contract started before the records, no
  ``valid_to`` that it has not ended.

A SKU may have several suppliers at once and change supplier over time; two
contracts of the same supplier and SKU never overlap.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator

NAME = r"^[a-z][a-z0-9_-]*$"
SKU = r"^[a-z][a-z0-9_]*$"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Supplier(_Frozen):
    supplier: str = Field(pattern=NAME, max_length=64)
    name: str = Field(min_length=1, max_length=128)


class SupplyContract(_Frozen):
    supplier: str = Field(pattern=NAME, max_length=64)
    sku: str = Field(pattern=SKU, max_length=64)
    unit_price_minor: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    lead_time: timedelta = Field(gt=timedelta(0))
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    @model_validator(mode="after")
    def _period(self) -> SupplyContract:
        for name in ("valid_from", "valid_to"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.valid_from is not None and self.valid_to is not None and self.valid_from >= self.valid_to:
            raise ValueError("valid_from must be before valid_to: a contract starts before it ends")
        return self

    def valid_at(self, instant: datetime) -> bool:
        """Whether the contract is in force at ``instant`` (``valid_to`` excluded)."""
        return (self.valid_from is None or self.valid_from <= instant) and (
            self.valid_to is None or instant < self.valid_to)


DEFAULT_SUPPLIERS = (
    Supplier(supplier="acme", name="Acme Supply"),
    Supplier(supplier="globex", name="Globex Trading"),
    Supplier(supplier="initech", name="Initech Goods"),
)
# The warehouse network's default SKUs: tee has two suppliers at once.
DEFAULT_CONTRACTS = (
    SupplyContract(supplier="acme", sku="tee", unit_price_minor=850, currency="BRL", lead_time=timedelta(hours=48)),
    SupplyContract(supplier="globex", sku="tee", unit_price_minor=820, currency="BRL",
                   lead_time=timedelta(hours=72)),
    SupplyContract(supplier="initech", sku="mug", unit_price_minor=400, currency="BRL",
                   lead_time=timedelta(hours=24)),
    SupplyContract(supplier="globex", sku="hoodie", unit_price_minor=2100, currency="BRL",
                   lead_time=timedelta(hours=72)),
    SupplyContract(supplier="acme", sku="poster", unit_price_minor=300, currency="BRL",
                   lead_time=timedelta(hours=24)),
)


class SupplierPopulation(_Frozen):
    """Suppliers and their supply contracts by SKU."""

    suppliers: tuple[Supplier, ...] = DEFAULT_SUPPLIERS
    contracts: tuple[SupplyContract, ...] = DEFAULT_CONTRACTS

    @model_validator(mode="after")
    def _consistent(self) -> SupplierPopulation:
        names = [supplier.supplier for supplier in self.suppliers]
        if not names or len(set(names)) != len(names):
            raise ValueError("suppliers must be a non-empty set of unique supplier identities")
        if not self.contracts:
            raise ValueError("contracts must not be empty")
        for index, contract in enumerate(self.contracts):
            if contract.supplier not in names:
                raise ValueError(f"contracts[{index}].supplier is not a supplier of the population")
            for earlier in range(index):
                if _overlap(self.contracts[earlier], contract):
                    raise ValueError(f"contracts[{index}] overlaps contracts[{earlier}]: contracts of the "
                                     "same supplier and SKU must not overlap")
        return self

    def next_start(self, sku: str, instant: datetime) -> datetime | None:
        """The earliest start of a contract for ``sku`` after ``instant``; None when none starts later."""
        starts = [c.valid_from for c in self.contracts
                  if c.sku == sku and c.valid_from is not None and c.valid_from > instant]
        return min(starts, default=None)

    def in_force(self, sku: str, instant: datetime) -> tuple[tuple[int, SupplyContract], ...]:
        """The (index, contract) pairs for ``sku`` in force at ``instant``, in configuration order."""
        return tuple((index, contract) for index, contract in enumerate(self.contracts)
                     if contract.sku == sku and contract.valid_at(instant))


def _overlap(first: SupplyContract, second: SupplyContract) -> bool:
    if (first.supplier, first.sku) != (second.supplier, second.sku):
        return False
    starts_before_second_ends = second.valid_to is None or first.valid_from is None or first.valid_from < second.valid_to
    ends_after_second_starts = first.valid_to is None or second.valid_from is None or second.valid_from < first.valid_to
    return starts_before_second_ends and ends_after_second_starts
