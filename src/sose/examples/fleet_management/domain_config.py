"""The ``DomainConfig`` of a Fleet job (#772).

A Fleet job runs on the SOSE job runner like every domain reference. Its
configuration maps the dataset contract (#770) onto ``DomainConfig``: ``random_seed``
is the dataset ``seed`` and ``start_at`` its ``start_at`` (``dataset.md``, section 2),
so TRD-0007 resolves the workload seed from the dataset seed. ``profile`` and
``population`` choose the population (#771) as in ``FleetDatasetConfig``.

``anomalies`` (#777) names the anomaly profiles (#776) of the dataset the job generates,
as ``FleetDatasetConfig.anomalies`` does: they never change the run (they are applied
to a copy at export), but they are part of the dataset's identity, so the job's
population and tenants carry the identity the Fleet manifest recomputes. The JSON
omits the field while it is empty, so the configuration of every existing job is
byte-identical.

``interruption_delay`` is the only process parameter of workload mode: how long an
interrupted trip waits before its next branch is drawn, and how long a resumed trip
drives before its next one. Every other duration comes from the seeded quantity
model (#773). None of the fields can change once a job is initialized
(``definition.py``): the sampled branches are keyed by the tick (#761), so neither
the seed nor the tick step may move under a running job.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from sose.domain.config import DomainConfig

from .config import DEFAULT_START_AT, FleetDatasetConfig, PopulationParameters, ProfileName

MAX_SEED = 2**63 - 1


class FleetDomainConfig(DomainConfig):
    """Start, tick step and seed of a Fleet job, its population and its one delay."""

    start_at: datetime = DEFAULT_START_AT
    random_seed: int = Field(default=42, ge=0, le=MAX_SEED)
    profile: ProfileName = "test"
    population: PopulationParameters | None = None
    interruption_delay: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))
    anomalies: dict[str, Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]] = Field(
        default_factory=dict)

    @model_serializer(mode="wrap")
    def _omit_no_anomalies(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if not self.anomalies:
            data.pop("anomalies", None)
        return data

    @model_validator(mode="after")
    def _valid_dataset(self) -> FleetDomainConfig:
        self.dataset()
        return self

    def dataset(self) -> FleetDatasetConfig:
        """The dataset configuration (#770) this job generates."""
        data: dict[str, object] = {"seed": self.random_seed, "start_at": self.start_at,
                                   "profile": self.profile, "anomalies": self.anomalies}
        if self.population is not None:
            data["population"] = self.population
        return FleetDatasetConfig.model_validate(data)
