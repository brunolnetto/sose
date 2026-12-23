"""Bottom-up seed manifest and parent digest (issue #943, part 4).

Provenance, not generation: a manifest records the seeds a run actually used and
never feeds a draw. Randomness flows top-down (``scoped_seed`` name paths);
evidence flows bottom-up, from each component's manifest to a parent digest.

The encoding is documented in ``docs/architecture/seed-map.md``. Both digests are
``sha256:<hex>`` of ``encode_deterministic_parts`` output, which is type-tagged and
length-prefixed, so no seed is ever summed or XOR-ed with another.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from .encoding import encode_deterministic_parts

SeedSource = Literal["domain_default", "explicit", "derived"]
#: ``domain_default``: the domain config's ``random_seed`` default;
#: ``explicit``: a seed the run's configuration set;
#: ``derived``: a seed derived from a parent root seed (#943 part 2,
#: ``sose.core.randomness.organization_component_seed``).
SEED_SOURCES: tuple[str, ...] = ("domain_default", "explicit", "derived")

COMPONENT_MANIFEST_TAG = "sose.seed-manifest.component"
PARENT_MANIFEST_TAG = "sose.seed-manifest.parent"
MANIFEST_VERSION = 1


def _sha256(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _require_identity(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be a nonempty canonical identity")


def _require_seed(value: object, name: str) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an int")


def _require_source(value: object, name: str) -> None:
    if value not in SEED_SOURCES:
        raise ValueError(f"{name} must be one of {SEED_SOURCES}, got {value!r}")


def config_fingerprint(config: Mapping[str, object]) -> str:
    """``sha256:<hex>`` of a JSON-ready config mapping, independent of key order."""

    return _sha256(encode_deterministic_parts(dict(config)))


@dataclass(frozen=True, slots=True)
class ComponentSeedManifest:
    """The seed one run (one component of a composition) actually used."""

    component_id: str
    domain: str
    seed: int
    source: SeedSource
    config_fingerprint: str | None = None

    def __post_init__(self) -> None:
        _require_identity(self.component_id, "component_id")
        _require_identity(self.domain, "domain")
        _require_seed(self.seed, "seed")
        _require_source(self.source, "source")
        if self.config_fingerprint is not None:
            _require_identity(self.config_fingerprint, "config_fingerprint")

    def encoded(self) -> bytes:
        return encode_deterministic_parts(
            COMPONENT_MANIFEST_TAG,
            MANIFEST_VERSION,
            self.component_id,
            self.domain,
            self.seed,
            self.source,
            self.config_fingerprint,
        )

    def digest(self) -> str:
        return _sha256(self.encoded())

    def to_dict(self) -> dict[str, object]:
        return {
            "component_id": self.component_id,
            "domain": self.domain,
            "seed": self.seed,
            "source": self.source,
            "config_fingerprint": self.config_fingerprint,
            "digest": self.digest(),
        }


@dataclass(frozen=True, slots=True)
class ParentSeedManifest:
    """A parent (organization or composition) over its children's manifests.

    ``children`` is stored sorted by ``component_id``. ``root_seed`` and
    ``root_source`` are set when the composition ran with an organization root
    seed (#943 part 2) and stay ``None`` otherwise, which keeps the digest of a
    composition without one unchanged.
    """

    parent_id: str
    children: tuple[ComponentSeedManifest, ...]
    root_seed: int | None = None
    root_source: SeedSource | None = None

    def __post_init__(self) -> None:
        _require_identity(self.parent_id, "parent_id")
        given = tuple(self.children)  # a generator would be consumed by the checks
        if not all(isinstance(child, ComponentSeedManifest) for child in given):
            raise TypeError("children must be ComponentSeedManifest instances")
        children = tuple(sorted(given, key=lambda child: child.component_id))
        if not children:
            raise ValueError("a parent seed manifest needs at least one child")
        ids = [child.component_id for child in children]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate component_id in seed manifest children")
        if (self.root_seed is None) != (self.root_source is None):
            raise ValueError("root_seed and root_source are set together")
        if self.root_seed is not None:
            _require_seed(self.root_seed, "root_seed")
            _require_source(self.root_source, "root_source")
        object.__setattr__(self, "children", children)

    def encoded(self) -> bytes:
        # The children are a mapping component_id -> child digest; the encoder
        # sorts mapping entries by their encoded key, so child order is irrelevant.
        return encode_deterministic_parts(
            PARENT_MANIFEST_TAG,
            MANIFEST_VERSION,
            self.parent_id,
            self.root_seed,
            self.root_source,
            {child.component_id: child.digest() for child in self.children},
        )

    def digest(self) -> str:
        return _sha256(self.encoded())

    def to_dict(self) -> dict[str, object]:
        return {
            "version": MANIFEST_VERSION,
            "parent_id": self.parent_id,
            "root_seed": self.root_seed,
            "root_source": self.root_source,
            "children": [child.to_dict() for child in self.children],
            "digest": self.digest(),
        }


def parent_seed_manifest(
    parent_id: str, children: Iterable[ComponentSeedManifest],
) -> ParentSeedManifest:
    """Compose a parent manifest without a parent root seed."""

    return ParentSeedManifest(parent_id=parent_id, children=tuple(children))
