import json
from enum import Enum

from pydantic import BaseModel

from sose.domain.config import DomainConfig, DomainDefinition
from sose.examples.catalog import builtin_catalog

BASE_FIELDS = set(DomainConfig.model_fields)


def test_every_builtin_domain_description_is_json_serializable():
    for definition in builtin_catalog().definitions():
        description = definition.describe_config()
        assert json.dumps(description)
        assert description["name"] == definition.name
        dumped = definition.default_config().model_dump(mode="json")
        defaults = description["defaults"]
        # An opt-in block omitted from the serialized configuration when unset is
        # still described, with default None (DomainDefinition.describe_config).
        assert {name: value for name, value in defaults.items() if name in dumped} == dumped
        fields = definition.config_model.model_fields
        for name in set(defaults) - set(dumped):
            assert defaults[name] is None, (definition.name, name)
            assert fields[name].default is None, (definition.name, name)


def test_every_builtin_domain_description_covers_all_config_fields():
    for definition in builtin_catalog().definitions():
        description = definition.describe_config()
        described = {item["name"] for item in description["parameters"]}
        assert described == set(definition.config_model.model_fields)


def test_every_builtin_domain_description_marks_domain_specific_fields():
    for definition in builtin_catalog().definitions():
        description = definition.describe_config()
        domain_specific = {
            item["name"]
            for item in description["parameters"]
            if item["name"] not in BASE_FIELDS
        }
        assert domain_specific, definition.name


def test_description_preserves_referenced_schema_definitions():
    class Mode(str, Enum):
        normal = "normal"
        urgent = "urgent"

    class Nested(BaseModel):
        threshold: int = 3

    class CustomConfig(DomainConfig):
        start_at: str = "2026-01-01T00:00:00Z"
        mode: Mode = Mode.normal
        nested: Nested = Nested()

    definition = DomainDefinition(
        name="custom",
        description="custom discovery test",
        config_model=CustomConfig,
        build_runtime=lambda persistence, config, now, tick: (None, None),
        seed=lambda persistence, config: None,
    )

    description = definition.describe_config()
    assert "Mode" in description["$defs"]
    assert "Nested" in description["$defs"]

    schemas = {
        item["name"]: item["schema"]
        for item in description["parameters"]
    }
    assert schemas["mode"]["$ref"] == "#/$defs/Mode"
    assert schemas["nested"]["$ref"] == "#/$defs/Nested"


def test_description_uses_aliases_consistently_for_defaults_and_schema():
    from pydantic import Field

    class AliasConfig(DomainConfig):
        start_at: str = "2026-01-01T00:00:00Z"
        internal_name: int = Field(default=7, alias="externalName")

    definition = DomainDefinition(
        name="alias",
        description="alias discovery test",
        config_model=AliasConfig,
        build_runtime=lambda persistence, config, now, tick: (None, None),
        seed=lambda persistence, config: None,
    )

    description = definition.describe_config()
    assert description["defaults"]["externalName"] == 7
    assert "internal_name" not in description["defaults"]

    by_name = {
        item["name"]: item
        for item in description["parameters"]
    }
    assert by_name["externalName"]["default"] == 7


def test_description_prefers_validation_alias_when_serialization_alias_differs():
    from pydantic import Field

    class SplitAliasConfig(DomainConfig):
        start_at: str = "2026-01-01T00:00:00Z"
        internal_name: int = Field(
            default=11,
            validation_alias="inputName",
            serialization_alias="outputName",
        )

    definition = DomainDefinition(
        name="split-alias",
        description="split alias discovery test",
        config_model=SplitAliasConfig,
        build_runtime=lambda persistence, config, now, tick: (None, None),
        seed=lambda persistence, config: None,
    )

    description = definition.describe_config()
    by_name = {
        item["name"]: item
        for item in description["parameters"]
    }

    assert "inputName" in by_name
    assert "outputName" not in by_name
    assert by_name["inputName"]["default"] == 11
    assert description["defaults"]["inputName"] == 11

    parsed = definition.parse_config({"inputName": 17})
    assert parsed.internal_name == 17


def test_builtin_parameter_discovery_exposes_runtime_vs_bootstrap_mutability():
    mro = builtin_catalog().get("mro").describe_config()
    by_name = {
        item["name"]: item
        for item in mro["parameters"]
    }

    assert by_name["tick_step"]["mutability"] == "runtime"
    assert by_name["random_seed"]["mutability"] == "runtime"
    assert by_name["start_at"]["mutability"] == "bootstrap"
    assert by_name["quantity"]["mutability"] == "bootstrap"
    assert by_name["auto_seed_spare_parts"]["mutability"] == "runtime"


def test_runtime_mutable_fields_must_exist_on_config_model():
    import pytest

    class CustomConfig(DomainConfig):
        start_at: str = "2026-01-01T00:00:00Z"

    with pytest.raises(ValueError, match="runtime mutable fields"):
        DomainDefinition(
            name="invalid-mutable",
            description="invalid mutability declaration",
            config_model=CustomConfig,
            build_runtime=lambda persistence, config, now, tick: (None, None),
            seed=lambda persistence, config: None,
            runtime_mutable_fields=frozenset({"does_not_exist"}),
        )
