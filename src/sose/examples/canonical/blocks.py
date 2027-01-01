"""Canonicals as building blocks of domains (ADR-0025 §1, #1093).

A :class:`CanonicalBlock` is one canonical mechanism that a host domain embeds by
delegation: the host registers the block's entity types, calls its ``seed`` at the
end of its own seed, drives its ``port`` from its own reconcile steps and calls its
``reconcile`` once per tick. The block never reads host entities, and the host
reaches the block's stores only through the port.

:class:`Namespace` names every entity type, key, store, resource, request id, item
id and action item of one block. ``Namespace(None)`` is the standalone canonical:
its names are the legacy literals (:data:`LEGACY_NAMES`), so a standalone canonical
rebuilt on its block keeps its bytes (ADR-0025 §3). ``Namespace(prefix)`` gives
``f"{prefix}__{local}"``; the prefix is the host config field that holds the
block's config, and it never contains ``__``, so no embedded name equals a legacy
one and ``__`` appears only as the separator.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from sose.api import EntityType
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.runtime import ResourceDefinition, StoreDefinition
from sose.core.stores import DurableStoreManager
from sose.domain.config import AttributeColumn, DomainDefinition

from .common import (
    ACTION_STORE,
    ORIGIN,
    CanonicalCase,
    CanonicalCaseChart,
    CanonicalConfig,
    build_runtime,
    resolve_tick_action,
)

PREFIX_PATTERN = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")
SEPARATOR = "__"

# The literals of the standalone canonicals (ADR-0025, Context). Every other local
# name (``buffer``, ``fork-0``, ``consumer-0``, ...) is its own legacy literal.
LEGACY_NAMES: Mapping[str, str] = {
    "actions": ACTION_STORE,
    "case": "canonical_case",
    "buffer": "buffer",
    "abandoned": "abandoned",
    "completed_operations": "completed_operations",
    "barber": "barber",
    "reader_slots": "reader_slots",
    "writer_gate": "writer_gate",
}
LEGACY_ROOT = "canonical"


@dataclass(frozen=True, slots=True)
class Namespace:
    """The names of one block: legacy literals for ``None``, ``prefix__local`` otherwise."""

    prefix: str | None = None

    def __post_init__(self) -> None:
        if self.prefix is not None and PREFIX_PATTERN.fullmatch(self.prefix) is None:
            raise ValueError(
                f"block prefix {self.prefix!r} must match {PREFIX_PATTERN.pattern} "
                "(a letter first, no '__')"
            )

    @property
    def root(self) -> str:
        """The first part of every key of the block."""
        return LEGACY_ROOT if self.prefix is None else self.prefix

    def name(self, local: str) -> str:
        if self.prefix is None:
            return LEGACY_NAMES.get(local, local)
        return f"{self.prefix}{SEPARATOR}{local}"

    def key(self, kind: str) -> tuple[str, str]:
        return (self.root, kind)

    def action_item(self, kind: str, tick: int) -> str:
        """The action store item of one logical tick: ``{kind}:tick:{n}`` standalone."""
        return f"{kind if self.prefix is None else self.name(kind)}:tick:{tick}"


class CanonicalBlockConfig(BaseModel):
    """The mechanism parameters of one block: never the grid or ``random_seed``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    def block(self, prefix: str | None) -> CanonicalBlock:
        """The block this config parameterizes, named by ``prefix``."""
        raise NotImplementedError(f"{type(self).__name__} names no block factory")


Definitions = Callable[[Any], tuple[Any, ...]]
Driver = Callable[..., None]


def _no_definitions(_config) -> tuple[()]:
    return ()


