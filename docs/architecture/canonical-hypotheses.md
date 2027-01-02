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
| Pedido | `ensure_requested` / `request` com `resource_name=`. |
| Wrapper | uma função que repassa um parâmetro como `resource_name` (a um pedido ou a outro wrapper, por posição ou palavra-chave), ou que recebe `resource_name`. As chamadas a ela são pedidos, resolvidos por posição ou palavra-chave. |
| Lados do buffer | `put` / `ensure_put` e `get` / `ensure_selection` com `store_name=`. |
| Desistência | `resources.cancel_pending`: um pedido na fila abandonado. O receptor é conferido: `scheduler.cancel_pending` cancela um timer e não conta. |
| Liberação | `resources.release` / `resources.withdraw`. |
| Segurar e esperar | um pedido dentro de um `if` cujo teste lê `reservation_for` (ou um nome atribuído dele) na mesma função. |
| Blocos canônicos | `<...>namespace.name(local)` resolve para `local`; `self.<propriedade>` para a expressão que a `@property` de uma linha devolve; uma função que devolve uma leitura de `reservation_for` é uma *sonda de posse*, lida como o próprio `reservation_for`. Métodos de classe são *portas*: a chamada a uma carrega a posse e as guardas de quem chama, e as regras a seguem um nível. Uma guarda que chama `has_request` é checagem de idempotência, não de conclusão. |
| Traço | os eventos de uma função com as funções do pacote que ela chama embutidas na ordem das chamadas, três níveis abaixo. |

| Canônico | `verified` exige |
|---|---|
| `producer_consumer` | um store limitado, com um `put` e um `get`. |
| `sleeping_barber` | pedidos a um servidor finito e admissão ou desistência: uma função que tira de um store limitado e pede o servidor (sala de espera), ou que pede o servidor e põe num store (transbordo), ou um `resources.cancel_pending`. |
| `dining_philosophers` | dois recursos distintos pedidos no mesmo bloco (tudo ou nada para um detentor, não em laços ou ramos separados), ou um pedido de segurar e esperar. |
| `readers_writers` | uma função que pede um recurso compartilhado (capacidade diferente do literal `1`) ao lado de um portão exclusivo (capacidade `1`) disputado por duas classes de pedido (prioridades distintas). |
| `job_shop` | operações roteadas: um pedido cujo recurso sai dos dados do job (família ou nome calculado, não uma constante), depois de uma verificação de conclusão (um `if` que o envolve, ou um `if ...: continue/return` anterior) que lê a mesma chave do job que o seu `request_id`, sem segurar e esperar, numa função de fluxo; o pacote tem uma liberação e dois ou mais pontos de pedido. Funções de fluxo excluem os despachantes de tick de um `definition.py` e os roteiros `run_*`, que fixam a ordem por conta própria. |

`plausible` (só em `job_shop`) quer dizer etapas em série: no traço de uma função, o pedido
de um recurso B depois de uma liberação, com outro recurso A pedido antes; o roteiro ou o
despachante fixa a ordem, e a liberação não precisa ser da mesma entidade. `plausible`
nunca é candidato a adoção: fica listado à parte, com o seu rótulo, para conferência.
`undetectable` quer dizer que só parte da forma está no código. `no_primitive` quer dizer
que o domínio não tem nenhuma das primitivas do SOSE que o mecanismo usaria (nenhum store,
nenhum pedido, ou menos de dois recursos). Nenhum dos dois refuta a hipótese: um mecanismo
feito à mão, em atributos de entidade, é invisível a estas regras. Um `no_primitive` é
ainda assim uma divergência a decidir: ou a hipótese sai da matriz, ou o domínio guarda o
mecanismo fora das primitivas e é um candidato à adoção do canônico.

