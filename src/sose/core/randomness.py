from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from enum import StrEnum

from .encoding import encode_deterministic_parts


def scoped_seed(root_seed: int, *scope: object) -> int:
    payload = encode_deterministic_parts(root_seed, *scope)
    digest = hashlib.blake2b(payload, digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=False)


#: The largest derived seed: the tightest ``random_seed`` bound of any domain config
#: (Fleet, ``0 <= random_seed <= 2**63 - 1``), also a signed 64-bit integer.
MAX_DERIVED_SEED = 2**63 - 1


def organization_component_seed(root_seed: int, organization_id: str, component_id: str) -> int:
    """A component's seed derived from its organization's root seed (#943 part 2).

    ``scoped_seed(root_seed, organization_id, component_id) & MAX_DERIVED_SEED``:
    deterministic, distinct per component, and local, so adding or removing a
    sibling changes no other seed. The mask keeps the seed within the tightest
    domain bound (Fleet's ``random_seed`` is at most ``2**63 - 1``); ``scoped_seed``
    itself is unchanged. Opt-in: a composition without a root seed keeps each
    domain's default.
    """
    if type(root_seed) is not int:
        raise TypeError("root_seed must be an int")
    return scoped_seed(root_seed, organization_id, component_id) & MAX_DERIVED_SEED


@dataclass(frozen=True, slots=True)
class RandomSource:
    """Legacy scoped mutable RNG factory retained for compatibility."""

    root_seed: int

    def for_scope(self, *scope: object) -> random.Random:
        return random.Random(scoped_seed(self.root_seed, *scope))


class RNGMode(StrEnum):
    LEGACY = "legacy"
    COUNTER = "counter"


@dataclass(frozen=True, slots=True)
class CounterRandomSource:
    """Stateless random draws keyed by logical stochastic identity."""

    root_seed: int

    def _counter(
        self,
        *,
        stream: str,
        entity_id: object,
        mechanism: str,
        draw_index: int,
    ) -> int:
        if draw_index < 0:
            raise ValueError("draw_index must be non-negative")
        return scoped_seed(
            self.root_seed,
            "counter-v1",
            stream,
            entity_id,
            mechanism,
            draw_index,
        )

    def uniform(
        self,
        *,
        stream: str,
        entity_id: object,
        mechanism: str,
        draw_index: int = 0,
    ) -> float:
        """Return a deterministic U[0, 1) draw for one logical mechanism."""
        value = self._counter(
            stream=stream,
            entity_id=entity_id,
            mechanism=mechanism,
            draw_index=draw_index,
        )
        return (value >> 11) / float(1 << 53)

    def bernoulli(
        self,
        probability: float,
        *,
        stream: str,
        entity_id: object,
        mechanism: str,
        draw_index: int = 0,
    ) -> bool:
        """Threshold one stable latent uniform draw for scenario coherence."""
        if not 0.0 <= probability <= 1.0:
            raise ValueError("probability must be between 0 and 1")
        return (
            self.uniform(
                stream=stream,
                entity_id=entity_id,
                mechanism=mechanism,
                draw_index=draw_index,
            )
            < probability
        )


AnyRandomSource = RandomSource | CounterRandomSource
"""Either RNG model; runtimes accept both so domains can migrate one at a time (#631)."""


def draw_uniform(
    source: AnyRandomSource,
    *,
    stream: str,
    entity_id: object,
    mechanism: str,
    draw_index: int = 0,
    legacy_scope: tuple[object, ...],
) -> float:
    """Draw one U[0, 1) value from either RNG model.

    ``CounterRandomSource`` keys the draw by logical stochastic identity.
    ``RandomSource`` keeps its historical stream: the first ``random()`` of the
    ``legacy_scope`` generator, bit-for-bit as before.
    """
    if isinstance(source, CounterRandomSource):
        return source.uniform(
            stream=stream,
            entity_id=entity_id,
            mechanism=mechanism,
            draw_index=draw_index,
        )
    return source.for_scope(*legacy_scope).random()


def make_random_source(
    root_seed: int,
    *,
    mode: RNGMode | str = RNGMode.COUNTER,
) -> RandomSource | CounterRandomSource:
    """Build the RNG for ``mode``; counter (order-independent) by default since 0.12.0 (#631).

    Pass ``mode=RNGMode.LEGACY`` to replay streams recorded with the legacy RNG.
    """
    resolved = RNGMode(mode)
    if resolved is RNGMode.LEGACY:
        return RandomSource(root_seed)
    return CounterRandomSource(root_seed)
