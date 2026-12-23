"""Seed manifest and parent digest encoding (#943 part 4)."""

from __future__ import annotations

import hashlib

import pytest

from sose.core.encoding import encode_deterministic_parts
from sose.core.seed_manifest import (
    ComponentSeedManifest,
    ParentSeedManifest,
    config_fingerprint,
    parent_seed_manifest,
)


def _child(component_id: str, seed: int = 42, source: str = "domain_default", **kw) -> ComponentSeedManifest:
    return ComponentSeedManifest(component_id=component_id, domain="d", seed=seed, source=source, **kw)


def test_identical_manifests_give_identical_digests() -> None:
    first = parent_seed_manifest("org", [_child("a"), _child("b", 7, "explicit")])
    second = parent_seed_manifest("org", [_child("a"), _child("b", 7, "explicit")])
    assert first == second
    assert first.digest() == second.digest()
    assert first.digest().startswith("sha256:")


def test_changing_one_child_seed_changes_the_parent_digest() -> None:
    base = parent_seed_manifest("org", [_child("a"), _child("b")])
    changed = parent_seed_manifest("org", [_child("a"), _child("b", 43, "explicit")])
    assert base.digest() != changed.digest()


@pytest.mark.parametrize(
    "change",
    [
        {"source": "explicit"},
        {"config_fingerprint": "sha256:00"},
        {"domain": "other"},
        {"component_id": "b"},
    ],
)
def test_every_child_field_reaches_the_digest(change: dict) -> None:
    fields = {"component_id": "a", "domain": "d", "seed": 42, "source": "domain_default"}
    assert ComponentSeedManifest(**fields).digest() != ComponentSeedManifest(**{**fields, **change}).digest()


def test_parent_id_reaches_the_digest() -> None:
    assert parent_seed_manifest("org", [_child("a")]).digest() != parent_seed_manifest("org2", [_child("a")]).digest()


def test_children_may_be_a_generator() -> None:
    parent = ParentSeedManifest("org", (child for child in [_child("b"), _child("a")]))
    assert [child.component_id for child in parent.children] == ["a", "b"]
    assert parent.digest() == parent_seed_manifest("org", [_child("a"), _child("b")]).digest()


def test_child_order_does_not_change_the_parent_digest() -> None:
    children = [_child("a"), _child("b", 1, "explicit"), _child("c", 2, "derived")]
    forward = ParentSeedManifest("org", tuple(children))
    backward = ParentSeedManifest("org", tuple(reversed(children)))
    assert forward.children == backward.children
    assert forward.digest() == backward.digest()
    assert [child["component_id"] for child in forward.to_dict()["children"]] == ["a", "b", "c"]


def test_documented_encoding() -> None:
    child = _child("a", config_fingerprint="sha256:ab")
    child_bytes = encode_deterministic_parts(
        "sose.seed-manifest.component", 1, "a", "d", 42, "domain_default", "sha256:ab",
    )
    assert child.digest() == "sha256:" + hashlib.sha256(child_bytes).hexdigest()
    parent = parent_seed_manifest("org", [child])
    parent_bytes = encode_deterministic_parts(
        "sose.seed-manifest.parent", 1, "org", None, None, {"a": child.digest()},
    )
    assert parent.digest() == "sha256:" + hashlib.sha256(parent_bytes).hexdigest()


def test_golden_digests() -> None:
    # Pinned literals: a change to the manifest encoding or to encoding.py must fail here.
    child = _child("a", config_fingerprint="sha256:ab")
    assert child.digest() == "sha256:baa1c91b63d3a8f367b7c375d807122c96e08f2d4ac7cbd404a5dac2d62c8209"
    assert parent_seed_manifest("org", [child]).digest() == (
        "sha256:19ec9641a790b706a890ab4d4567b475b32daf12b38c344b892b1d86ed653c4d"
    )


def test_parent_root_seed_reaches_the_digest() -> None:
    children = (_child("a", 9, "derived"),)
    without = ParentSeedManifest("org", children)
    with_root = ParentSeedManifest("org", children, root_seed=5, root_source="explicit")
    assert without.digest() != with_root.digest()
    assert with_root.to_dict()["root_seed"] == 5


def test_config_fingerprint_ignores_key_order() -> None:
    assert config_fingerprint({"a": 1, "b": [2]}) == config_fingerprint({"b": [2], "a": 1})
    assert config_fingerprint({"a": 1}) != config_fingerprint({"a": 2})


def test_child_to_dict() -> None:
    child = _child("a")
    assert child.to_dict() == {
        "component_id": "a", "domain": "d", "seed": 42, "source": "domain_default",
        "config_fingerprint": None, "digest": child.digest(),
    }


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"component_id": " a"}, ValueError),
        ({"domain": ""}, ValueError),
        ({"seed": True}, TypeError),
        ({"seed": "42"}, TypeError),
        ({"source": "guessed"}, ValueError),
        ({"config_fingerprint": ""}, ValueError),
    ],
)
def test_child_validation(fields: dict, error: type[Exception]) -> None:
    base = {"component_id": "a", "domain": "d", "seed": 42, "source": "domain_default"}
    with pytest.raises(error):
        ComponentSeedManifest(**{**base, **fields})


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"children": ()}, ValueError),
        ({"children": ("a",)}, TypeError),
        ({"children": (_child("a"), _child("a", 1, "explicit"))}, ValueError),
        ({"root_seed": 1}, ValueError),
        ({"root_source": "explicit"}, ValueError),
        ({"root_seed": 1.0, "root_source": "explicit"}, TypeError),
        ({"root_seed": 1, "root_source": "nope"}, ValueError),
        ({"parent_id": ""}, ValueError),
    ],
)
def test_parent_validation(kwargs: dict, error: type[Exception]) -> None:
    base = {"parent_id": "org", "children": (_child("a"),)}
    with pytest.raises(error):
        ParentSeedManifest(**{**base, **kwargs})


def test_golden_digest_with_a_root_seed() -> None:
    # A composition run with an organization root seed (#943 part 2); the golden
    # digests above, without one, are unchanged by it.
    child = _child("a", 0x183EECA646BFA617, "derived", config_fingerprint="sha256:ab")
    assert child.digest() == "sha256:1311031c729f446d2113471226c69a27134286eba315368e8c72bd0b4ec19484"
    parent = ParentSeedManifest("org", (child,), root_seed=7, root_source="explicit")
    assert parent.digest() == "sha256:202dbcc605bc5d7f46b9d9aa0454d35a66c85f9c2a5720beea42af2f8b29f0ad"
    assert parent.to_dict()["root_seed"] == 7
    assert parent.to_dict()["root_source"] == "explicit"
