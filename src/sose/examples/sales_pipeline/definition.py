"""Executable ``DomainDefinition`` of the Sales Pipeline reference domain (#732).

It is admitted by ``sose.examples.catalog.metric_domain_catalog``, not by
``builtin_catalog``: the builtin catalog is pinned domain-for-domain by the
canonical byte-identity baseline (#702), which only a reviewed decision may
regenerate.

Workload mode (ADR-0012) is opt-in through ``workload``: a job initialized
without a workload runs the canonical reference unchanged.

The opt-in subscription events (#963) are exported as the generic
``entity.sales_subscription_event`` dataset (#1034). Their declared columns are
``emit="when_observed"`` (#1041), so a run without ``subscriptions`` exports what it
exported before the declaration. The event's instant is the dataset's
``created_at``; its exact MRR is two integer columns, never a float.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.config import DomainDefinition
from sose.export.attributes import WHEN_OBSERVED, AttributeColumn
from sose.persistence.base import Persistence

from .config import SalesPipelineConfig
from .entities import ENTITY_TYPES, build_registry
from .marketing_intake import INBOUND_OPPORTUNITY, reconcile_intake, register_intake_types
from .reconcile import SalesPipelineSeed, reconcile, seed
from .vocabulary import DOMAIN_NAME, SUBSCRIPTION_EVENT
from .workload import workload_support


def build_runtime(persistence: Persistence, config: SalesPipelineConfig, now: datetime,
                  tick: int, owner_id: str) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=config.tick_step, tick=tick),
        random=CounterRandomSource(root_seed=config.random_seed),
        scheduler=Scheduler(),
    )
    registry = build_registry(subscriptions=config.subscriptions is not None)
    if config.marketing_intake is not None:
        register_intake_types(registry)
    engine = Engine(context=context, registry=registry, persistence=persistence,
                    owner_id=owner_id)
    return context, engine


def _seed(persistence: Persistence, config: SalesPipelineConfig, owner_id: str) -> SalesPipelineSeed:
    if config.marketing_intake is not None:
        # Leads come from the Marketing funnel (#1079): no configured account, rep or quota.
        return SalesPipelineSeed(pipeline_id=owner_id)
    return seed(persistence, config, owner_id)


def _reconcile(persistence, engine, backend, config: SalesPipelineConfig, bootstrap) -> None:
    if config.marketing_intake is not None:
        reconcile_intake(persistence, engine, config)
        return
    reconcile(persistence, engine, backend, config, bootstrap)


def _text(name: str, meaning: str, *, nullable: bool = False, kind: str = "identifier") -> AttributeColumn:
    return AttributeColumn(INBOUND_OPPORTUNITY, name, "string", nullable=nullable, value_kind=kind, meaning=meaning)


def _event_column(name: str, column_type: str, value_kind: str, meaning: str) -> AttributeColumn:
    """A subscription-event column, emitted only by runs that record subscriptions."""
    return AttributeColumn(SUBSCRIPTION_EVENT, name, column_type, nullable=True,
                           value_kind=value_kind, meaning=meaning, emit=WHEN_OBSERVED)


SUBSCRIPTION_EXPORT_ATTRIBUTES = (
    _event_column("pipeline_id", "string", "identifier", "Pipeline (job) that recorded the event"),
    _event_column("account_id", "string", "identifier",
                  "Account whose subscription the event changes (entity.sales_account)"),
    _event_column("sequence", "integer", "ordinal", "0-based position of the event in the "
                  "account's timeline; the event takes effect at created_at"),
    _event_column("kind", "string", "category",
                  "start, renewal, expansion, contraction or churn"),
    _event_column("mrr_minor_numerator", "integer", "quantity",
                  "Numerator of the exact MRR after the event, in minor units of currency; "
                  "MRR = numerator / denominator, in lowest terms, 0 only after a churn"),
    _event_column("mrr_minor_denominator", "integer", "quantity",
                  "Denominator (positive) of the exact MRR after the event; never rounded"),
    _event_column("currency", "string", "category", "ISO 4217 currency of the MRR"),
    _event_column("contract_ids", "json", "document", "Signed contracts (entity.sales_contract) "
                  "that started or expanded the subscription; empty for a term decision"),
    _event_column("owner", "string", "identifier", "Owner that answers for the subscription"),
    _event_column("provenance", "string", "text", "Where the subscription lifecycle comes from"),
)


definition = DomainDefinition(
    name=DOMAIN_NAME,
    description="Sales Pipeline reference domain: leads, opportunities, contracts, quotas.",
    config_model=SalesPipelineConfig,
    build_runtime=build_runtime,
    seed=_seed,
    reconcile_tick=_reconcile,
    registered_entity_types=ENTITY_TYPES,
    workload=workload_support,
    # The inbound columns are written only by the opt-in marketing intake (#1079); canonical exports lack them.
    export_attributes=SUBSCRIPTION_EXPORT_ATTRIBUTES + (
        _text("marketing_lead_id", "Marketing funnel lead the opportunity was opened for"),
        _text("message_id", "marketing_funnel.lead_accepted boundary message received"),
        _text("loss_reason", "Reason the opportunity was lost; null unless lost", nullable=True,
              kind="category"),
    ),
)
