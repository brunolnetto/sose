"""Leasing one known boundary delivery (#1042), split from ``sose.composition.boundary``.

``claim_next`` scans every delivery to choose the next one; an intake that already
holds the delivery it wants leases it by identity, with the same checks.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .boundary_claims import delivery_claimable, validate_claim_request
from .boundary_scope import OrganizationClaimScope, message_in_claim_scope
from .model import BoundaryDelivery, BoundaryLease, BoundaryMessage, DeliveryStatus

if TYPE_CHECKING:
    from sose.persistence.base import UnitOfWork


class _BoundaryDeliveryClaimMixin:
    """``claim_delivery`` and the claim steps ``BoundaryService.claim_next`` shares."""

    def claim_delivery(
        self,
        *,
        delivery_id: str,
        owner_id: str,
        now: datetime,
        lease_duration: timedelta,
        destination_domain: str | None = None,
        accepted_contracts: frozenset[tuple[str, int]] | None = None,
    ) -> BoundaryLease | None:
        """Lease one known delivery, with the checks of :meth:`claim_next` (#1042).

        Reads that one delivery instead of every delivery. A published message
        has exactly one delivery (``BoundaryDelivery.pending``), so this leases
        what ``claim_next(message_id=...)`` of its message leases. Never leases
        an organization-scoped (v2) delivery.
        """
        if not isinstance(delivery_id, str) or not delivery_id:
            raise ValueError("delivery_id must be a nonempty string")
        validate_claim_request(
            owner_id=owner_id, destination_domain=destination_domain,
            message_id=None, correlation_id=None,
            lease_duration=lease_duration, accepted_contracts=accepted_contracts,
        )
        with self._transaction() as uow:
            current = uow.get_boundary_delivery(delivery_id)
            if current is None or not delivery_claimable(
                current, now=now, message_id=None, destination_domain=destination_domain,
                accepted_contracts=accepted_contracts,
            ) or self._claimable_message(uow, current, None, None) is None:
                return None
            return self._grant(uow, current, owner_id=owner_id, now=now, lease_duration=lease_duration)

    def _claimable_message(
        self, uow: UnitOfWork, delivery: BoundaryDelivery, correlation_id: str | None,
        organization_scope: OrganizationClaimScope | None,
    ) -> BoundaryMessage | None:
        """The delivery's message when the checks that read it let it be claimed."""
        message = uow.get_boundary_message(delivery.message_id)
        if message is None:
            raise RuntimeError(
                f"boundary delivery missing message: {delivery.delivery_id}"
            )
        if correlation_id is not None and message.correlation_id != correlation_id:
            return None
        if not message_in_claim_scope(message, organization_scope):
            return None
        if not self._causal_predecessor_applied(message, uow):
            return None
        return message

    @staticmethod
    def _grant(
        uow: UnitOfWork, current: BoundaryDelivery, *, owner_id: str, now: datetime,
        lease_duration: timedelta,
    ) -> BoundaryLease:
        claimed = replace(
            current,
            status=DeliveryStatus.CLAIMED,
            attempts=current.attempts + 1,
            claim_owner_id=owner_id,
            claim_epoch=current.claim_epoch + 1,
            claimed_at=now,
            lease_expires_at=now + lease_duration,
            consumed_at=None,
            consumer_effect_id=None,
            last_error=None,
        )
        uow.save_boundary_delivery(claimed)
        return BoundaryLease(
            delivery_id=claimed.delivery_id,
            message_id=claimed.message_id,
            owner_id=owner_id,
            epoch=claimed.claim_epoch,
            lease_expires_at=claimed.lease_expires_at,
        )
