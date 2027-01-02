"""One digital service provider: marketing, sales, subscriptions and product usage (#1079).

An opt-in composition of four ordinary jobs on one persistence and one tick grid,
linked only by ADR-0006 boundary messages. Each trigger runs, at the same
logical instant:

1. the Marketing funnel job, usually in workload mode (a population of
   visitors); every lead sales accepted by then becomes a
   ``marketing_funnel.lead_accepted`` message
   (:func:`~sose.examples.marketing_funnel.lead_handoff.publish_accepted_leads`);
2. the Sales Pipeline job, configured with ``marketing_intake``: it opens an
   opportunity per accepted lead and wins or loses it; every win becomes a
   ``sales_pipeline.contract_won`` message
   (:func:`~sose.examples.sales_pipeline.contract_handoff.publish_contracts_won`);
3. the Subscription / SaaS job, configured with ``sales_intake``: it subscribes
   each won contract, activates and possibly churns it; every activation and
   churn becomes a ``subscription_saas.subscription_activated`` or
   ``subscription_churned`` message
   (:func:`~sose.examples.subscription_saas.subscription_handoff.publish_activations`, then
   :func:`~sose.examples.subscription_saas.subscription_handoff.publish_churns`);
4. the Product usage job, configured with ``subscription_intake``: it grants an
   entitlement per activation and records its daily use, and revokes it at a
   churn, withdrawing the use that has not happened yet.

Each consumer's intake is scoped to this organization's producing job
(``source_job_id``), so two providers on one store never read each other's
messages. The consumers run in simulation mode: a job in workload mode never runs its
domain's reconciler, so it would receive nothing. A lost opportunity is the
failure path (nothing is handed on); a churn is the compensation path. Billing
(``cards_payments``), posting (``record_to_report``) and the incidents of
product, delivery and security operations (``itsm``) are later links: the won
contract and the subscription changes carry what billing needs, and each
publisher takes a ``destination``.

Every step is idempotent and reads only durable state: a trigger retried, or the
four jobs rebuilt on the same persistence after a restart, continue where the
durable state stands.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob

from ..marketing_funnel.definition import definition as marketing_definition
from ..marketing_funnel.lead_handoff import publish_accepted_leads
from ..product_usage.definition import definition as product_definition
from ..sales_pipeline.contract_handoff import publish_contracts_won
from ..sales_pipeline.definition import definition as sales_definition
from ..subscription_saas.definition import definition as subscription_definition
from ..subscription_saas.subscription_handoff import publish_activations, publish_churns

__all__ = ["COMPONENTS", "DigitalServiceProvider"]

# The component domains, in the order a trigger runs their jobs (the organization matrix reads it).
COMPONENTS = (marketing_definition.name, sales_definition.name, subscription_definition.name,
              product_definition.name)

# Each consumer's opt-in intake block, by its job's configuration keyword.
_INTAKES = {"sales_config": "marketing_intake", "subscription_config": "sales_intake",
            "product_config": "subscription_intake"}
_GRID = ("start_at", "tick_step")


def _simpy(at):
    return SimPyBackend(origin=at)


class DigitalServiceProvider:
    """The four jobs of the digital chain, in the order a trigger runs them."""

    def __init__(self, persistence, *, marketing_job_id: str = "marketing_funnel",
                 sales_job_id: str = "sales_pipeline", subscription_job_id: str = "subscription_saas",
                 product_job_id: str = "product_usage",
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.persistence = persistence

        def job(job_id: str, definition) -> SimulationJob:
            return SimulationJob(job_id=job_id, definition=definition, persistence=persistence,
                                 backend_factory=backend_factory)

        self.marketing = job(marketing_job_id, marketing_definition)
        self.sales = job(sales_job_id, sales_definition)
        self.subscriptions = job(subscription_job_id, subscription_definition)
        self.product = job(product_job_id, product_definition)

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        return (self.marketing, self.sales, self.subscriptions, self.product)

    def initialize(self, *, marketing_config: dict | None = None, marketing_workload=None,
                   sales_config: dict | None = None, subscription_config: dict | None = None,
                   product_config: dict | None = None) -> None:
        """Initialize the four jobs; every consumer takes the funnel's tick grid and its intake."""
        funnel = marketing_definition.parse_config(marketing_config)
        consumers = {"sales_config": sales_config, "subscription_config": subscription_config,
                     "product_config": product_config}
        # Each consumer reads only its own organization's producer (#1079).
        producers = {"sales_config": self.marketing.job_id, "subscription_config": self.sales.job_id,
                     "product_config": self.subscriptions.job_id}
        resolved = {}
        for keyword, config in consumers.items():
            config = dict(config or {})
            fixed = sorted(set(_GRID) & set(config))
            if fixed:
                raise ValueError(f"{keyword} takes the marketing funnel's tick grid; do not set {', '.join(fixed)}")
            intake = dict(config.get(_INTAKES[keyword]) or {})
            if "source_job_id" in intake:
                raise ValueError(f"{keyword}.{_INTAKES[keyword]}.source_job_id is the producing job of this "
                                 "organization; do not set it")
            config[_INTAKES[keyword]] = {**intake, "source_job_id": producers[keyword]}
            resolved[keyword] = {**config, "start_at": funnel.start_at, "tick_step": funnel.tick_step}
        self.marketing.initialize(funnel, workload=marketing_workload)
        self.sales.initialize(resolved["sales_config"])
        self.subscriptions.initialize(resolved["subscription_config"])
        self.product.initialize(resolved["product_config"])

    def run_trigger(self, trigger_id: str) -> None:
        """One tick of each job in chain order, each producer's new facts published before its consumer."""
        until = self.marketing.run_trigger(trigger_id=f"{trigger_id}:marketing").logical_time
        publish_accepted_leads(self.persistence, owner_id=self.marketing.job_id, until=until,
                               destination=sales_definition.name)
        until = self.sales.run_trigger(trigger_id=f"{trigger_id}:sales").logical_time
        publish_contracts_won(self.persistence, owner_id=self.sales.job_id, until=until,
                              destination=subscription_definition.name)
        until = self.subscriptions.run_trigger(trigger_id=f"{trigger_id}:subscriptions").logical_time
        # Activations, then churns: the two declared boundaries (#1078).
        publish_activations(self.persistence, owner_id=self.subscriptions.job_id, until=until,
                            destination=product_definition.name)
        publish_churns(self.persistence, owner_id=self.subscriptions.job_id, until=until,
                       destination=product_definition.name)
        self.product.run_trigger(trigger_id=f"{trigger_id}:product")
