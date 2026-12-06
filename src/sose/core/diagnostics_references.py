"""Missing-definition checks of runtime diagnostics (#857).

Definitions carry no owner: they are global. A record names a definition by
name, and an unknown name is a ``*.definition_missing`` issue of whichever view
(owner-attributed or unattributed) holds the record.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

Issue = tuple[str, str]
"""An issue's ``(code, message)``; ``sose.core.diagnostics`` wraps it."""


def _append_missing_reference_issues(
    issues: list[Issue],
    records: Iterable[Any],
    known_references: set[str],
    *,
    code: str,
    reference_of: Callable[[Any], str],
    message_of: Callable[[Any, str], str],
) -> None:
    """Append one issue for every record whose referenced definition is absent."""

    for record in records:
        reference = reference_of(record)
        if reference not in known_references:
            issues.append((code, message_of(record, reference)))


def _append_resource_reference_issues(
    issues: list[Issue],
    *,
    resource_definitions,
    resource_demands,
    resource_reservations,
    resource_release_intents,
) -> None:
    resource_names = {definition.name for definition in resource_definitions}
    _append_missing_reference_issues(
        issues,
        resource_demands,
        resource_names,
        code="resource.definition_missing",
        reference_of=lambda demand: demand.resource_name,
        message_of=lambda demand, name: (
            f"resource demand {demand.request_id} references unknown resource {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        resource_reservations,
        resource_names,
        code="resource.definition_missing",
        reference_of=lambda reservation: reservation.resource_name,
        message_of=lambda reservation, name: (
            f"resource reservation {reservation.reservation_id} references unknown resource {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        resource_release_intents,
        resource_names,
        code="resource.definition_missing",
        reference_of=lambda intent: intent.resource_name,
        message_of=lambda intent, name: (
            f"resource release intent {intent.intent_id} references unknown resource {name}"
        ),
    )


def _append_store_reference_issues(
    issues: list[Issue],
    *,
    store_definitions,
    store_items,
    store_put_intents,
    store_get_requests,
    store_get_results,
) -> None:
    store_names = {definition.name for definition in store_definitions}
    _append_missing_reference_issues(
        issues,
        store_items,
        store_names,
        code="store.definition_missing",
        reference_of=lambda item: item.store_name,
        message_of=lambda item, name: f"store item {item.item_id} references unknown store {name}",
    )
    _append_missing_reference_issues(
        issues,
        store_put_intents,
        store_names,
        code="store.definition_missing",
        reference_of=lambda intent: intent.store_name,
        message_of=lambda intent, name: (
            f"store put intent {intent.item_id} references unknown store {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        store_get_requests,
        store_names,
        code="store.definition_missing",
        reference_of=lambda request: request.store_name,
        message_of=lambda request, name: (
            f"store get request {request.request_id} references unknown store {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        store_get_results,
        store_names,
        code="store.definition_missing",
        reference_of=lambda result: result.store_name,
        message_of=lambda result, name: (
            f"store get result {result.request_id} references unknown store {name}"
        ),
    )


def _append_container_reference_issues(
    issues: list[Issue],
    *,
    container_definitions,
    container_states,
    container_operation_intents,
    container_operation_results,
) -> None:
    container_names = {definition.name for definition in container_definitions}
    _append_missing_reference_issues(
        issues,
        container_states,
        container_names,
        code="container.definition_missing",
        reference_of=lambda state: state.name,
        message_of=lambda state, name: f"container state {name} has no definition",
    )
    _append_missing_reference_issues(
        issues,
        container_operation_intents,
        container_names,
        code="container.definition_missing",
        reference_of=lambda intent: intent.container_name,
        message_of=lambda intent, name: (
            f"container intent {intent.request_id} references unknown container {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        container_operation_results,
        container_names,
        code="container.definition_missing",
        reference_of=lambda result: result.container_name,
        message_of=lambda result, name: (
            f"container result {result.request_id} references unknown container {name}"
        ),
    )


def _append_preemptive_reference_issues(
    issues: list[Issue],
    *,
    preemptive_definitions,
    preemptive_demands,
    preemptive_reservations,
    preemptive_release_intents,
) -> None:
    preemptive_names = {definition.name for definition in preemptive_definitions}
    _append_missing_reference_issues(
        issues,
        preemptive_demands,
        preemptive_names,
        code="preemptive.definition_missing",
        reference_of=lambda demand: demand.resource_name,
        message_of=lambda demand, name: (
            f"preemptive demand {demand.request_id} references unknown resource {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        preemptive_reservations,
        preemptive_names,
        code="preemptive.definition_missing",
        reference_of=lambda reservation: reservation.resource_name,
        message_of=lambda reservation, name: (
            f"preemptive reservation {reservation.reservation_id} references "
            f"unknown resource {name}"
        ),
    )
    _append_missing_reference_issues(
        issues,
        preemptive_release_intents,
        preemptive_names,
        code="preemptive.definition_missing",
        reference_of=lambda intent: intent.resource_name,
        message_of=lambda intent, name: (
            f"preemptive release intent {intent.intent_id} references unknown resource {name}"
        ),
    )


def reference_issues(
    definitions: Mapping[str, tuple[Any, ...]],
    records: Mapping[str, tuple[Any, ...]],
) -> list[Issue]:
    """Missing-definition issues of ``records`` against the global ``definitions``."""
    issues: list[Issue] = []
    _append_resource_reference_issues(
        issues,
        resource_definitions=definitions["resource"],
        resource_demands=records["resource_demands"],
        resource_reservations=records["resource_reservations"],
        resource_release_intents=records["resource_release_intents"],
    )
    _append_store_reference_issues(
        issues,
        store_definitions=definitions["store"],
        store_items=records["store_items"],
        store_put_intents=records["store_put_intents"],
        store_get_requests=records["store_get_requests"],
        store_get_results=records["store_get_results"],
    )
    _append_container_reference_issues(
        issues,
        container_definitions=definitions["container"],
        container_states=records["container_states"],
        container_operation_intents=records["container_operation_intents"],
        container_operation_results=records["container_operation_results"],
    )
    _append_preemptive_reference_issues(
        issues,
        preemptive_definitions=definitions["preemptive"],
        preemptive_demands=records["preemptive_resource_demands"],
        preemptive_reservations=records["preemptive_resource_reservations"],
        preemptive_release_intents=records["preemptive_resource_release_intents"],
    )
    return issues
