# SOSE — Inventário de organizações, domínios, entidades e fronteiras (v1)

> Gerado do código (#1076, epic #1075). `organization-inventory.v1.json` é o resultado
> versionado, e o bloco gerado abaixo é a sua renderização. Ninguém edita os dois à mão.
> O teste `tests/unit/sose/architecture/test_organization_inventory.py` regenera o
> inventário e exige os mesmos bytes, no modelo do [mapa de seeds](seed-map.md).

Regenerar depois de acrescentar um tipo de entidade, um opt-in, um contrato de fronteira,
uma intake ou uma organização:

```
python -c "from tests.support.organization_inventory import write; write()"
```

## Método, por fonte

| Fonte | Como o gerador a lê |
|---|---|
| Definições | Todas as `DomainDefinition` de `builtin_catalog` e `metric_domain_catalog`, e toda `DomainDefinition` de módulo em `sose.examples` que nenhum catálogo registra (`catalog: none`, hoje `fleet_management`). |
| Tipos de entidade base | O `build_runtime` de cada definição roda uma vez, com a configuração padrão, sobre uma `MemoryPersistence` vazia; os tipos são os que o `DomainRegistry` do runtime guarda. `registered_entity_types` não serve: a maioria dos domínios o deixa vazio. |
| Tipo de workload | `definition.workload.case_entity_type`, registrado só por jobs de workload. |
| Tipos opt-in | Para cada campo da configuração com padrão `None` (um bloco opt-in), o runtime é montado de novo com o campo ligado: `Model.model_construct()` quando o campo é um modelo (sem validação, só os padrões), senão uma sentinela. Os tipos que aparecem ficam atribuídos à opção. Opt-ins aninhados de um modelo são sondados do mesmo jeito (`network.count_calendars`). |
| Contratos de fronteira | Todo módulo de `sose.examples` que declara um `*CONTRACT_NAME` com `CONTRACT_VERSION`. O produtor é `SOURCE_DOMAIN` (senão `DOMAIN`) e o destino padrão é `DESTINATION`. Um consumidor é um módulo de outro pacote de domínio com uma tupla `(nome, versão)` desse contrato no nível do módulo (as intakes leem as entregas com ela). Um destino sem esse módulo fica `published_only`. |
| Organizações | Componentes e fronteiras exigidas vêm da [matriz](canonical-domain-organization-matrix.md) (`organizations` e `integrated_organizations`). As fronteiras existentes são as arestas de contrato entre dois componentes, mais os registros dos fluxos compostos da própria organização. Uma fronteira exigida falta quando nenhuma aresta consumida liga o seu produtor ao seu consumidor. |

**Dois fatos separados por organização.**

- `boundary_coverage` (`none`, `partial` ou `complete`): quantas fronteiras exigidas têm uma aresta consumida entre componentes. Diz que os contratos tipados existem no código, não que algo os compõe: as intakes p2p↔warehouse_management, por exemplo, só rodam dentro de `CommerceOrganization`.
- `executable` (`none` ou `end_to_end`): `end_to_end` só quando a matriz nomeia uma classe runner que existe e cujos componentes são os da organização, isto é, quando um runner de fato compõe a organização.

Nenhum dos dois é admissão (#494–#496) nem muda OD-5a.

**Guardas do teste.** Além dos bytes, o teste falha quando um tipo de entidade de
`sose.examples` (toda instância de `EntityType` cujo chart mora lá) não está no inventário,
quando um módulo de `sose.examples` cria `BoundaryMessage` sem declarar `CONTRACT_NAME`, quando um módulo que importa `due_deliveries` ou `lease_delivery` de `boundary_handoff` não é detectado como consumidor (uma tupla de contrato dentro de função, por exemplo), ou
quando um item do inventário sumiu do código.

<!-- BEGIN GENERATED from organization-inventory.v1.json -->

## Counts

Matrix `1.3.0`: 37 definitions, 183 entity types, 18 boundary contracts, 12 organizations (boundary coverage: none 4, partial 6, complete 2; executable: none 10, end_to_end 2).

## Domains

| Domain | Kind | Catalog | Base entity types | Workload type | Opt-in types | Produces | Consumes |
|---|---|---|---|---|---|---|---|
| `airports` | domain | builtin | `airport_baggage_flow`, `airport_departure_slot`, `airport_flight_turnaround`, `airport_gate_assignment`, `airport_ground_service_task` | — | — | — | — |
| `audit_capa_complaints` | domain | metric | `acc_audit`, `acc_capa`, `acc_complaint`, `acc_finding` | `acc_workload_complaint` | — | — | — |
| `aviation` | domain | builtin | `aviation_aircraft`, `aviation_crew_assignment`, `aviation_flight`, `aviation_inspection`, `aviation_maintenance_work_order`, `aviation_part_demand` | — | — | `mro.maintenance_requested.v1` | `mro.maintenance_completed.v1` |
| `cards_payments` | domain | builtin | `card_payment`, `payment_dispute` | — | — | `billing.payment_outcome.v1` | `billing.payment_requested.v1` |
| `construction` | domain | builtin | `construction_activity`, `construction_inspection` | — | — | — | — |
| `credit_loans` | domain | builtin | `credit_decision`, `delinquency_case`, `loan`, `loan_application`, `loan_collection_case`, `loan_installment`, `loan_payment`, `loan_restructure` | — | — | — | — |
| `dining_philosophers` | canonical | builtin | `canonical_case` | — | — | — | — |
| `energy_utilities` | domain | builtin | `utility_dr_event`, `utility_dr_participation`, `utility_meter`, `utility_meter_reading`, `utility_outage`, `utility_service_point` | — | — | — | — |
| `field_service` | domain | builtin | `field_appointment`, `field_technician`, `field_visit_occurrence`, `field_work_order` | — | — | — | — |
| `fleet_management` | domain | none | `fleet_assignment`, `fleet_trip`, `fleet_vehicle`, `part_demand`, `work_order` | `fleet_trip_request` | — | — | — |
| `hospitality` | domain | builtin | `hospitality_no_show_occurrence`, `hospitality_reservation`, `hospitality_room_booking` | — | — | — | — |
| `hospitals` | domain | builtin | `hospital_admission`, `hospital_treatment_episode` | — | — | — | — |
| `insurance` | domain | builtin | `insurance_assessment`, `insurance_claim`, `insurance_document_request`, `insurance_fraud_investigation`, `insurance_payment`, `insurance_policy`, `insurance_reserve` | — | — | — | — |
| `itsm` | domain | builtin | `itsm_escalation`, `itsm_incident` | `itsm_workload_incident` | — | — | — |
| `job_shop` | canonical | builtin | `canonical_case` | — | — | — | — |
| `logistics` | domain | builtin | `delivery_attempt`, `shipment` | — | `fulfillment_intake`: `logistics_delivery`, `logistics_freight_charge`, `logistics_route_reading` | `logistics.shipment_delivered.v1` | `warehouse_fulfillment.shipment_shipped.v1` |
| `manufacturing` | domain | builtin | `manufacturing_operation`, `production_order` | `manufacturing_workload_order` | — | `p2p.material_requested.v1` | `p2p.material_declined.v1`, `p2p.material_received.v1` |
| `marketing_funnel` | domain | metric | `marketing_campaign`, `marketing_conversion`, `marketing_email`, `marketing_lead`, `marketing_session`, `marketing_visitor` | `marketing_funnel_workload_visitor` | — | `marketing_funnel.lead_accepted.v1` | — |
| `mro` | domain | builtin | `part_demand`, `work_order` | `mro_workload_work_order` | `maintenance_intake`: `mro_maintenance_order` | `mro.maintenance_completed.v1` | `mro.maintenance_requested.v1` |
| `order_to_cash` | domain | builtin | `collection_case`, `receivable`, `sales_order` | — | `card_billing`: `o2c_payment_attempt` | `billing.payment_requested.v1`, `ledger.postable_fact.v1` | `billing.payment_outcome.v1` |
| `p2p` | domain | builtin | `material_demand`, `purchase_order`, `receipt`, `requisition` | — | `population`: `p2p_purchase_order`, `p2p_supplier`, `p2p_supply_contract`; `material_intake`: `p2p_requisition` | `p2p.goods_received.v1`, `p2p.material_declined.v1`, `p2p.material_received.v1`, `p2p.purchase_declined.v1` | `p2p.material_requested.v1`, `warehouse_management.replenishment_ordered.v1` |
| `producer_consumer` | canonical | builtin | `canonical_case` | — | — | — | — |
| `product_usage` | domain | metric | `product_activation`, `product_feature`, `product_feature_use`, `product_onboarding`, `product_session`, `product_trial`, `product_user` | `product_usage_workload_user` | `subscription_intake`: `product_entitled_use`, `product_entitlement` | — | `subscription_saas.subscription_activated.v1`, `subscription_saas.subscription_churned.v1` |
| `readers_writers` | canonical | builtin | `canonical_case` | — | — | — | — |
| `record_to_report` | domain | builtin | `accounting_adjustment`, `accounting_period`, `close_task`, `journal_entry`, `reconciliation_item` | — | — | — | `ledger.postable_fact.v1` |
| `sales_pipeline` | domain | metric | `sales_contract`, `sales_lead`, `sales_opportunity` | `sales_workload_deal` | `subscriptions`: `sales_subscription_event`; `marketing_intake`: `sales_inbound_opportunity` | `sales_pipeline.contract_won.v1` | `marketing_funnel.lead_accepted.v1` |
| `security_operations` | domain | metric | `secops_control_test`, `secops_detection`, `secops_incident`, `secops_threat`, `secops_vulnerability` | `secops_workload_threat` | — | — | — |
| `sleeping_barber` | canonical | builtin | `canonical_case` | — | — | — | — |
| `software_delivery` | domain | metric | `delivery_change`, `delivery_deployment`, `delivery_incident`, `delivery_pipeline_run`, `delivery_release` | `software_delivery_workload_change` | — | — | — |
| `storefront` | domain | metric | `storefront_cart`, `storefront_category`, `storefront_checkout`, `storefront_order`, `storefront_payment`, `storefront_reservation`, `storefront_session`, `storefront_sku` | `storefront_workload_visit` | `accounts`: `storefront_account`, `storefront_account_revision`; `item_returns`: `storefront_return`, `storefront_return_line`; `campaign_contacts`: `storefront_campaign_contact`, `storefront_order_contact` | `storefront.order_released.v1` | — |
| `subscription_saas` | domain | builtin | `saas_change_request`, `saas_entitlement`, `saas_subscription`, `saas_subscription_occurrence` | — | `sales_intake`: `saas_inbound_subscription` | `subscription_saas.subscription_activated.v1`, `subscription_saas.subscription_churned.v1` | `sales_pipeline.contract_won.v1` |
| `telecom` | domain | builtin | `telecom_network_alarm`, `telecom_product_order`, `telecom_service_order`, `telecom_subscription_service`, `telecom_trouble_ticket`, `telecom_usage_record` | — | — | — | — |
| `transit` | domain | builtin | `transit_scheduled_trip`, `transit_service_alert`, `transit_trip_update`, `transit_vehicle`, `transit_vehicle_position` | — | — | — | — |
| `tutorial_job` | domain | builtin | `tutorial_job` | `tutorial_workload_job` | — | — | — |
| `warehouse_fulfillment` | domain | builtin | `warehouse_allocation`, `warehouse_fulfillment_order`, `warehouse_fulfillment_service_task`, `warehouse_inventory_occurrence` | `warehouse_workload_order` | `storefront_intake`: `warehouse_shipment`, `warehouse_storefront_order` | `warehouse_fulfillment.shipment_shipped.v1` | `storefront.order_released.v1` |
| `warehouse_management` | domain | builtin | `warehouse_management_dock`, `warehouse_management_forklift`, `warehouse_management_shipment`, `warehouse_management_site`, `warehouse_management_truck` | — | `network`: `warehouse_network_route`, `warehouse_network_site`, `warehouse_replenishment`, `warehouse_stock_ledger`, `warehouse_stock_movement`, `warehouse_stock_pick`, `warehouse_stock_position`, `warehouse_transfer`; `network.count_calendars`: `warehouse_stock_count` | `warehouse_management.replenishment_ordered.v1` | `p2p.goods_received.v1`, `p2p.purchase_declined.v1`, `warehouse_fulfillment.shipment_shipped.v1` |
| `workforce_recruiting` | domain | metric | `workforce_absence`, `workforce_application`, `workforce_employee`, `workforce_job_requisition`, `workforce_offer`, `workforce_separation` | `workforce_workload_application` | — | — | — |

## Boundary contracts

| Contract | Producer | Default destination | Consumers | Module |
|---|---|---|---|---|
| `billing.payment_outcome.v1` | `cards_payments` | `order_to_cash` | `order_to_cash` (`sose.examples.order_to_cash.card_billing`) | `sose.examples.cards_payments.payment_outcome` |
| `billing.payment_requested.v1` | `order_to_cash` | `cards_payments` | `cards_payments` (`sose.examples.cards_payments.payment_intake`) | `sose.examples.cards_payments.payment_contract` |
| `ledger.postable_fact.v1` | `order_to_cash` | `record_to_report` | `record_to_report` (`sose.examples.record_to_report.posting_intake`) | `sose.examples.record_to_report.postable_fact` |
| `logistics.shipment_delivered.v1` | `logistics` | `storefront` | — | `sose.examples.logistics.delivery_notice` |
| `marketing_funnel.lead_accepted.v1` | `marketing_funnel` | `sales_pipeline` | `sales_pipeline` (`sose.examples.sales_pipeline.marketing_intake`) | `sose.examples.marketing_funnel.lead_handoff` |
| `mro.maintenance_completed.v1` | `mro` | `aviation` | `aviation` (`sose.examples.aviation.maintenance_handoff`) | `sose.examples.mro.maintenance_handoff` |
| `mro.maintenance_requested.v1` | `aviation` | `mro` | `mro` (`sose.examples.mro.maintenance_intake`) | `sose.examples.mro.maintenance_request` |
| `p2p.goods_received.v1` | `p2p` | `warehouse_management` | `warehouse_management` (`sose.examples.warehouse_management.network_purchases`) | `sose.examples.p2p.receipt_handoff` |
| `p2p.material_declined.v1` | `p2p` | `manufacturing` | `manufacturing` (`sose.examples.manufacturing.material_intake`) | `sose.examples.p2p.requisition_handoff` |
| `p2p.material_received.v1` | `p2p` | `manufacturing` | `manufacturing` (`sose.examples.manufacturing.material_intake`) | `sose.examples.p2p.requisition_handoff` |
| `p2p.material_requested.v1` | `manufacturing` | `p2p` | `p2p` (`sose.examples.p2p.requisition`) | `sose.examples.p2p.material_request` |
| `p2p.purchase_declined.v1` | `p2p` | `warehouse_management` | `warehouse_management` (`sose.examples.warehouse_management.network_purchases`) | `sose.examples.p2p.receipt_handoff` |
| `sales_pipeline.contract_won.v1` | `sales_pipeline` | `subscription_saas` | `subscription_saas` (`sose.examples.subscription_saas.sales_intake`) | `sose.examples.sales_pipeline.contract_handoff` |
| `storefront.order_released.v1` | `storefront` | `warehouse_fulfillment` | `warehouse_fulfillment` (`sose.examples.warehouse_fulfillment.storefront_intake`) | `sose.examples.storefront.release_handoff` |
| `subscription_saas.subscription_activated.v1` | `subscription_saas` | `product_usage` | `product_usage` (`sose.examples.product_usage.subscription_intake`) | `sose.examples.subscription_saas.subscription_handoff` |
| `subscription_saas.subscription_churned.v1` | `subscription_saas` | `product_usage` | `product_usage` (`sose.examples.product_usage.subscription_intake`) | `sose.examples.subscription_saas.subscription_handoff` |
| `warehouse_fulfillment.shipment_shipped.v1` | `warehouse_fulfillment` | `logistics` | `logistics` (`sose.examples.logistics.fulfillment_intake`), `warehouse_management` (`sose.examples.warehouse_management.network_intake`) | `sose.examples.warehouse_fulfillment.shipment_handoff` |
| `warehouse_management.replenishment_ordered.v1` | `warehouse_management` | `p2p` | `p2p` (`sose.examples.p2p.population`) | `sose.examples.warehouse_management.replenishment_handoff` |

## Organizations

| Organization | Source | Boundary coverage | Executable | Existing (consumed) | Published only | Missing |
|---|---|---|---|---|---|---|
| `trading_company` | organizations | `complete` | `none` | 20 | 0 | 0 |
| `industrial_manufacturer` | organizations | `partial` | `none` | 6 | 0 | 6 |
| `construction_company` | organizations | `partial` | `none` | 3 | 0 | 5 |
| `airport_ecosystem` | organizations | `partial` | `none` | 2 | 0 | 4 |
| `transport_operator` | organizations | `none` | `none` | 0 | 0 | 3 |
| `utility_operator` | organizations | `none` | `none` | 0 | 0 | 4 |
| `digital_service_provider` | organizations | `none` | `none` | 0 | 0 | 6 |
| `financial_services_group` | organizations | `none` | `none` | 0 | 0 | 5 |
| `hospital_network` | organizations | `partial` | `none` | 3 | 0 | 4 |
| `hospitality_operator` | organizations | `partial` | `none` | 3 | 0 | 3 |
| `commerce_organization` | integrated_organizations | `partial` | `end_to_end` | 6 | 1 | 2 |
| `digital_service_chain` | integrated_organizations | `complete` | `end_to_end` | 4 | 0 | 0 |

### `trading_company` — coverage `complete`, executable `none`

Components: `order_to_cash`, `warehouse_fulfillment`, `warehouse_management`, `logistics`, `cards_payments`, `record_to_report`, `p2p`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `cards_payments` | `order_to_cash` | `billing.payment_outcome.v1` | intake:sose.examples.order_to_cash.card_billing |
| `cards_payments` | `record_to_report` | `accounting.entry_requested.v1` | composed_flow:trading_customer |
| `logistics` | `order_to_cash` | `logistics.delivery_completed.v1` | composed_flow:trading_customer |
| `order_to_cash` | `cards_payments` | `billing.payment_requested.v1` | intake:sose.examples.cards_payments.payment_intake |
| `order_to_cash` | `cards_payments` | `o2c.payment_requested.v1` | composed_flow:trading_customer |
| `order_to_cash` | `record_to_report` | `ledger.postable_fact.v1` | intake:sose.examples.record_to_report.posting_intake |
| `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v1` | composed_flow:trading_customer |
| `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v2` | composed_flow:trading_customer |
| `p2p` | `record_to_report` | `accounting.entry_requested.v1` | composed_flow:trading_replenishment |
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.inventory_receipt_ready.v1` | composed_flow:trading_replenishment |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `warehouse_fulfillment` | `logistics` | `warehouse.dispatch_ready.v1` | composed_flow:trading_customer |
| `warehouse_fulfillment` | `logistics` | `warehouse_fulfillment.shipment_shipped.v1` | intake:sose.examples.logistics.fulfillment_intake |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_consumption_requested.v1` | composed_flow:trading_customer |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_reservation_requested.v1` | composed_flow:trading_customer |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse_fulfillment.shipment_shipped.v1` | intake:sose.examples.warehouse_management.network_intake |
| `warehouse_management` | `p2p` | `warehouse.replenishment_requested.v1` | composed_flow:trading_replenishment |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `warehouse_management` | `warehouse_fulfillment` | `warehouse.inventory_reserved.v1` | composed_flow:trading_customer |

### `industrial_manufacturer` — coverage `partial`, executable `none`

Components: `manufacturing`, `mro`, `warehouse_management`, `p2p`, `logistics`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `manufacturing` | `p2p` | `p2p.material_requested.v1` | intake:sose.examples.p2p.requisition |
| `p2p` | `manufacturing` | `p2p.material_declined.v1` | intake:sose.examples.manufacturing.material_intake |
| `p2p` | `manufacturing` | `p2p.material_received.v1` | intake:sose.examples.manufacturing.material_intake |
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `manufacturing` | `warehouse_management` | a production order issues material and receives finished goods | **missing** |
| `manufacturing` | `mro` | a machine failure or planned maintenance opens a work order | **missing** |
| `mro` | `p2p` | a work order requests spare parts | **missing** |
| `warehouse_management` | `logistics` | finished goods are dispatched to a customer | **missing** |
| `manufacturing` | `record_to_report` | production cost is posted to the ledger | **missing** |
| `p2p` | `record_to_report` | a supplier invoice is posted to the ledger | **missing** |

### `construction_company` — coverage `partial`, executable `none`

Components: `construction`, `field_service`, `p2p`, `warehouse_management`, `logistics`, `mro`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `construction` | `p2p` | a construction activity requisitions material | **missing** |
| `warehouse_management` | `logistics` | material is dispatched to a site | **missing** |
| `construction` | `field_service` | a site task becomes a field work order | **missing** |
| `construction` | `mro` | site equipment needs maintenance | **missing** |
| `construction` | `record_to_report` | project cost is posted to the ledger | **missing** |

### `airport_ecosystem` — coverage `partial`, executable `none`

Components: `airports`, `aviation`, `mro`, `logistics`, `transit`, `hospitality`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `aviation` | `mro` | `mro.maintenance_requested.v1` | intake:sose.examples.mro.maintenance_intake |
| `mro` | `aviation` | `mro.maintenance_completed.v1` | intake:sose.examples.aviation.maintenance_handoff |
| `aviation` | `airports` | a flight arrives or departs and needs a turnaround | **missing** |
| `airports` | `logistics` | baggage or cargo is handed over for transport | **missing** |
| `airports` | `transit` | arriving passengers need ground transport | **missing** |
| `aviation` | `hospitality` | disrupted passengers need accommodation | **missing** |

### `transport_operator` — coverage `none`, executable `none`

Components: `transit`, `mro`, `logistics`, `cards_payments`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `transit` | `mro` | a vehicle fault or planned maintenance opens a work order | **missing** |
| `transit` | `cards_payments` | a fare requests a payment | **missing** |
| `mro` | `logistics` | spare parts are delivered to a depot | **missing** |

### `utility_operator` — coverage `none`, executable `none`

Components: `energy_utilities`, `field_service`, `mro`, `warehouse_management`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `energy_utilities` | `field_service` | an outage or meter fault becomes a field work order | **missing** |
| `energy_utilities` | `mro` | a network asset needs maintenance | **missing** |
| `field_service` | `warehouse_management` | a field visit consumes material | **missing** |
| `energy_utilities` | `record_to_report` | billed consumption is posted to the ledger | **missing** |

### `digital_service_provider` — coverage `none`, executable `none`

Components: `telecom`, `subscription_saas`, `itsm`, `cards_payments`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `subscription_saas` | `telecom` | a subscription change orders service provisioning | **missing** |
| `telecom` | `itsm` | a network alarm opens an incident | **missing** |
| `subscription_saas` | `cards_payments` | a subscription invoice requests a payment | **missing** |
| `cards_payments` | `subscription_saas` | a payment is settled or declined | **missing** |
| `cards_payments` | `record_to_report` | a payment is posted to the ledger | **missing** |
| `subscription_saas` | `record_to_report` | subscription revenue is posted to the ledger | **missing** |

### `financial_services_group` — coverage `none`, executable `none`

Components: `credit_loans`, `insurance`, `cards_payments`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `credit_loans` | `cards_payments` | a loan disbursement or instalment requests a payment | **missing** |
| `insurance` | `cards_payments` | an approved claim requests a payout | **missing** |
| `credit_loans` | `insurance` | a loan requires credit life cover | **missing** |
| `credit_loans` | `record_to_report` | loan balances and interest are posted to the ledger | **missing** |
| `insurance` | `record_to_report` | premiums and claim reserves are posted to the ledger | **missing** |

### `hospital_network` — coverage `partial`, executable `none`

Components: `hospitals`, `warehouse_management`, `p2p`, `mro`, `cards_payments`, `record_to_report`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `hospitals` | `warehouse_management` | a treatment consumes medical supplies | **missing** |
| `hospitals` | `mro` | medical equipment needs maintenance | **missing** |
| `hospitals` | `cards_payments` | a patient bill requests a payment | **missing** |
| `cards_payments` | `record_to_report` | a payment is posted to the ledger | **missing** |

### `hospitality_operator` — coverage `partial`, executable `none`

Components: `hospitality`, `p2p`, `warehouse_management`, `field_service`, `cards_payments`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `hospitality` | `cards_payments` | a reservation requests a payment | **missing** |
| `hospitality` | `field_service` | a room fault becomes a maintenance request | **missing** |
| `hospitality` | `warehouse_management` | a stay consumes amenities and supplies | **missing** |

### `commerce_organization` — coverage `partial`, executable `end_to_end`

Components: `storefront`, `warehouse_fulfillment`, `p2p`, `warehouse_management`, `logistics`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `logistics` | `storefront` | `logistics.shipment_delivered.v1` | published_only |
| `p2p` | `warehouse_management` | `p2p.goods_received.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `p2p` | `warehouse_management` | `p2p.purchase_declined.v1` | intake:sose.examples.warehouse_management.network_purchases |
| `storefront` | `warehouse_fulfillment` | `storefront.order_released.v1` | intake:sose.examples.warehouse_fulfillment.storefront_intake |
| `warehouse_fulfillment` | `logistics` | `warehouse_fulfillment.shipment_shipped.v1` | intake:sose.examples.logistics.fulfillment_intake |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse_fulfillment.shipment_shipped.v1` | intake:sose.examples.warehouse_management.network_intake |
| `warehouse_management` | `p2p` | `warehouse_management.replenishment_ordered.v1` | intake:sose.examples.p2p.population |
| `logistics` | `storefront` | the storefront order learns its delivery | **missing** |
| `warehouse_fulfillment` | `storefront` | a short pick is reported back to the order | **missing** |

### `digital_service_chain` — coverage `complete`, executable `end_to_end`

Components: `marketing_funnel`, `sales_pipeline`, `subscription_saas`, `product_usage`.

| Producer | Consumer | Boundary | State |
|---|---|---|---|
| `marketing_funnel` | `sales_pipeline` | `marketing_funnel.lead_accepted.v1` | intake:sose.examples.sales_pipeline.marketing_intake |
| `sales_pipeline` | `subscription_saas` | `sales_pipeline.contract_won.v1` | intake:sose.examples.subscription_saas.sales_intake |
| `subscription_saas` | `product_usage` | `subscription_saas.subscription_activated.v1` | intake:sose.examples.product_usage.subscription_intake |
| `subscription_saas` | `product_usage` | `subscription_saas.subscription_churned.v1` | intake:sose.examples.product_usage.subscription_intake |

<!-- END GENERATED -->