**Calibração e especificidade.** Os cinco canônicos passam pelas cinco regras: cada um tem
de sair `verified` para o seu próprio mecanismo e para nenhum outro, nem como `plausible`. **Não hipotetizado** é
um mecanismo `verified` num domínio cujas hipóteses não o listam. **Candidatos a adoção**
(ADR #1091) são os domínios em que o mecanismo sai `verified`, hipotetizado ou não; os
`plausible` ficam fora dessa lista.

<!-- BEGIN GENERATED from canonical-hypotheses.v1.json -->

## Counts

Matrix `1.2.0`: 31 domains, 93 hypotheses: 14 verified, 7 plausible, 34 undetectable, 38 without any primitive; 5 unhypothesised mechanisms verified and 3 plausible.

## Calibration

| Canonical | Own mechanism | Other mechanisms verified | Other mechanisms plausible |
|---|---|---|---|
| `producer_consumer` | `verified` | — | — |
| `sleeping_barber` | `verified` | — | — |
| `dining_philosophers` | `verified` | — | — |
| `readers_writers` | `verified` | — | — |
| `job_shop` | `verified` | — | — |

## Adoption candidates

| Canonical | Domains that reimplement it |
|---|---|
| `producer_consumer` | `airports`, `aviation`, `construction`, `field_service`, `hospitals`, `insurance`, `itsm`, `manufacturing`, `mro`, `p2p` |
| `sleeping_barber` | `hospitals`, `insurance`, `itsm`, `logistics` |
| `dining_philosophers` | `construction`, `hospitals`, `manufacturing`, `mro` |
| `readers_writers` | — |
| `job_shop` | `warehouse_fulfillment` |

## Plausible, not adoption candidates

| Canonical | Domains with the pattern's weaker form (to check by hand) |
|---|---|
| `job_shop` | `cards_payments`, `construction`, `hospitals`, `itsm`, `logistics`, `manufacturing`, `mro`, `p2p`, `record_to_report`, `workforce_recruiting` |

## Hypotheses

| Domain | Hypothesis | Status | Evidence |
|---|---|---|---|
| `airports` | `sleeping_barber` | `undetectable` | servers requested: gate, ground_team, tug; missing: bounded waiting room, overflow or resources.cancel_pending |
| `airports` | `dining_philosophers` | `undetectable` | resources: gate, ground_team, tug; missing: two resources acquired in one block, or hold and wait |
| `airports` | `job_shop` | `undetectable` | resources requested: gate, ground_team, tug; missing: a routed request past a completion check, or serial stages |
| `audit_capa_complaints` | `sleeping_barber` | `undetectable` | servers requested: acc_quality_engineers; missing: bounded waiting room, overflow or resources.cancel_pending |
| `audit_capa_complaints` | `job_shop` | `no_primitive` | fewer than two resources requested |
| `audit_capa_complaints` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `aviation` | `job_shop` | `undetectable` | resources requested: flight_crew, inspection_team, maintenance_bay; missing: a routed request past a completion check, or serial stages |
| `aviation` | `dining_philosophers` | `undetectable` | resources: flight_crew, inspection_team, maintenance_bay; missing: two resources acquired in one block, or hold and wait |
| `aviation` | `sleeping_barber` | `undetectable` | servers requested: flight_crew, inspection_team, maintenance_bay; missing: bounded waiting room, overflow or resources.cancel_pending |
| `cards_payments` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `cards_payments` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `cards_payments` | `sleeping_barber` | `undetectable` | servers requested: authorization_processor, dispute_analyst, settlement_processor; missing: bounded waiting room, overflow or resources.cancel_pending |
| `construction` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/construction/simulation.py::run_happy_path: `crew` requested, a reservation released, then `inspector` requested at src/sose/examples/construction/execution.py:171; also src/sose/examples/construction/simulation.py::run_rework_path: `crew` requested, a reservation released, then `inspector` requested at src/sose/examples/construction/execution.py:171 |
| `construction` | `dining_philosophers` | `verified` | src/sose/examples/construction/execution_resources.py::_ensure_execution_capacity acquires crew, equipment together |
| `construction` | `producer_consumer` | `verified` | bounded store `material_lots` (fifo) at src/sose/examples/construction/runtime.py:135; put at src/sose/examples/construction/materials.py:33; get at src/sose/examples/construction/materials.py:199 |
| `credit_loans` | `sleeping_barber` | `undetectable` | servers requested: collection_agent, credit_analyst; missing: bounded waiting room, overflow or resources.cancel_pending |
| `credit_loans` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `credit_loans` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `energy_utilities` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `energy_utilities` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `energy_utilities` | `readers_writers` | `no_primitive` | no resource request site in the package |
| `field_service` | `sleeping_barber` | `undetectable` | servers requested: field-tech:*; missing: bounded waiting room, overflow or resources.cancel_pending |
| `field_service` | `job_shop` | `undetectable` | resources requested: field-tech:*; missing: a routed request past a completion check, or serial stages |
| `field_service` | `dining_philosophers` | `undetectable` | resources: field-tech:*; missing: two resources acquired in one block, or hold and wait |
| `fleet_management` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `fleet_management` | `job_shop` | `no_primitive` | fewer than two resources requested |
| `fleet_management` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `hospitality` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `hospitality` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `hospitality` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `hospitals` | `sleeping_barber` | `verified` | waiting room `triage_queue` taken before a server request in src/sose/examples/hospitals/patient_flow.py::claim_next_ward_admission; servers requested: clinical_team, icu_bed, procedure_suite, ward_bed |
| `hospitals` | `dining_philosophers` | `verified` | src/sose/examples/hospitals/patient_flow.py::claim_next_ward_admission acquires clinical_team, ward_bed together; src/sose/examples/hospitals/patient_flow.py::reconcile_icu_allocation acquires clinical_team, icu_bed together |
| `hospitals` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/hospitals/simulation.py::run_icu_path: `clinical_team` requested, a reservation released, then `icu_bed` requested at src/sose/examples/hospitals/patient_flow.py:262; also src/sose/examples/hospitals/simulation.py::run_preemption_path: `clinical_team` requested, a reservation released, then `procedure_suite` requested at src/sose/examples/hospitals/procedures.py:81 |
| `insurance` | `sleeping_barber` | `verified` | waiting room `claim_queue` taken before a server request in src/sose/examples/insurance/simulation.py::claim_next_for_assessment; servers requested: claims_adjuster, fraud_investigator, payment_processor |
| `insurance` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `insurance` | `producer_consumer` | `verified` | bounded store `claim_queue` (priority) at src/sose/examples/insurance/foundation.py:178; put at src/sose/examples/insurance/simulation.py:144; get at src/sose/examples/insurance/simulation.py:179 |
| `itsm` | `sleeping_barber` | `verified` | waiting room `incident_queue` taken before a server request in src/sose/examples/itsm/queueing.py::claim_next_incident; servers requested: escalation_manager, support_agent |
| `itsm` | `producer_consumer` | `verified` | bounded store `incident_queue` (priority) at src/sose/examples/itsm/simulation.py:50; put at src/sose/examples/itsm/queueing.py:66; get at src/sose/examples/itsm/queueing.py:117 |
| `itsm` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `logistics` | `sleeping_barber` | `verified` | overflow put to `<_organization_queue(engine.owner_id, 'origin_hub_queue')>` beside a server request in src/sose/examples/logistics/simulation.py::reconcile_origin_hub; servers requested: delivery_courier, destination_dock, origin_dock, pickup_courier, transfer_vehicle |
| `logistics` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `logistics` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/logistics/simulation.py::run_failed_retry_path: `pickup_courier` requested, a reservation released, then `origin_dock` requested at src/sose/examples/logistics/simulation.py:257; also src/sose/examples/logistics/simulation.py::run_happy_path: `pickup_courier` requested, a reservation released, then `origin_dock` requested at src/sose/examples/logistics/simulation.py:257 |
| `manufacturing` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/manufacturing/workload_flow.py::_start_round: `operator` requested, a reservation released, then `machine` requested at src/sose/examples/manufacturing/workload_flow.py:106; also src/sose/examples/manufacturing/workload_flow.py::reconcile_cases: `operator` requested, a reservation released, then `machine` requested at src/sose/examples/manufacturing/workload_flow.py:106 |
| `manufacturing` | `dining_philosophers` | `verified` | src/sose/examples/manufacturing/simulation_resources.py::reconcile_setup_resources acquires machine, operator together; src/sose/examples/manufacturing/workload_flow.py::_acquire acquires machine, operator together |
| `manufacturing` | `producer_consumer` | `verified` | bounded store `raw_material_lots` (fifo) at src/sose/examples/manufacturing/simulation.py:101; bounded store `wip_buffer` (fifo) at src/sose/examples/manufacturing/simulation.py:102; put at src/sose/examples/manufacturing/simulation_material.py:30; get at src/sose/examples/manufacturing/simulation_material.py:142 |
| `marketing_funnel` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `marketing_funnel` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `marketing_funnel` | `readers_writers` | `no_primitive` | no resource request site in the package |
| `mro` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/mro/simulation.py::reconcile_start: `technician` requested, a reservation released, then `maintenance_bay` requested at src/sose/examples/mro/simulation_capacity.py:65; also src/sose/examples/mro/simulation.py::run_happy_path: `technician` requested, a reservation released, then `maintenance_bay` requested at src/sose/examples/mro/simulation_capacity.py:65; also src/sose/examples/mro/simulation_capacity.py::reconcile_capacity: `technician` requested, a reservation released, then `maintenance_bay` requested at src/sose/examples/mro/simulation_capacity.py:65 |
| `mro` | `dining_philosophers` | `verified` | src/sose/examples/mro/simulation_capacity.py::reconcile_capacity acquires maintenance_bay, technician together |
| `mro` | `sleeping_barber` | `undetectable` | servers requested: maintenance_bay, technician; missing: bounded waiting room, overflow or resources.cancel_pending |
| `order_to_cash` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `order_to_cash` | `sleeping_barber` | `undetectable` | servers requested: collection_agent, fulfillment_team; missing: bounded waiting room, overflow or resources.cancel_pending |
| `order_to_cash` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `p2p` | `producer_consumer` | `verified` | bounded store `received_lots` (fifo) at src/sose/examples/p2p/foundation.py:177; put at src/sose/examples/p2p/inventory.py:251; get at src/sose/examples/p2p/inventory.py:288 |
| `p2p` | `sleeping_barber` | `undetectable` | servers requested: inspector, receiving_dock; missing: bounded waiting room, overflow or resources.cancel_pending |
| `p2p` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `product_usage` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `product_usage` | `readers_writers` | `no_primitive` | no resource request site in the package |
| `product_usage` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `record_to_report` | `readers_writers` | `undetectable` | requested capacity kinds: exclusive; missing: an exclusive gate contended by two request classes beside a shared resource |
| `record_to_report` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `record_to_report` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/record_to_report/simulation.py::run_adjustment_path: `posting_processor` requested, a reservation released, then `reconciliation_analyst` requested at src/sose/examples/record_to_report/simulation.py:114; also src/sose/examples/record_to_report/simulation.py::run_happy_path: `posting_processor` requested, a reservation released, then `reconciliation_analyst` requested at src/sose/examples/record_to_report/simulation.py:114 |
| `sales_pipeline` | `sleeping_barber` | `undetectable` | servers requested: <v.rep_resource(rep_key)>; missing: bounded waiting room, overflow or resources.cancel_pending |
| `sales_pipeline` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `sales_pipeline` | `readers_writers` | `undetectable` | requested capacity kinds: unresolved; missing: an exclusive gate contended by two request classes beside a shared resource |
| `security_operations` | `sleeping_barber` | `undetectable` | servers requested: secops_analysts; missing: bounded waiting room, overflow or resources.cancel_pending |
| `security_operations` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `security_operations` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `software_delivery` | `job_shop` | `undetectable` | resources requested: ci_runner, on_call_responder, production_deploy_lock; missing: a routed request past a completion check, or serial stages |
| `software_delivery` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `software_delivery` | `dining_philosophers` | `undetectable` | resources: ci_runner, on_call_responder, production_deploy_lock; missing: two resources acquired in one block, or hold and wait |
| `storefront` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `storefront` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `storefront` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `subscription_saas` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `subscription_saas` | `readers_writers` | `no_primitive` | no resource request site in the package |
| `subscription_saas` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `telecom` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `telecom` | `sleeping_barber` | `undetectable` | servers requested: provisioning_worker; missing: bounded waiting room, overflow or resources.cancel_pending |
| `telecom` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |
| `transit` | `sleeping_barber` | `no_primitive` | no resource request site in the package |
| `transit` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `transit` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `warehouse_fulfillment` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `warehouse_fulfillment` | `job_shop` | `verified` | route: `<str(task.attributes['resource_name'])>` chosen from the job's data, requested past a completion check on the same job key, at src/sose/examples/warehouse_fulfillment/service_tasks.py:94 (src/sose/examples/warehouse_fulfillment/service_tasks.py::_start_service_task_if_capacity_available); route: `<stage.resource>` chosen from the job's data, requested past a completion check on the same job key, at src/sose/examples/warehouse_fulfillment/workload.py:197 (src/sose/examples/warehouse_fulfillment/workload.py::_start); release at src/sose/examples/warehouse_fulfillment/service_tasks.py:169 |
| `warehouse_fulfillment` | `dining_philosophers` | `undetectable` | resources: fulfillment_picker, packing_station, shipping_dock; missing: two resources acquired in one block, or hold and wait |
| `warehouse_management` | `producer_consumer` | `no_primitive` | no StoreDefinition in the package |
| `warehouse_management` | `dining_philosophers` | `no_primitive` | fewer than two resources defined |
| `warehouse_management` | `job_shop` | `no_primitive` | fewer than two resources requested |
| `workforce_recruiting` | `sleeping_barber` | `undetectable` | servers requested: interviewer, recruiter; missing: bounded waiting room, overflow or resources.cancel_pending |
| `workforce_recruiting` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/workforce_recruiting/recruiting.py::advance_applications: `recruiter` requested, a reservation released, then `interviewer` requested at src/sose/examples/workforce_recruiting/recruiting.py:140; also src/sose/examples/workforce_recruiting/simulation.py::reconcile_workforce: `recruiter` requested, a reservation released, then `interviewer` requested at src/sose/examples/workforce_recruiting/recruiting.py:140 |
| `workforce_recruiting` | `readers_writers` | `undetectable` | requested capacity kinds: shared; missing: an exclusive gate contended by two request classes beside a shared resource |

## Unhypothesised mechanisms

| Domain | Canonical | Status | Evidence |
|---|---|---|---|
| `airports` | `producer_consumer` | `verified` | bounded store `departure_queue` (priority) at src/sose/examples/airports/simulation.py:107; put at src/sose/examples/airports/simulation_departures.py:83; get at src/sose/examples/airports/simulation_departures.py:311 |
| `aviation` | `producer_consumer` | `verified` | bounded store `maintenance_queue` (priority) at src/sose/examples/aviation/simulation.py:118; bounded store `part_lots` (priority) at src/sose/examples/aviation/simulation.py:121; put at src/sose/examples/aviation/simulation_maintenance.py:81; get at src/sose/examples/aviation/simulation_maintenance.py:177 |
| `cards_payments` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/cards_payments/paths.py::run_dispute_path: `authorization_processor` requested, a reservation released, then `settlement_processor` requested at src/sose/examples/cards_payments/simulation.py:202; also src/sose/examples/cards_payments/paths.py::run_happy_path: `authorization_processor` requested, a reservation released, then `settlement_processor` requested at src/sose/examples/cards_payments/simulation.py:202; also src/sose/examples/cards_payments/paths.py::run_refund_path: `authorization_processor` requested, a reservation released, then `settlement_processor` requested at src/sose/examples/cards_payments/simulation.py:202; also src/sose/examples/cards_payments/paths.py::run_retry_path: `authorization_processor` requested, a reservation released, then `settlement_processor` requested at src/sose/examples/cards_payments/simulation.py:202 |
| `field_service` | `producer_consumer` | `verified` | bounded store `field_parts` (filter) at src/sose/examples/field_service/foundation.py:159; put at src/sose/examples/field_service/foundation.py:180; get at src/sose/examples/field_service/simulation.py:59 |
| `hospitals` | `producer_consumer` | `verified` | bounded store `triage_queue` (priority) at src/sose/examples/hospitals/runtime.py:116; put at src/sose/examples/hospitals/patient_flow.py:59; get at src/sose/examples/hospitals/patient_flow.py:133 |
| `itsm` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/itsm/simulation.py::run_escalation_path: `support_agent` requested, a reservation released, then `escalation_manager` requested at src/sose/examples/itsm/simulation.py:147; also src/sose/examples/itsm/workload.py::reconcile_cases: `escalation_manager` requested, a reservation released, then `support_agent` requested at src/sose/examples/itsm/workload.py:258 |
| `mro` | `producer_consumer` | `verified` | bounded store `spare_part_lots` (fifo) at src/sose/examples/mro/simulation.py:86; put at src/sose/examples/mro/simulation_parts.py:36; get at src/sose/examples/mro/simulation_parts.py:163 |
| `p2p` | `job_shop` | `plausible` | serial stages, not routed work: src/sose/examples/p2p/receiving.py::reconcile_receiving_resources: `receiving_dock` requested, a reservation released, then `inspector` requested at src/sose/examples/p2p/receiving.py:43; also src/sose/examples/p2p/simulation.py::run_happy_path: `receiving_dock` requested, a reservation released, then `inspector` requested at src/sose/examples/p2p/receiving.py:43 |

<!-- END GENERATED -->
