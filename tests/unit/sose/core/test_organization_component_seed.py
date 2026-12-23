"""Organization root seed derivation (#943 part 2): opt-in, deterministic, local."""

from __future__ import annotations

import pytest

from sose.core.randomness import organization_component_seed, scoped_seed


def test_derivation_is_the_documented_scoped_seed() -> None:
    assert organization_component_seed(7, "org", "a") == scoped_seed(7, "org", "a")


def test_same_root_gives_the_same_seeds() -> None:
    assert organization_component_seed(7, "org", "a") == organization_component_seed(7, "org", "a")


def test_components_organizations_and_roots_get_distinct_seeds() -> None:
    seeds = {
        organization_component_seed(root, org, component)
        for root in (7, 8) for org in ("org", "org2") for component in ("a", "b", "c")
    }
    assert len(seeds) == 12


def test_golden_seeds() -> None:
    # Pinned literals: a change to the derivation or to encoding.py must fail here.
    assert organization_component_seed(7, "org", "a") == 0x983EECA646BFA617
    assert organization_component_seed(7, "org", "b") == 0x1243A77BFA8A9A6B


@pytest.mark.parametrize("root", [True, "7", 7.0, None])
def test_root_seed_must_be_an_int(root) -> None:
    with pytest.raises(TypeError, match="root_seed"):
        organization_component_seed(root, "org", "a")
