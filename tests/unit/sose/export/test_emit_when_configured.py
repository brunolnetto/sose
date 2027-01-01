"""#1067: the ``when_observed`` columns a run's configuration turns on."""
from __future__ import annotations

import pytest

from sose.examples.catalog import metric_domain_catalog
from sose.examples.logistics.definition import definition as logistics
from sose.examples.logistics.intake_chart import READING
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.warehouse_management.definition import definition as warehouse
from sose.export import AttributeColumn, ExportContractError
from sose.export.attributes import ALWAYS, WHEN_OBSERVED, emitted_when_configured

SIZE = AttributeColumn("case", "size", "integer")
ACCOUNT = AttributeColumn("case", "account_id", "string", nullable=True, emit=WHEN_OBSERVED)


def test_a_configured_column_is_emitted_always_and_the_others_keep_their_mode():
    columns = emitted_when_configured((SIZE, ACCOUNT), [("case", "account_id")])
    assert [c.emit for c in columns] == [ALWAYS, ALWAYS]
    assert columns[1].nullable and columns[1].name == "account_id"
    assert emitted_when_configured((SIZE, ACCOUNT), ()) == (SIZE, ACCOUNT)


@pytest.mark.parametrize("key", [("case", "size"), ("case", "missing")])
def test_a_key_that_names_no_when_observed_column_is_refused(key):
    with pytest.raises(ExportContractError, match="not declared emit='when_observed'"):
        emitted_when_configured((SIZE, ACCOUNT), [key])


def _always(definition, config, *, workload: bool = True) -> set[tuple[str, str]]:
    before = {(c.entity_type, c.name) for c in definition.export_attributes if c.emit == WHEN_OBSERVED}
    columns = definition.export_attributes_for(definition.parse_config(config), workload=workload)
    return {(c.entity_type, c.name) for c in columns if c.emit == ALWAYS} & before


def test_a_definition_without_the_hook_keeps_its_declarations():
    product_usage = metric_domain_catalog().get("product_usage")
    assert product_usage.configured_columns is None
    config = product_usage.default_config()
    assert product_usage.export_attributes_for(config) is product_usage.export_attributes


def test_the_domains_turn_on_the_columns_of_their_configured_features():
    storefront = metric_domain_catalog().get("storefront")
    assert _always(storefront, {}) == set()
    assert _always(storefront, {"delivery_promise": {}, "accounts": {"size": 2}}) == {
        (ORDER, "promised_delivery_at"), (ORDER, "account_id"), (SESSION, "account_id")}
    leave = {"size": 2, "closure_probability": 0.5, "closed_account_visits": "leave"}
    assert (SESSION, "closed_account_id") in _always(storefront, {"accounts": leave})
    # Read by workload mode only: a canonical run with the blocks set turns on nothing.
    assert _always(storefront, {"delivery_promise": {}, "accounts": leave}, workload=False) == set()
    assert _always(logistics, {}) == set()
    exceptions = {"fulfillment_intake": {"route_exceptions": {"probability": 0.5}}}
    assert _always(logistics, exceptions) == _always(logistics, exceptions, workload=False) == {(READING, "reason")}
    assert _always(warehouse, {}) == set()
