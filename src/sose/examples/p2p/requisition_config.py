"""Opt-in material intake of Procure-to-Pay (#1077).

Every value here is an assumed model parameter (EvidenceClass ``assumed``):

- ``sources``: the domains whose ``p2p.material_requested`` v1 demands P2P buys;
- ``materials``: the requester's material code -> the SKU P2P buys under its
  supply contracts. A material without an entry is bought as its own SKU; one
  without a contract in force is unsourced, as a warehouse reorder is.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .population_config import NAME, SKU


class MaterialIntake(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sources: tuple[str, ...] = Field(min_length=1)
    materials: dict[str, str] = Field(default_factory=dict)

    @field_validator("sources")
    @classmethod
    def _unique_domains(cls, sources: tuple[str, ...]) -> tuple[str, ...]:
        for source in sources:
            if not re.fullmatch(NAME, source):
                raise ValueError(f"sources names a domain, not {source!r}")
        if len(set(sources)) != len(sources):
            raise ValueError("sources must not repeat a domain")
        return sources

    @field_validator("materials")
    @classmethod
    def _skus(cls, materials: dict[str, str]) -> dict[str, str]:
        for material, sku in materials.items():
            if not material or not re.fullmatch(SKU, sku):
                raise ValueError(f"materials maps {material!r} to {sku!r}, which is not a SKU")
        return materials

    def sku(self, material: str) -> str:
        """The SKU P2P buys for ``material``."""
        return self.materials.get(material, material)