@dataclass(frozen=True, slots=True)
class CanonicalBlock:
    """One canonical mechanism, embeddable by delegation (ADR-0025 §1)."""

    kind: str
    namespace: Namespace
    config_model: type[CanonicalBlockConfig]
    port_factory: Callable[..., Any]
    case_attributes: Callable[[Any], dict[str, object]]
    tick: Driver | None = None
    stores: Definitions = _no_definitions
    resources: Definitions = _no_definitions
    case_chart: type = CanonicalCaseChart
    extra_entity_types: tuple[EntityType, ...] = ()
    # Declared export columns of the block's entity types, for the host's definition (§5).
    export_attributes: tuple[AttributeColumn, ...] = ()

    @property
    def stream_scope(self) -> tuple[str, str]:
        """Every draw of the block uses a scoped counter stream under this scope."""
        return self.namespace.key(self.kind)

    @property
    def case_type(self) -> str:
        return self.namespace.name("case")

    @property
    def action_store(self) -> str:
        return self.namespace.name("actions")

    @property
    def case_id(self) -> str:
        return deterministic_id("entity", self.case_type, *self.namespace.key(self.kind))

    @property
    def entity_types(self) -> tuple[EntityType, ...]:
        return (EntityType(self.case_type, self.case_chart), *self.extra_entity_types)

    def store_definitions(self, config) -> tuple[StoreDefinition, ...]:
        return tuple(self.stores(config))

    def resource_definitions(self, config) -> tuple[ResourceDefinition, ...]:
        return tuple(self.resources(config))

    def names(self, config) -> dict[str, str]:
        """Every global name of the block, mapped to what it names."""
        names = {entry.name: "entity type" for entry in self.entity_types}
        names.update({entry.name: "store" for entry in self.store_definitions(config)})
        names[self.action_store] = "store"
        names.update({entry.name: "resource" for entry in self.resource_definitions(config)})
        return names

    def _define_resources(self, persistence, config, skip: frozenset[str]) -> None:
        known = {definition.name for definition in persistence.resource_definitions()} | skip
        resources = [
            entry for entry in self.resource_definitions(config) if entry.name not in known
        ]
        if resources:
            with persistence.transaction() as uow:
                for entry in resources:
                    uow.save_resource_definition(entry)

    def seed(
        self, persistence, context, config, *, owner_id: str, skip: frozenset[str] = frozenset()
    ):
        """Define the block's absent stores and resources, then create its case in ``context``."""
        del owner_id  # the case belongs to the context's owner; kept for the host's call shape
        self._define_resources(persistence, config, skip)
        stores = DurableStoreManager(persistence)
        for entry in (*self.store_definitions(config), StoreDefinition(self.action_store)):
            defined = {definition.name for definition in persistence.store_definitions()}
            if entry.name not in defined | skip:
                stores.define(entry)
        case = context.entities.create(
            CanonicalCase,
            key=self.namespace.key(self.kind),
            entity_type=self.case_type,
            state="ready",
            attributes={"canonical": self.kind, **self.case_attributes(config)},
        )
        with persistence.transaction() as uow:
            uow.save_entity(case)
        return case

    def port(self, persistence, engine, backend, config=None):
        """The typed operations a host drives; ``config`` defaults to the block's defaults."""
        config = self.config_model() if config is None else config
        return self.port_factory(self, persistence, engine, backend, config)

    def reconcile(
        self, persistence, engine, backend, config, *, driver: Driver | None = None
    ) -> None:
        """One tick: the mechanism's own step, then ``driver`` (the standalone's synthetic one).

        The case is found by its deterministic key. A mechanism whose state changes
        only through its port (a buffer, a resource) has no step of its own.
        """
        persistence = entity_reads_of(persistence)
        current = persistence.entity(self.case_type, self.case_id)
        for step in (self.tick, driver):
            if step is not None:
                step(self, persistence, engine, backend, config, current)

    def resolve_action(self, persistence, engine, backend, candidate: str) -> str:
        """Bind this tick's action durably before side effects."""
        return resolve_tick_action(
            persistence,
            backend,
            canonical=self.kind,
            logical_tick=engine.context.clock.tick,
            candidate=candidate,
            requested_at=engine.context.clock.now,
            store=self.action_store,
            item_id=self.namespace.action_item(self.kind, engine.context.clock.tick),
        )

    def transition(self, engine, case, event: str) -> None:
        command = engine.context.commands.create(
            event,
            target=case,
            correlation_id=case.id,
            key=(self.namespace.root, case.id, event),
        )
        engine.dispatch(command)


def host_blocks(config) -> dict[str, CanonicalBlock]:
    """The blocks a host config sets, by field: the field name is the prefix."""
    return {
        field: value.block(field)
        for field in type(config).model_fields
        if isinstance(value := getattr(config, field), CanonicalBlockConfig)
    }


def check_collisions(host_names: Iterable[str], config) -> dict[str, CanonicalBlock]:
    """Raise ``ValueError`` naming the field whose block reuses a host or block name."""
    owners = {name: "the host" for name in host_names}
    blocks = host_blocks(config)
    for field, block in blocks.items():
        for name in block.names(getattr(config, field)):
            if name in owners:
                raise ValueError(
                    f"block field {field!r}: name {name!r} collides with {owners[name]}"
                )
            owners[name] = f"block field {field!r}"
    return blocks


def block_config(block: CanonicalBlock, config) -> CanonicalBlockConfig:
    """The block's config read from a standalone config's fields of the same name."""
    return block.config_model.model_validate(
        {field: getattr(config, field) for field in block.config_model.model_fields}
    )


def _skipped(
    block: CanonicalBlock, persistence, config, empty_check: frozenset[str]
) -> frozenset[str]:
    skip: set[str] = set()
    if "stores" in empty_check and persistence.store_definitions():
        skip.update(entry.name for entry in block.store_definitions(config))
    if "resources" in empty_check and persistence.resource_definitions():
        skip.update(entry.name for entry in block.resource_definitions(config))
    return frozenset(skip)


def standalone_definition(
    block: CanonicalBlock,
    config_model: type[CanonicalConfig],
    *,
    driver: Driver,
    description: str,
    empty_check: frozenset[str],
) -> DomainDefinition:
    """A standalone canonical over ``block`` (ADR-0025 §3), byte for byte as before.

    The wrapper keeps the empty-persistence check of the kinds in ``empty_check``
    (``"stores"``, ``"resources"``: defined only on a persistence that has none), the
    synthetic ``driver``, which calls the block's port, and ``seed_case``'s own context at ``ORIGIN`` with
    the default config, which the block's ``seed`` receives.
    """

    def seed(persistence, config, *, owner_id: str):
        mechanism = block_config(block, config)
        skip = _skipped(block, persistence, mechanism, empty_check)
        context, _ = build_runtime(persistence, CanonicalConfig(), ORIGIN, 0, owner_id=owner_id)
        return block.seed(persistence, context, mechanism, owner_id=owner_id, skip=skip)

    def reconcile(persistence, engine, backend, config, case) -> None:
        del case  # the block finds its case by its deterministic key
        if config.enabled:
            block.reconcile(
                persistence, engine, backend, block_config(block, config), driver=driver
            )

    return DomainDefinition(
        name=block.kind,
        kind="canonical",
        description=description,
        config_model=config_model,
        build_runtime=build_runtime,
        seed=seed,
        reconcile_tick=reconcile,
        runtime_mutable_fields=frozenset({"tick_step", "random_seed", "enabled"}),
    )


__all__ = [
    "LEGACY_NAMES",
    "PREFIX_PATTERN",
    "CanonicalBlock",
    "CanonicalBlockConfig",
    "Namespace",
    "block_config",
    "check_collisions",
    "host_blocks",
    "standalone_definition",
]
