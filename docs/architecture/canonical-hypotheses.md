# SOSE — Hipóteses de canônico verificadas pelo código (v1)

> Gerado do código (#1092, epic #1075, ADR #1091). `canonical-hypotheses.v1.json` é o
> resultado versionado, e o bloco gerado abaixo é a sua renderização. Ninguém edita os dois
> à mão. O teste `tests/unit/sose/architecture/test_canonical_hypotheses.py` regenera a
> classificação e exige os mesmos bytes, no modelo do
> [inventário de organizações](organization-inventory.md).

A [matriz](canonical-domain-organization-matrix.md) liga cada um dos 31 domínios (22
domínios e 9 de workload) aos canônicos que ele *supostamente* reimplementa
(`canonical_pattern_hypotheses`, todos `hypothesis_not_executable_registry`). Este
documento confere cada hipótese contra o código do domínio. A matriz não é alterada aqui:
as divergências ficam registradas abaixo, para decisão do mantenedor.

Regenerar depois de mudar os recursos, os stores ou o uso deles em um domínio, ou uma
hipótese da matriz:

```
python -c "from tests.support.canonical_hypotheses import write; write()"
```

## Método

Cada módulo do pacote do domínio (o diretório do seu `definition_path`) é lido com `ast` e
importado, só para resolver nomes pelas globais do módulo. Nenhum nome de arquivo, estado
ou documento conta como evidência: só estas chamadas.

| Fato | Chamada no código |
|---|---|
| Servidor finito | `ResourceDefinition` / `PreemptiveResourceDefinition`, com nome e capacidade. Um `for` sobre uma tupla literal é expandido; um nome ainda não constante é uma *família* (`fork-*`). |
| Buffer | `StoreDefinition`, com tipo e capacidade (`None` é ilimitado). |
| Pedido | `ensure_requested` / `request` com `resource_name=`. Uma função que repassa um parâmetro como `resource_name` é um *wrapper*, e as chamadas a ela também contam. |
| Lados do buffer | `put` / `ensure_put` e `get` / `ensure_selection` com `store_name=`. |
| Desistência | `cancel_pending`: uma demanda na fila abandonada. |
| Segurar e esperar | um pedido dentro de um `if` cujo teste lê `reservation_for` (ou um nome atribuído dele) na mesma função. |
| Passagem entre máquinas | uma função que, no corpo ou numa chamada direta, libera (`release` / `withdraw`) e pede dois ou mais recursos distintos. |

| Canônico | `verified` exige |
|---|---|
| `producer_consumer` | um store limitado, com um `put` e um `get`. |
| `sleeping_barber` | pedidos a um servidor finito e admissão ou desistência: uma função que tira de um store limitado e pede o servidor (sala de espera), ou que pede o servidor e põe num store (transbordo), ou um `cancel_pending`. |
| `dining_philosophers` | uma função que pede dois ou mais recursos distintos, ou um pedido de segurar e esperar. |
| `readers_writers` | uma função que pede um recurso compartilhado (capacidade diferente do literal `1`) ao lado de um portão exclusivo (capacidade `1`) disputado por duas classes de pedido (prioridades distintas). |
| `job_shop` | dois ou mais recursos distintos pedidos por duas ou mais funções (etapas), e uma passagem entre máquinas. |

`undetectable` quer dizer que só parte da forma está no código: o resto pode existir feito à
mão, fora dessas primitivas, e o código não permite decidir. `refuted` quer dizer que
nenhuma primitiva do mecanismo está no domínio (nenhum store, nenhum pedido, ou menos de
dois recursos). Uma hipótese `refuted` de um domínio que guarda filas em atributos de
entidade também é uma divergência: o mecanismo não usa as primitivas do SOSE.

**Calibração.** Os cinco canônicos passam pelas mesmas regras; cada um tem de sair
`verified` para o seu próprio mecanismo. **Não hipotetizado** é um mecanismo `verified`
num domínio cujas hipóteses não o listam. **Candidatos a adoção** (ADR #1091) são os
domínios em que o mecanismo sai `verified`, hipotetizado ou não.

<!-- BEGIN GENERATED from canonical-hypotheses.v1.json -->

## Counts

Matrix `1.2.0`: 31 domains, 93 hypotheses: 25 verified, 31 undetectable, 37 refuted; 8 unhypothesised mechanisms verified.

## Calibration

| Canonical | Own mechanism |
|---|---|
| `producer_consumer` | `verified` |
| `sleeping_barber` | `verified` |
| `dining_philosophers` | `verified` |
| `readers_writers` | `verified` |
| `job_shop` | `verified` |

## Adoption candidates

| Canonical | Domains that reimplement it |
|---|---|
| `producer_consumer` | `airports`, `aviation`, `construction`, `field_service`, `hospitals`, `insurance`, `itsm`, `manufacturing`, `mro`, `p2p` |
| `sleeping_barber` | `credit_loans`, `field_service`, `hospitals`, `insurance`, `itsm`, `logistics`, `mro`, `order_to_cash`, `workforce_recruiting` |
| `dining_philosophers` | `construction`, `hospitals`, `manufacturing`, `mro` |
| `readers_writers` | — |
| `job_shop` | `cards_payments`, `construction`, `hospitals`, `insurance`, `itsm`, `logistics`, `manufacturing`, `mro`, `record_to_report`, `workforce_recruiting` |

## Hypotheses

| Domain | Hypothesis | Status | Evidence |
|---|---|---|---|
| `airports` | `sleeping_barber` | `undetectable` | servers requested: gate, ground_team, tug; missing: bounded waiting room, overflow or cancel_pending |
| `airports` | `dining_philosophers` | `undetectable` | resources: gate, ground_team, tug; missing: co-acquisition or hold and wait in one function |
| `airports` | `job_shop` | `undetectable` | resources requested: gate, ground_team, tug; missing: a release routing work to another resource |
| `audit_capa_complaints` | `sleeping_barber` | `undetectable` | servers requested: acc_quality_engineers; missing: bounded waiting room, overflow or cancel_pending |
| `audit_capa_complaints` | `job_shop` | `refuted` | fewer than two resources requested |
| `audit_capa_complaints` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `aviation` | `job_shop` | `undetectable` | resources requested: flight_crew, inspection_team, maintenance_bay; missing: a release routing work to another resource |
| `aviation` | `dining_philosophers` | `undetectable` | resources: flight_crew, inspection_team, maintenance_bay; missing: co-acquisition or hold and wait in one function |
| `aviation` | `sleeping_barber` | `undetectable` | servers requested: flight_crew, inspection_team, maintenance_bay; missing: bounded waiting room, overflow or cancel_pending |
| `cards_payments` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `cards_payments` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `cards_payments` | `sleeping_barber` | `undetectable` | servers requested: authorization_processor, dispute_analyst, settlement_processor; missing: bounded waiting room, overflow or cancel_pending |
| `construction` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/construction/execution_resources.py::_ensure_execution_capacity; stage src/sose/examples/construction/execution.py::reconcile_inspection requests inspector; stage src/sose/examples/construction/execution_resources.py::_ensure_execution_capacity requests crew, equipment |
| `construction` | `dining_philosophers` | `verified` | src/sose/examples/construction/execution_resources.py::_ensure_execution_capacity requests crew, equipment |
| `construction` | `producer_consumer` | `verified` | bounded store `material_lots` (fifo) at src/sose/examples/construction/runtime.py:135; put at src/sose/examples/construction/materials.py:33; get at src/sose/examples/construction/materials.py:199 |
| `credit_loans` | `sleeping_barber` | `verified` | cancel_pending at src/sose/examples/credit_loans/simulation_delinquency.py:181 (cure_delinquency); cancel_pending at src/sose/examples/credit_loans/simulation_payments.py:170 (_dispatch_installment_payment_progress); cancel_pending at src/sose/examples/credit_loans/simulation_restructure.py:84 (_mark_installments_restructured); cancel_pending at src/sose/examples/credit_loans/simulation_restructure.py:89 (_mark_installments_restructured); cancel_pending at src/sose/examples/credit_loans/simulation_restructure.py:180 (_resolve_restructure_collection); servers requested: collection_agent, credit_analyst |
| `credit_loans` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `credit_loans` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `energy_utilities` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `energy_utilities` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `energy_utilities` | `readers_writers` | `refuted` | no resource request site in the package |
| `field_service` | `sleeping_barber` | `verified` | cancel_pending at src/sose/examples/field_service/simulation.py:221 (_release_technician); cancel_pending at src/sose/examples/field_service/simulation.py:285 (record_visit); cancel_pending at src/sose/examples/field_service/simulation.py:290 (record_visit); servers requested: field-tech:* |
| `field_service` | `job_shop` | `undetectable` | resources requested: field-tech:*; missing: requests on distinct resources from separate stages |
| `field_service` | `dining_philosophers` | `undetectable` | resources: field-tech:*; missing: co-acquisition or hold and wait in one function |
| `fleet_management` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `fleet_management` | `job_shop` | `refuted` | fewer than two resources requested |
| `fleet_management` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `hospitality` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `hospitality` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `hospitality` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `hospitals` | `sleeping_barber` | `verified` | waiting room `triage_queue` taken before a server request in src/sose/examples/hospitals/patient_flow.py::claim_next_ward_admission; servers requested: clinical_team, icu_bed, procedure_suite, ward_bed |
| `hospitals` | `dining_philosophers` | `verified` | src/sose/examples/hospitals/patient_flow.py::claim_next_ward_admission requests clinical_team, ward_bed; src/sose/examples/hospitals/patient_flow.py::reconcile_icu_allocation requests clinical_team, icu_bed |
| `hospitals` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/hospitals/definition.py::_reconcile_tick; stage src/sose/examples/hospitals/patient_flow.py::claim_next_ward_admission requests clinical_team, ward_bed; stage src/sose/examples/hospitals/patient_flow.py::reconcile_icu_allocation requests clinical_team, icu_bed; stage src/sose/examples/hospitals/procedures.py::reconcile_procedure_start requests procedure_suite; stage src/sose/examples/hospitals/procedures.py::commit_emergency_preemption requests procedure_suite; stage src/sose/examples/hospitals/procedures.py::complete_emergency_and_resume requests procedure_suite |
| `insurance` | `sleeping_barber` | `verified` | waiting room `claim_queue` taken before a server request in src/sose/examples/insurance/simulation.py::claim_next_for_assessment; cancel_pending at src/sose/examples/insurance/simulation.py:114 (satisfy_documents); servers requested: claims_adjuster, fraud_investigator, payment_processor |
| `insurance` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `insurance` | `producer_consumer` | `verified` | bounded store `claim_queue` (priority) at src/sose/examples/insurance/foundation.py:178; put at src/sose/examples/insurance/simulation.py:144; get at src/sose/examples/insurance/simulation.py:179 |
| `itsm` | `sleeping_barber` | `verified` | waiting room `incident_queue` taken before a server request in src/sose/examples/itsm/queueing.py::claim_next_incident; cancel_pending at src/sose/examples/itsm/foundation.py:127 (cancel_sla); servers requested: escalation_manager, support_agent |
| `itsm` | `producer_consumer` | `verified` | bounded store `incident_queue` (priority) at src/sose/examples/itsm/simulation.py:50; put at src/sose/examples/itsm/queueing.py:66; get at src/sose/examples/itsm/queueing.py:117 |
| `itsm` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `logistics` | `sleeping_barber` | `verified` | overflow put to `<_organization_queue(engine.owner_id, 'origin_hub_queue')>` beside a server request in src/sose/examples/logistics/simulation.py::reconcile_origin_hub; servers requested: delivery_courier, destination_dock, origin_dock, pickup_courier, transfer_vehicle |
| `logistics` | `dining_philosophers` | `undetectable` | resources: <name>; missing: co-acquisition or hold and wait in one function |
| `logistics` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/logistics/simulation.py::reconcile_transfer; stage src/sose/examples/logistics/delivery.py::reconcile_delivery_dispatch requests delivery_courier; stage src/sose/examples/logistics/simulation.py::_pickup_with_local_courier requests pickup_courier; stage src/sose/examples/logistics/simulation.py::reconcile_origin_hub requests origin_dock; stage src/sose/examples/logistics/simulation.py::_dispatch_transfer requests transfer_vehicle; stage src/sose/examples/logistics/simulation.py::reconcile_transfer requests destination_dock |
| `manufacturing` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/manufacturing/simulation.py::run_happy_path; stage src/sose/examples/manufacturing/simulation_resources.py::reconcile_setup_resources requests machine, operator; stage src/sose/examples/manufacturing/simulation_resources.py::reconcile_breakdown requests machine; stage src/sose/examples/manufacturing/simulation_resources.py::reconcile_repair requests machine; stage src/sose/examples/manufacturing/workload_flow.py::_acquire requests machine, operator |
| `manufacturing` | `dining_philosophers` | `verified` | src/sose/examples/manufacturing/simulation_resources.py::reconcile_setup_resources requests machine, operator; src/sose/examples/manufacturing/workload_flow.py::_acquire requests machine, operator |
| `manufacturing` | `producer_consumer` | `verified` | bounded store `raw_material_lots` (fifo) at src/sose/examples/manufacturing/simulation.py:101; bounded store `wip_buffer` (fifo) at src/sose/examples/manufacturing/simulation.py:102; put at src/sose/examples/manufacturing/simulation_material.py:30; get at src/sose/examples/manufacturing/simulation_material.py:142 |
| `marketing_funnel` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `marketing_funnel` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `marketing_funnel` | `readers_writers` | `refuted` | no resource request site in the package |
| `mro` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/mro/simulation_capacity.py::reconcile_capacity; stage src/sose/examples/mro/simulation.py::reconcile_emergency_interrupt requests maintenance_bay; stage src/sose/examples/mro/simulation_capacity.py::reconcile_capacity requests maintenance_bay, technician; stage src/sose/examples/mro/simulation_emergency.py::reconcile_emergency_resume requests maintenance_bay; stage src/sose/examples/mro/workload_flow.py::_request_bay requests maintenance_bay; stage src/sose/examples/mro/workload_flow.py::_acquire requests technician |
| `mro` | `dining_philosophers` | `verified` | src/sose/examples/mro/simulation_capacity.py::reconcile_capacity requests maintenance_bay, technician |
| `mro` | `sleeping_barber` | `verified` | cancel_pending at src/sose/examples/mro/simulation_closeout.py:78 (reconcile_cancel); cancel_pending at src/sose/examples/mro/workload_flow.py:167 (_settle_in_progress); servers requested: maintenance_bay, technician |
| `order_to_cash` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `order_to_cash` | `sleeping_barber` | `verified` | cancel_pending at src/sose/examples/order_to_cash/collections_flow.py:146 (collect_receivable); cancel_pending at src/sose/examples/order_to_cash/collections_flow.py:161 (collect_receivable); servers requested: collection_agent, fulfillment_team |
| `order_to_cash` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `p2p` | `producer_consumer` | `verified` | bounded store `received_lots` (fifo) at src/sose/examples/p2p/foundation.py:177; put at src/sose/examples/p2p/inventory.py:251; get at src/sose/examples/p2p/inventory.py:288 |
| `p2p` | `sleeping_barber` | `undetectable` | servers requested: inspector, receiving_dock; missing: bounded waiting room, overflow or cancel_pending |
| `p2p` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `product_usage` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `product_usage` | `readers_writers` | `refuted` | no resource request site in the package |
| `product_usage` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `record_to_report` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `record_to_report` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `record_to_report` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/record_to_report/definition.py::_reconcile_reference; stage src/sose/examples/record_to_report/adjustments.py::post_adjustment requests posting_processor; stage src/sose/examples/record_to_report/close.py::reconcile_close requests close_accountant; stage src/sose/examples/record_to_report/simulation.py::submit_and_post_journal requests posting_processor; stage src/sose/examples/record_to_report/simulation.py::reconcile_item requests reconciliation_analyst |
| `sales_pipeline` | `sleeping_barber` | `undetectable` | servers requested: <v.rep_resource(rep_key)>; missing: bounded waiting room, overflow or cancel_pending |
| `sales_pipeline` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `sales_pipeline` | `readers_writers` | `undetectable` | requested capacity kinds: unresolved; missing: an exclusive gate contended by two request classes beside a shared resource |
| `security_operations` | `sleeping_barber` | `undetectable` | servers requested: secops_analysts; missing: bounded waiting room, overflow or cancel_pending |
| `security_operations` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `security_operations` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `software_delivery` | `job_shop` | `undetectable` | resources requested: ci_runner, on_call_responder, production_deploy_lock; missing: a release routing work to another resource |
| `software_delivery` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `software_delivery` | `dining_philosophers` | `undetectable` | resources: ci_runner, on_call_responder, production_deploy_lock; missing: co-acquisition or hold and wait in one function |
| `storefront` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `storefront` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `storefront` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `subscription_saas` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `subscription_saas` | `readers_writers` | `refuted` | no resource request site in the package |
| `subscription_saas` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `telecom` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `telecom` | `sleeping_barber` | `undetectable` | servers requested: provisioning_worker; missing: bounded waiting room, overflow or cancel_pending |
| `telecom` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `transit` | `sleeping_barber` | `refuted` | no resource request site in the package |
| `transit` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `transit` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `warehouse_fulfillment` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `warehouse_fulfillment` | `job_shop` | `undetectable` | resources requested: <stage.resource>, <str(task.attributes['resource_name'])>; missing: a release routing work to another resource |
| `warehouse_fulfillment` | `dining_philosophers` | `undetectable` | resources: fulfillment_picker, packing_station, shipping_dock; missing: co-acquisition or hold and wait in one function |
| `warehouse_management` | `producer_consumer` | `refuted` | no StoreDefinition in the package |
| `warehouse_management` | `dining_philosophers` | `refuted` | fewer than two resources defined |
| `warehouse_management` | `job_shop` | `refuted` | fewer than two resources requested |
| `workforce_recruiting` | `sleeping_barber` | `verified` | cancel_pending at src/sose/examples/workforce_recruiting/recruiting.py:208 (_respond); servers requested: interviewer, recruiter |
| `workforce_recruiting` | `job_shop` | `verified` | release and requests on distinct resources in src/sose/examples/workforce_recruiting/recruiting.py::advance_applications; stage src/sose/examples/workforce_recruiting/recruiting.py::_screen requests recruiter; stage src/sose/examples/workforce_recruiting/recruiting.py::_interview requests interviewer |
| `workforce_recruiting` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |

## Unhypothesised mechanisms

| Domain | Canonical | Evidence |
|---|---|---|
| `airports` | `producer_consumer` | bounded store `departure_queue` (priority) at src/sose/examples/airports/simulation.py:107; put at src/sose/examples/airports/simulation_departures.py:83; get at src/sose/examples/airports/simulation_departures.py:311 |
| `aviation` | `producer_consumer` | bounded store `maintenance_queue` (priority) at src/sose/examples/aviation/simulation.py:118; bounded store `part_lots` (priority) at src/sose/examples/aviation/simulation.py:121; put at src/sose/examples/aviation/simulation_maintenance.py:81; get at src/sose/examples/aviation/simulation_maintenance.py:177 |
| `cards_payments` | `job_shop` | release and requests on distinct resources in src/sose/examples/cards_payments/definition.py::_reconcile_tick; stage src/sose/examples/cards_payments/simulation.py::reconcile_authorization requests authorization_processor; stage src/sose/examples/cards_payments/simulation.py::reconcile_settlement requests settlement_processor; stage src/sose/examples/cards_payments/simulation.py::reconcile_refund requests settlement_processor; stage src/sose/examples/cards_payments/simulation.py::reconcile_dispute requests dispute_analyst |
| `field_service` | `producer_consumer` | bounded store `field_parts` (filter) at src/sose/examples/field_service/foundation.py:159; put at src/sose/examples/field_service/foundation.py:180; get at src/sose/examples/field_service/simulation.py:59 |
| `hospitals` | `producer_consumer` | bounded store `triage_queue` (priority) at src/sose/examples/hospitals/runtime.py:116; put at src/sose/examples/hospitals/patient_flow.py:59; get at src/sose/examples/hospitals/patient_flow.py:133 |
| `insurance` | `job_shop` | release and requests on distinct resources in src/sose/examples/insurance/definition.py::_reconcile_tick; stage src/sose/examples/insurance/fraud.py::reconcile_fraud requests fraud_investigator; stage src/sose/examples/insurance/payments.py::reconcile_payment requests payment_processor; stage src/sose/examples/insurance/simulation.py::claim_next_for_assessment requests claims_adjuster |
| `itsm` | `job_shop` | release and requests on distinct resources in src/sose/examples/itsm/simulation.py::run_escalation_path; stage src/sose/examples/itsm/queueing.py::claim_next_incident requests support_agent; stage src/sose/examples/itsm/simulation.py::reconcile_escalation requests escalation_manager; stage src/sose/examples/itsm/workload.py::_escalate requests escalation_manager; stage src/sose/examples/itsm/workload.py::_start_round requests support_agent |
| `mro` | `producer_consumer` | bounded store `spare_part_lots` (fifo) at src/sose/examples/mro/simulation.py:86; put at src/sose/examples/mro/simulation_parts.py:36; get at src/sose/examples/mro/simulation_parts.py:163 |

<!-- END GENERATED -->
