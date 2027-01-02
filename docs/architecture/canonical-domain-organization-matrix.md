# SOSE — Matriz canônicos × domínios × organizações (v1)

> **Evidência em vez de ontologia especulativa.** Inventário versionado associado a `canonical-domain-organization-matrix.v1.json`, conferido por `tests/unit/sose/examples/test_canonical_domain_organization_matrix.py` e, para a reconciliação (#797), por `tests/unit/sose/examples/test_canonical_domain_organization_matrix_reconciliation.py`. Base inicial: `main` em `42778f0` (2026-10-16). As organizações são *templates de composição de domínios*, não arquétipos nem instâncias admitidas (§3.1). Esta matriz não altera `NOT_ADMITTED` do OD-5a.

- **Revisão da matriz:** `1.3.0` (`matrix_version`; esquema `schema_version` `1`, inalterado, de modo que os pinos `1` do #786, #790, #791–#794, #795 e #796 continuam válidos). Histórico no §8.
- **Reconciliação (#797 → #783 → #779):** indexa os [arquétipos âncora](organization-anchor-archetypes.md) (#790), os [modelos de referência](organization-archetype-models.md) (#791–#794), os [cenários de falsificação](organization-archetype-falsification.md) (#795) e o [catálogo de referência](organization-reference-catalog.md) (#796) nas versões fixadas abaixo. Não cria `OrganizationDefinition`, admissão nem runtime: #494–#496 ([roadmap](organizational-composition-roadmap.md), [contrato v1](organization-composition-contract-v1.md), [ADR-0008](decisions/adr-0008-organization-composition-admission.md), [P496-A](organization-component-boundary-runtime-p496.md)) continuam a autoridade sobre composição e runtime, e esta matriz não repete seus contratos. ADR-0003 e OD-5a/OD-5b não são alterados nem reclassificados.

| Pino | Documento | Campo de versão | Versão |
| --- | --- | --- | --- |
| `anchor_archetypes` | `docs/architecture/organization-anchor-archetypes.v1.json` | `selection_version` | `1.0.0` |
| `archetype_models` | `docs/architecture/organization-archetype-models.v1.json` | `models_version` | `1.0.0` |
| `archetype_falsification` | `docs/architecture/organization-archetype-falsification.v1.json` | `scenarios_version` | `1.0.0` |
| `reference_catalog` | `docs/architecture/organization-reference-catalog.v1.json` | `catalog_version` | `1.1.0` |

## Convenções de evidência

| Sinalização | Significado |
| --- | --- |
| **Registrado** | `DomainDefinition(kind="canonical" | "domain")` efetivamente inscrito em `builtin_catalog` |
| **Auditado PC5/PC6** | `ProcessManifest` com `assessment_complete=True`; recursos e contratos listados exatamente como atestados |
| **PC0*** | Limite inferior da auditoria não concluída, **não** prova ausência de processo, recurso ou contrato |
| **Hipótese de canônico** | Comparação de mecanismos úteis ao domínio; **não** é import, composição runtime ou prova de mecanismo executado |
| **Fluxo composto executável delimitado** | `BoundaryConsumerRegistry` com contratos/versionamento reais e testes de fluxo; **não** é `OrganizationInstance` executável genérica nem promoção automática dos produtores a PC6 |
| **Template de composição** | Lista de componentes de domínio potenciais (até a revisão `1.0.0`, "arquétipo proposto"); `owner_id`, `ScheduledJob`, `PhysicalPoolRef` e `config_epoch` ainda sem vínculo/admissão reais; leitura de operating model `inconclusive` (§3.1) |
| **Arquétipo de referência** | Um dos quatro modelos âncora do #790/#791–#794 (`proposed_archetype` no #796): leitura organizacional por quadrante, **não** canônico de concorrência, **não** organização da matriz e nunca admitido (§3.2) |

## 1. Canônicos clássicos (5)

| Padrão | Mecanismo e código |
| --- | --- |
| `producer_consumer` (**P/C**) | Bounded FIFO buffers, backpressure and producer/consumer flow — [registro](../../src/sose/examples/canonical/producer_consumer.py) |
| `sleeping_barber` (**SB**) | Finite service, queue admission and abandonment — [registro](../../src/sose/examples/canonical/sleeping_barber.py) |
| `dining_philosophers` (**DP**) | Concurrent acquisition of multiple scarce resources — [registro](../../src/sose/examples/canonical/dining_philosophers.py) |
| `readers_writers` (**RW**) | Concurrent reads, exclusive writers and priority — [registro](../../src/sose/examples/canonical/readers_writers.py) |
| `job_shop` (**JS**) | Precedence-constrained multi-machine scheduling — [registro](../../src/sose/examples/canonical/job_shop.py) |

`tutorial_job` é um domínio didático de jobs duráveis, deliberadamente excluído da auditoria de processos empresariais; não é um sexto canônico.

## 2. Domínios (22) e decomposição *hipotética* em canônicos

**Regra:** padrão canônico proposto ≠ binding executável. `ProcessManifest.resources` enumera **tipos/names de capacidade atestados** e não endereços de instâncias físicas ou existência de pool partilhado.

| Domínio do catálogo | Canônicos hipotéticos | PC auditado | Recursos auditados (ou ?) | Fronteiras atestadas |
| --- | --- | --- | --- | --- |
| [`airports`](../../src/sose/examples/airports/definition.py) | SB + DP + JS | PC0* | ? (sem auditoria) | ? |
| [`aviation`](../../src/sose/examples/aviation/definition.py) | JS + DP + SB | PC0* | ? (sem auditoria) | ? |
| [`cards_payments`](../../src/sose/examples/cards_payments/definition.py) | P/C + RW + SB | PC5 | `authorization_processor`, `dispute_analyst`, `settlement_processor` | 0 in / 0 out |
| [`construction`](../../src/sose/examples/construction/definition.py) | JS + DP + P/C | PC0* | ? (sem auditoria) | ? |
| [`credit_loans`](../../src/sose/examples/credit_loans/definition.py) | SB + RW + P/C | PC0* | ? (sem auditoria) | ? |
| [`energy_utilities`](../../src/sose/examples/energy_utilities/definition.py) | P/C + DP + RW | PC0* | ? (sem auditoria) | ? |
| [`field_service`](../../src/sose/examples/field_service/definition.py) | SB + JS + DP | PC0* | ? (sem auditoria) | ? |
| [`hospitality`](../../src/sose/examples/hospitality/definition.py) | SB + P/C + DP | PC0* | ? (sem auditoria) | ? |
| [`hospitals`](../../src/sose/examples/hospitals/definition.py) | SB + DP + JS | PC0* | ? (sem auditoria) | ? |
| [`insurance`](../../src/sose/examples/insurance/definition.py) | SB + RW + P/C | PC0* | ? (sem auditoria) | ? |
| [`itsm`](../../src/sose/examples/itsm/definition.py) | SB + P/C + RW | PC0* | ? (sem auditoria) | ? |
| [`logistics`](../../src/sose/examples/logistics/definition.py) | SB + DP + JS | PC5 | `delivery_courier`, `destination_dock`, `origin_dock`, `pickup_courier`, `transfer_vehicle` | 0 in / 0 out |
| [`manufacturing`](../../src/sose/examples/manufacturing/definition.py) | JS + DP + P/C | PC5 | `machine`, `operator` | 0 in / 0 out |
| [`mro`](../../src/sose/examples/mro/definition.py) | JS + DP + SB | PC5 | `maintenance_bay`, `spare_parts`, `technician` | 0 in / 0 out |
| [`order_to_cash`](../../src/sose/examples/order_to_cash/definition.py) | P/C + SB + RW | PC5 | `collection_agent`, `fulfillment_team` | 0 in / 0 out |
| [`p2p`](../../src/sose/examples/p2p/definition.py) | P/C + SB + RW | PC5 | `inspector`, `receiving_dock` | 0 in / 0 out |
| [`record_to_report`](../../src/sose/examples/record_to_report/definition.py) | RW + P/C + JS | PC5 | `close_accountant`, `posting_processor`, `reconciliation_analyst` | 0 in / 0 out |
| [`subscription_saas`](../../src/sose/examples/subscription_saas/definition.py) | P/C + RW + SB | PC0* | ? (sem auditoria) | ? |
| [`telecom`](../../src/sose/examples/telecom/definition.py) | P/C + SB + RW | PC0* | ? (sem auditoria) | ? |
| [`transit`](../../src/sose/examples/transit/definition.py) | SB + DP + P/C | PC0* | ? (sem auditoria) | ? |
| [`warehouse_fulfillment`](../../src/sose/examples/warehouse_fulfillment/definition.py) | P/C + JS + DP | PC6 | `fulfillment_picker`, `packing_station`, `shipping_dock` | 2 in / 3 out |
| [`warehouse_management`](../../src/sose/examples/warehouse_management/definition.py) | P/C + DP + JS | PC5 | `dock`, `forklift`, `truck` | 0 in / 0 out |

*PC0: limite inferior conservador. Só nove dos 22 domínios têm `assessment_complete=True` nesta revisão. Até onde o `ProcessManifest` audita, Warehouse Fulfillment atinge PC6; os outros oito atingem PC5. Fluxos compostos reais não substituem a proveniência e os gates PC6 para cada domínio.

**Contratos com procedência de auditoria PC6:** `warehouse_fulfillment` declara `ingress` `o2c.fulfillment_requested.v1`, `warehouse.inventory_reserved.v1` e `egress` `warehouse.dispatch_ready.v1`, `warehouse.inventory_consumption_requested.v1`, `warehouse.inventory_reservation_requested.v1`. Para os demais PC5, *zero contratos atestados pelo manifest* não quer dizer zero contratos implementados; para PC0*, direção/versionamento permanecem desconhecidos pela auditoria.

### 2.1 Domínios de workload e sem catálogo (9, #1076)

Os oito domínios executáveis do `metric_domain_catalog` (#711) ficam fora do `builtin_catalog`, fixado pela linha de base de bytes do #702, e `fleet_management` (#772) não está em nenhum catálogo. Nenhum está no `ProcessManifest`: a auditoria é o limite inferior PC0*, com recursos e contratos desconhecidos (nulos, não vazios). As hipóteses de canônico seguem a regra da §2 (não são binding executável). Os tipos de entidade, opt-ins e contratos estão no [inventário gerado](organization-inventory.md). Cada hipótese de canônico é conferida contra o código (recursos, stores e o uso deles) na [verificação gerada](canonical-hypotheses.md) (#1092): `verified`, `plausible`, `undetectable` ou `no_primitive`, com a evidência, e os mecanismos não hipotetizados.

| Domínio (`workload_domains`) | Catálogo | Canônicos hipotéticos | PC auditado |
| --- | --- | --- | --- |
| [`audit_capa_complaints`](../../src/sose/examples/audit_capa_complaints/definition.py) | `metric_domain_catalog` | SB + JS + RW | PC0* |
| [`fleet_management`](../../src/sose/examples/fleet_management/definition.py) | `none` | DP + JS + SB | PC0* |
| [`marketing_funnel`](../../src/sose/examples/marketing_funnel/definition.py) | `metric_domain_catalog` | P/C + SB + RW | PC0* |
| [`product_usage`](../../src/sose/examples/product_usage/definition.py) | `metric_domain_catalog` | P/C + RW + SB | PC0* |
| [`sales_pipeline`](../../src/sose/examples/sales_pipeline/definition.py) | `metric_domain_catalog` | SB + P/C + RW | PC0* |
| [`security_operations`](../../src/sose/examples/security_operations/definition.py) | `metric_domain_catalog` | SB + P/C + RW | PC0* |
| [`software_delivery`](../../src/sose/examples/software_delivery/definition.py) | `metric_domain_catalog` | JS + P/C + DP | PC0* |
| [`storefront`](../../src/sose/examples/storefront/definition.py) | `metric_domain_catalog` | P/C + DP + SB | PC0* |
| [`workforce_recruiting`](../../src/sose/examples/workforce_recruiting/definition.py) | `metric_domain_catalog` | SB + JS + RW | PC0* |

## 3. Organização como composição de **componentes de processo**

```mermaid
flowchart TD
  K[Canônico clássico: padrão de concorrência]
  D[Domínio empresarial: ProcessManifest e StateCharts]
  C[ProcessComponent: owner_id + versão + tipos de StateChart]
  O[OrganizationDefinition: estrutura e fingerprint]
  F[BoundaryBinding: contrato causal tipado]
  J[ScheduledJob: relógio e trigger independentes]
  P[PhysicalPoolRef: referência a ledger autoritativo]
  X[OrganizationInstance / runner genérico: #496 pendente]
  K -. hipótese sem contrato runtime .-> D
  D --> C
  C --> O
  F --> O
  J --> O
  P --> O
  O -. admissão/execução ainda não demonstradas .-> X
```


O contrato de estrutura `src/sose/composition/organization.py` implementa `ProcessComponent`, `BoundaryBinding`, `ScheduledJob`, `PhysicalPoolRef`, `OrganizationDefinition` e validação estática. **Organizações abaixo são templates de composição de domínios, não arquétipos nem objetos `OrganizationDefinition` prontos ou admitidos**; por isso todos os proprietários operacionais e pools físicos permanecem explicitamente não vinculados. Nenhuma linha afirma criar StateCharts ou clocks globais.

| Template de composição (antes: arquétipo proposto) | Componentes de domínio (propostos) | Situação |
| --- | --- | --- |
| **Trading Company** (`trading_company`) | `order_to_cash`, `warehouse_fulfillment`, `warehouse_management`, `logistics`, `cards_payments`, `record_to_report`, `p2p` | Dois fluxos delimitados executados (evidência de fronteira/processo, não de organização inteira); runtime genérico pendente |
| **Industrial Manufacturing Company** (`industrial_manufacturer`) | `manufacturing`, `mro`, `warehouse_management`, `p2p`, `logistics`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Construction Company** (`construction_company`) | `construction`, `field_service`, `p2p`, `warehouse_management`, `logistics`, `mro`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Airport Operations Ecosystem** (`airport_ecosystem`) | `airports`, `aviation`, `mro`, `logistics`, `transit`, `hospitality` | Template de composição; sem execução ou admissão atestada |
| **Transport Operator** (`transport_operator`) | `transit`, `mro`, `logistics`, `cards_payments` | Template de composição; sem execução ou admissão atestada |
| **Utility Company** (`utility_operator`) | `energy_utilities`, `field_service`, `mro`, `warehouse_management`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Digital Service Provider** (`digital_service_provider`) | `telecom`, `subscription_saas`, `itsm`, `cards_payments`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Financial Services Group** (`financial_services_group`) | `credit_loans`, `insurance`, `cards_payments`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Hospital Network** (`hospital_network`) | `hospitals`, `warehouse_management`, `p2p`, `mro`, `cards_payments`, `record_to_report` | Template de composição; sem execução ou admissão atestada |
| **Hospitality Operator** (`hospitality_operator`) | `hospitality`, `p2p`, `warehouse_management`, `field_service`, `cards_payments` | Template de composição; sem execução ou admissão atestada |

A mesma definição de domínio pode servir a organizações independentes, mas *compartilhar o módulo* não compartilha `owner_id`, `correlation_id`, entidade, relógio lógico ou reserva física. Para organizações múltiplas, `ProcessComponent` exige binding explícito e a mesma identidade de recurso só pode ser compartilhada quando o ledger autoritativo prova ownership/capacidade.

### 3.1 Reclassificação das dez organizações (#797)

Nenhuma organização da matriz tem componente vinculado a unidade #787 (`owner_binding` = `unbound_template`). Pelos critérios ordenados do #795, o primeiro que se aplica é `single_unit` (menos de duas unidades internas avaliáveis): o veredito é `inconclusive` e nenhuma recebe quadrante. O falsificador F2 (`sector_as_definition`) proíbe ler quadrante pelo setor ou pela lista de domínios. Por isso as dez passam de `proposed_archetype` a `domain_composition_template` — o nome "arquétipo" fica reservado aos quatro modelos de referência (§3.2) — e **nenhuma é substituída**: os cenários do #795 são sintéticos (FG01) e não comparam nenhuma destas organizações, e os ids são citados pelas disposições do #790 e pelos casos candidatos do #791–#794/#796. A disposição do #790 e o arquétipo do catálogo #796 são espelhados sem mudança; o validador re-deriva o critério, o veredito, a disposição e o vínculo de catálogo.

| Organização | Antes | Agora | Veredito | Critério #795 | Falsificadores | Disposição #790 | Âncora | Arquétipo #796 | Decisão | Justificativa |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `trading_company` | `bounded_executable_flows` | `bounded_executable_flows` | `inconclusive` | `single_unit` | `F2` | `candidato_parcial` | `anchor_unification` | `archetype_unification` | `reclassified_not_replaced` | Os dois fluxos executáveis demonstram integração entre componentes de domínio sob um único owner (#790 TD1–TD4), mas nenhum componente está vinculado a unidade #787 (#790 TW4): o critério `single_unit` do #795 decide `inconclusive` antes de qualquer leitura (o #790 lê `undetermined`). Reclassificado como template de composição; não é substituído porque seus fluxos são a única evidência executável de fronteira e o id é citado pelo #790 e pelo #796. |
| `industrial_manufacturer` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `instancia_condicional` | `anchor_coordination` | `archetype_coordination` | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive` e o F2 (`sector_as_definition`) proíbe lê-lo como Coordination pelo setor. Mantém a disposição `instancia_condicional` do #790/#792, válida só sob a condição da ficha; não é substituído porque o cenário `s2_manufatura` do #795 é sintético e não o compara. |
| `construction_company` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `quadrante_nao_atribuido` | — | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o #790 não atribui quadrante e o F2 proíbe atribuí-lo pelo setor. Nenhum cenário do #795 o compara, então não há base para substituí-lo. |
| `airport_ecosystem` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `nao_coberto` | — | — | `reclassified_not_replaced` | Ecossistema de várias organizações (#790 UC2, `nao_coberto`): só nós internos do #787 são avaliáveis e o #795 só cita ecossistemas como critério, sem cenário (FG05). `single_unit` decide `inconclusive`; não há base para substituí-lo. |
| `transport_operator` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `quadrante_nao_atribuido` | — | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o #790 não atribui quadrante e o F2 proíbe atribuí-lo pelo setor. Nenhum cenário do #795 o compara, então não há base para substituí-lo. |
| `utility_operator` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `quadrante_nao_atribuido` | — | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o #790 não atribui quadrante e o F2 proíbe atribuí-lo pelo setor. Nenhum cenário do #795 o compara, então não há base para substituí-lo. |
| `digital_service_provider` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `quadrante_nao_atribuido` | — | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o #790 não atribui quadrante e o F2 proíbe atribuí-lo pelo setor. Nenhum cenário do #795 o compara, então não há base para substituí-lo. |
| `financial_services_group` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `instancia_condicional` | `anchor_diversification` | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem relações de controle nem unidades #787: `single_unit` decide `inconclusive`; o F2 e o caso `n3_legal_group_lookalike` do #795 proíbem ler Diversification pela forma do grupo. O #790 o dispõe como `instancia_condicional` da Diversification, mas o modelo #794 e o catálogo #796 não o tomam como caso candidato (lacuna MG04); não é substituído. |
| `hospital_network` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `quadrante_nao_atribuido` | — | — | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o #790 não atribui quadrante e o F2 proíbe atribuí-lo pelo setor. Nenhum cenário do #795 o compara, então não há base para substituí-lo. |
| `hospitality_operator` | `proposed_archetype` | `domain_composition_template` | `inconclusive` | `single_unit` | `F2` | `instancia_condicional` | `anchor_replication` | `archetype_replication` | `reclassified_not_replaced` | Só uma lista de domínios com rótulo de setor, sem unidades #787 nem avaliação: `single_unit` decide `inconclusive`; o caso `n4_franchise_lookalike` do #795 mostra que contrato de franquia não é padronização. Mantém a disposição `instancia_condicional` do #790/#793, válida só sob a condição da ficha; não é substituído. |

### 3.2 Arquétipos de referência × domínios e processos SOSE

Os quatro arquétipos de referência espelham o catálogo #796 (`proposed_archetype`, `not_admitted`) e são leituras de operating model (#788), separadas dos cinco canônicos de concorrência (§1). Cada linha é uma relação `uses_domain` do catálogo (status `assumed`, fonte `sose_archetype_models`); as capacidades, níveis de evidência e escopos demonstrados são re-derivados do modelo #791–#794, o PC auditado vem do `ProcessManifest` (§2) e os fluxos são os caminhos Trading Company que atravessam o domínio, só para o arquétipo cujo caso candidato é o Trading Company. Uma relação `uses_domain` continua hipótese/assunção: só a capacidade `demonstrated`, com teste `caminho::símbolo` existente, é evidência executável, e só no escopo declarado.

| Arquétipo (#796) | Quadrante | Âncora #790 | Modelo #791–#794 | Status | Admissão | Caso candidato da matriz | Fontes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `archetype_unification` | `unification` | `anchor_unification` | `model_unification` | `proposed_archetype` | `not_admitted` | `trading_company` | `reference_catalog`, `archetype_models` |
| `archetype_coordination` | `coordination` | `anchor_coordination` | `model_coordination` | `proposed_archetype` | `not_admitted` | `industrial_manufacturer` | `reference_catalog`, `archetype_models` |
| `archetype_replication` | `replication` | `anchor_replication` | `model_replication` | `proposed_archetype` | `not_admitted` | `hospitality_operator` | `reference_catalog`, `archetype_models` |
| `archetype_diversification` | `diversification` | `anchor_diversification` | `model_diversification` | `proposed_archetype` | `not_admitted` | — | `reference_catalog`, `archetype_models` |

| Arquétipo (#796) | Domínio | Relação (#796) | Tipo | Status da relação | Capacidades #791–#794 | Níveis de evidência | Escopo demonstrado | PC auditado | Fluxos (fronteira/processo) | Evidências |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `archetype_unification` | `order_to_cash` | `unification_uses_order_to_cash` | `uses_domain` | `assumed` | `UC1`, `UC8`, `UC9` | `demonstrated`, `desired` | entre componentes de domínio | `PC5` | `trading_customer` | 3 |
| `archetype_unification` | `cards_payments` | `unification_uses_cards_payments` | `uses_domain` | `assumed` | `UC2` | `demonstrated` | entre componentes de domínio | `PC5` | `trading_customer` | 1 |
| `archetype_unification` | `warehouse_fulfillment` | `unification_uses_warehouse_fulfillment` | `uses_domain` | `assumed` | `UC3` | `demonstrated` | entre componentes de domínio | `PC6` | `trading_customer` | 1 |
| `archetype_unification` | `warehouse_management` | `unification_uses_warehouse_management` | `uses_domain` | `assumed` | `UC4` | `demonstrated` | entre componentes de domínio | `PC5` | `trading_customer`, `trading_replenishment` | 2 |
| `archetype_unification` | `logistics` | `unification_uses_logistics` | `uses_domain` | `assumed` | `UC5` | `demonstrated` | entre componentes de domínio | `PC5` | `trading_customer` | 1 |
| `archetype_unification` | `p2p` | `unification_uses_p2p` | `uses_domain` | `assumed` | `UC6`, `UC10` | `desired`, `modeled` | — | `PC5` | `trading_replenishment` | 0 |
| `archetype_unification` | `record_to_report` | `unification_uses_record_to_report` | `uses_domain` | `assumed` | `UC7` | `modeled` | — | `PC5` | `trading_customer`, `trading_replenishment` | 0 |
| `archetype_coordination` | `manufacturing` | `coordination_uses_manufacturing` | `uses_domain` | `assumed` | `CC1`, `CC2`, `CC7` | `desired`, `modeled` | — | `PC5` | — | 0 |
| `archetype_coordination` | `p2p` | `coordination_uses_p2p` | `uses_domain` | `assumed` | `CC3` | `modeled` | — | `PC5` | — | 0 |
| `archetype_coordination` | `warehouse_management` | `coordination_uses_warehouse_management` | `uses_domain` | `assumed` | `CC4` | `modeled` | — | `PC5` | — | 0 |
| `archetype_coordination` | `order_to_cash` | `coordination_uses_order_to_cash` | `uses_domain` | `assumed` | `CC5` | `modeled` | — | `PC5` | — | 0 |
| `archetype_coordination` | `logistics` | `coordination_uses_logistics` | `uses_domain` | `assumed` | `CC6` | `demonstrated` | entre duas organizações SOSE autônomas que compartilham um recurso físico (Logistics) | `PC5` | — | 2 |
| `archetype_replication` | `hospitality` | `replication_uses_hospitality` | `uses_domain` | `assumed` | `RC1`, `RC2`, `RC6` | `desired`, `modeled` | — | `PC0` | — | 0 |
| `archetype_replication` | `warehouse_management` | `replication_uses_warehouse_management` | `uses_domain` | `assumed` | `RC3` | `demonstrated` | entre instâncias isoladas de Logistics + WM na mesma persistência; não entre hotéis #787 | `PC5` | — | 1 |
| `archetype_replication` | `p2p` | `replication_uses_p2p` | `uses_domain` | `assumed` | `RC4` | `modeled` | — | `PC5` | — | 0 |
| `archetype_replication` | `cards_payments` | `replication_uses_cards_payments` | `uses_domain` | `assumed` | `RC5` | `modeled` | — | `PC5` | — | 0 |
| `archetype_diversification` | `insurance` | `diversification_uses_insurance` | `uses_domain` | `assumed` | `DC1` | `modeled` | — | `PC0` | — | 0 |
| `archetype_diversification` | `manufacturing` | `diversification_uses_manufacturing` | `uses_domain` | `assumed` | `DC2` | `modeled` | — | `PC5` | — | 0 |
| `archetype_diversification` | `order_to_cash` | `diversification_uses_order_to_cash` | `uses_domain` | `assumed` | `DC3` | `modeled` | — | `PC5` | — | 0 |
| `archetype_diversification` | `record_to_report` | `diversification_uses_record_to_report` | `uses_domain` | `assumed` | `DC4`, `DC5` | `demonstrated`, `desired` | entre componentes de um owner SOSE; não entre subsidiárias #787 | `PC5` | — | 3 |

### 3.3 Organização integrada de comércio (#1029) e fronteiras exigidas (#1076)

`commerce_organization` roda os jobs de `storefront`, `warehouse_fulfillment`, `p2p`, `warehouse_management`, `logistics` numa persistência e numa grade de ticks ([runner](../../src/sose/examples/commerce_organization.py) `CommerceOrganization`, componentes lidos de `src/sose/examples/commerce_run/config.py::COMPONENTS`) e exporta por `sose commerce-export`. Fica em `integrated_organizations`, e não em `organizations`, porque não é um template do #790–#796 e não tem disposição a reconciliar; também não é admissão (`not_an_admission`).

`digital_service_chain` (#1079) roda os jobs de `marketing_funnel`, `sales_pipeline`, `subscription_saas`, `product_usage` da mesma forma ([runner](../../src/sose/examples/digital_service/organization.py) `DigitalServiceProvider`, componentes lidos de `src/sose/examples/digital_service/organization.py::COMPONENTS`); ainda não tem comando de exportação próprio. É a cadeia de lead a uso do produto do template `digital_service_provider`, que não muda: os componentes de um template são domínios auditados, e os da cadeia são de workload.

Cada organização, template ou integrada, declara em `boundary_requirements` as fronteiras de que precisa: produtor, consumidor e fato de negócio, uma por par. O [inventário gerado do código](organization-inventory.md) confronta essas exigências com os contratos que existem e dá, por organização, as fronteiras existentes, as faltantes, a cobertura de fronteiras (`boundary_coverage`: `none`, `partial` ou `complete`) e se um runner de fato a compõe (`executable`: `none` ou `end_to_end`). Quando um contrato novo passa a ligar um par exigido, regenerar o inventário marca a fronteira como existente.

### 3.4 Matrizes de utilização (geradas do JSON, #1076)

Canônicos × domínios (● = hipótese de canônico, não binding executável), para os 22 domínios auditados e os 9 da §2.1:

| Domínio | P/C | SB | DP | RW | JS |
| --- | --- | --- | --- | --- | --- |
| `airports` | · | ● | ● | · | ● |
| `audit_capa_complaints` | · | ● | · | ● | ● |
| `aviation` | · | ● | ● | · | ● |
| `cards_payments` | ● | ● | · | ● | · |
| `construction` | ● | · | ● | · | ● |
| `credit_loans` | ● | ● | · | ● | · |
| `energy_utilities` | ● | · | ● | ● | · |
| `field_service` | · | ● | ● | · | ● |
| `fleet_management` | · | ● | ● | · | ● |
| `hospitality` | ● | ● | ● | · | · |
| `hospitals` | · | ● | ● | · | ● |
| `insurance` | ● | ● | · | ● | · |
| `itsm` | ● | ● | · | ● | · |
| `logistics` | · | ● | ● | · | ● |
| `manufacturing` | ● | · | ● | · | ● |
| `marketing_funnel` | ● | ● | · | ● | · |
| `mro` | · | ● | ● | · | ● |
| `order_to_cash` | ● | ● | · | ● | · |
| `p2p` | ● | ● | · | ● | · |
| `product_usage` | ● | ● | · | ● | · |
| `record_to_report` | ● | · | · | ● | ● |
| `sales_pipeline` | ● | ● | · | ● | · |
| `security_operations` | ● | ● | · | ● | · |
| `software_delivery` | ● | · | ● | · | ● |
| `storefront` | ● | ● | ● | · | · |
| `subscription_saas` | ● | ● | · | ● | · |
| `telecom` | ● | ● | · | ● | · |
| `transit` | ● | ● | ● | · | · |
| `warehouse_fulfillment` | ● | · | ● | · | ● |
| `warehouse_management` | ● | · | ● | · | ● |
| `workforce_recruiting` | · | ● | · | ● | ● |

Domínios × organizações (● = componente da organização; templates da §3 e a organização integrada da §3.3):

| Domínio | `trading_company` | `industrial_manufacturer` | `construction_company` | `airport_ecosystem` | `transport_operator` | `utility_operator` | `digital_service_provider` | `financial_services_group` | `hospital_network` | `hospitality_operator` | `commerce_organization` | `digital_service_chain` | Total |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `airports` | · | · | · | ● | · | · | · | · | · | · | · | · | 1 |
| `audit_capa_complaints` | · | · | · | · | · | · | · | · | · | · | · | · | 0 |
| `aviation` | · | · | · | ● | · | · | · | · | · | · | · | · | 1 |
| `cards_payments` | ● | · | · | · | ● | · | ● | ● | ● | ● | · | · | 6 |
| `construction` | · | · | ● | · | · | · | · | · | · | · | · | · | 1 |
| `credit_loans` | · | · | · | · | · | · | · | ● | · | · | · | · | 1 |
| `energy_utilities` | · | · | · | · | · | ● | · | · | · | · | · | · | 1 |
| `field_service` | · | · | ● | · | · | ● | · | · | · | ● | · | · | 3 |
| `fleet_management` | · | · | · | · | · | · | · | · | · | · | · | · | 0 |
| `hospitality` | · | · | · | ● | · | · | · | · | · | ● | · | · | 2 |
| `hospitals` | · | · | · | · | · | · | · | · | ● | · | · | · | 1 |
| `insurance` | · | · | · | · | · | · | · | ● | · | · | · | · | 1 |
| `itsm` | · | · | · | · | · | · | ● | · | · | · | · | · | 1 |
| `logistics` | ● | ● | ● | ● | ● | · | · | · | · | · | ● | · | 6 |
| `manufacturing` | · | ● | · | · | · | · | · | · | · | · | · | · | 1 |
| `marketing_funnel` | · | · | · | · | · | · | · | · | · | · | · | ● | 1 |
| `mro` | · | ● | ● | ● | ● | ● | · | · | ● | · | · | · | 6 |
| `order_to_cash` | ● | · | · | · | · | · | · | · | · | · | · | · | 1 |
| `p2p` | ● | ● | ● | · | · | · | · | · | ● | ● | ● | · | 6 |
| `product_usage` | · | · | · | · | · | · | · | · | · | · | · | ● | 1 |
| `record_to_report` | ● | ● | ● | · | · | ● | ● | ● | ● | · | · | · | 7 |
| `sales_pipeline` | · | · | · | · | · | · | · | · | · | · | · | ● | 1 |
| `security_operations` | · | · | · | · | · | · | · | · | · | · | · | · | 0 |
| `software_delivery` | · | · | · | · | · | · | · | · | · | · | · | · | 0 |
| `storefront` | · | · | · | · | · | · | · | · | · | · | ● | · | 1 |
| `subscription_saas` | · | · | · | · | · | · | ● | · | · | · | · | ● | 2 |
| `telecom` | · | · | · | · | · | · | ● | · | · | · | · | · | 1 |
| `transit` | · | · | · | ● | ● | · | · | · | · | · | · | · | 2 |
| `warehouse_fulfillment` | ● | · | · | · | · | · | · | · | · | · | ● | · | 2 |
| `warehouse_management` | ● | ● | ● | · | · | ● | · | · | ● | ● | ● | · | 7 |
| `workforce_recruiting` | · | · | · | · | · | · | · | · | · | · | · | · | 0 |

## 4. Fluxos **efetivamente implementados** e contratos causais no código

Os fluxos Trading Company são **evidência de fronteira e de processos executados**, não prova de uma organização inteira (#797):

| Fluxo | Escopo da evidência | Evidência de organização | Limites |
| --- | --- | --- | --- |
| `trading_customer` | `boundary_and_process_execution` | `not_whole_organization` | Prova registros de fronteira tipados e a execução dos processos de domínio do caminho, entre componentes de domínio sob um único owner; não prova unidades #787, padronização entre unidades, OrganizationDefinition admitida nem runtime organizacional genérico (#496). |
| `trading_replenishment` | `boundary_and_process_execution` | `not_whole_organization` | Prova registros de fronteira tipados e a execução dos processos de domínio do caminho, entre componentes de domínio sob um único owner; não prova unidades #787, padronização entre unidades, OrganizationDefinition admitida nem runtime organizacional genérico (#496). |

Estes contratos foram coletados dos registradores de consumidores da Trading Company. Os nomes e versões abaixo são **declarações executáveis de `BoundaryConsumerRegistry`**, não prova de que todos os respectivos domínios foram admitidos PC6 pelo `ProcessManifest`. `o2c.fulfillment_requested` suporta registro v1 e v2 no fluxo; a execução escolhe a versão conforme o contexto. `p2p` no catálogo aparece como `procure_to_pay` no envelope de fronteira (alias **observado**, não renomeação de ownership).

### `trading_customer` — [código](../../src/sose/composition/trading_company_customer.py)

| Produtor (catálogo) | Consumidor (catálogo) | Contrato / versão registrada |
| --- | --- | --- |
| `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v1` |
| `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v2` |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_reservation_requested.v1` |
| `warehouse_management` | `warehouse_fulfillment` | `warehouse.inventory_reserved.v1` |
| `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_consumption_requested.v1` |
| `warehouse_fulfillment` | `logistics` | `warehouse.dispatch_ready.v1` |
| `logistics` | `order_to_cash` | `logistics.delivery_completed.v1` |
| `order_to_cash` | `cards_payments` | `o2c.payment_requested.v1` |
| `cards_payments` | `record_to_report` | `accounting.entry_requested.v1` |

Provas: [test_trading_company_customer_path.py](../../tests/integration/sose/composition/test_trading_company_customer_path.py); [test_trading_company_recovery_conformance.py](../../tests/integration/sose/composition/test_trading_company_recovery_conformance.py); [test_pc6_two_real_customer_paths.py](../../tests/integration/sose/composition/test_pc6_two_real_customer_paths.py) (**executa e verifica a fronteira v2**).

### `trading_replenishment` — [código](../../src/sose/composition/trading_company_replenishment.py)

| Produtor (catálogo) | Consumidor (catálogo) | Contrato / versão registrada |
| --- | --- | --- |
| `warehouse_management` | `p2p` | `warehouse.replenishment_requested.v1` |
| `p2p` | `warehouse_management` | `p2p.inventory_receipt_ready.v1` |
| `p2p` | `record_to_report` | `accounting.entry_requested.v1` |

Provas: [test_trading_company_replenishment_path.py](../../tests/integration/sose/composition/test_trading_company_replenishment_path.py); [test_trading_company_recovery_conformance.py](../../tests/integration/sose/composition/test_trading_company_recovery_conformance.py).

## 5. Recursos físicos: distinguir tipo, instância, reserva, pool e organização

| Camada | O que a matriz efetivamente prova | O que **não** prova |
| --- | --- | --- |
| Manifest de domínio (`resources`) | Tipos/names de capacidade auditados por domínio PC5/PC6 | ID de instância, disponibilidade temporal ou capacidade numérica de qualquer execução particular |
| Fonte autoritativa SOSE | `ResourceDefinition`, `ResourceReservation` e conflitos/fencing em cada operação | Presença de uma instância específica no momento da consulta deste inventário estático |
| `PhysicalPoolRef` organizacional | Identificador/owner de **referência** para um pool externo | Ledger duplicado, owner automaticamente atribuído, pool admitido ou arbitragem global |
| SimPy | Executa requests/grants/release de forma efêmera sob adaptador nativo | Fonte da verdade durável ou semântica de commit distribuído |

**Passo #477:** antes de compor pools entre organizações, certificar identidade de cada lease, reservas autoritativas de capacidade N, espera/retry persistentes, fairness e recuperação PostgreSQL/rede. O pool por organização em [PR #514](https://github.com/brunolnetto/sose/pull/514) é incremental/draft e **não prova compartilhamento multi-organização**.

## 6. Gates de promoção

1. O teste da matriz exige igualdade exata dos **cinco** registros canônicos e **22** domínios do catálogo, excluindo `tutorial_job`, e espelha a maturidade do **manifest** (não de nomes de arquivos). Maturidade PC0* não pode virar PC5 nem recursos desconhecidos virar lista vazia.
2. Recursos, ingressos, egressos e direções auditadas devem ser exatamente os declarados em `ProcessManifest`; a inclusão de contrato tipado requer fonte e proveniência, não strings genéricas. A associação `procure_to_pay` (wire) → `p2p` (catálogo) é explicitamente validada contra o import do domínio real, e não pode ser remapeada por edição do inventário.
3. Os registros de fronteira dos dois fluxos são comparados via AST com `BoundaryConsumerRegistry.register` real — nome, versão, origem e destino (com alias explícito), negando contratos inventados. Cada versão também precisa aparecer em uma **asserção dentro de teste que executa o flow**; um registro de handler sem teste de passagem (como `o2c.fulfillment_requested.v2`) não basta. Adicionalmente, um **teste de execução independente** roda Customer Demand padrão (v1), Customer Demand com `instance_key` (v2) e Replenishment; lê **somente** as mensagens apontadas por `result.message_ids` no `result.persistence`, verifica a correlação de cada mensagem e exige igualdade exata de `(source_domain, destination_domain, contract_name, contract_version)` com o inventário. Strings soltas ou mensagens sem vínculo com o resultado não contam.
4. Arquétipos não podem se autodeclarar executáveis: os dois fluxos têm testes reais, enquanto o executor `OrganizationInstance` aguarda #496 e a heterogeneidade O2C/MRO aguarda #497.
5. Alterações em pertencimento canônico são **hipóteses** a discutir e falsificar caso a caso; não se deve alterar o kernel ou um `DomainDefinition` sem um contrato separado, TDD e ADR quando necessário.
6. O estado científico OD-5a permanece `NOT_ADMITTED`; PC6 genérico, gates físicos #477, #496/#497 e a admissão prospectiva #461 têm escopos separados.
7. Reconciliação (#797): os pinos concordam com os arquivos; canônicos não carregam campo de operating model; a matriz não repete contratos de #494–#496; cada organização continua template com veredito e critério re-derivados pelo #795, disposição #790 e arquétipo #796 espelhados, e só pode ser reclassificada, nunca substituída sem comparação; os mapeamentos espelham o catálogo e o modelo; uma linha só é executável com teste `caminho::símbolo` vindo de capacidade `demonstrated`, e hipótese não carrega evidência; os fluxos Trading Company nunca valem como organização inteira; a cobertura é re-derivada. Cada regra tem um contraexemplo que só ela rejeita.
8. Inventário (#1076): os `workload_domains` são exatamente o `metric_domain_catalog` mais `fleet_management` (22 + 9 = 31 domínios com linha), e todo domínio do código, exceto `tutorial_job`, tem linha; as matrizes de utilização da §3.4 são geradas do JSON; cada exigência de fronteira liga dois componentes da própria organização, uma por par; o inventário gerado reproduz o arquivo byte a byte e falha quando um tipo de entidade ou contrato do código não está nele.

## 7. Cobertura e lacunas (#797)

Itens re-derivados pelo validador: domínios sem arquétipo de referência, organizações sem âncora no #790, organizações não classificadas (veredito diferente de `archetype`), mapeamentos sem capacidade `demonstrated` e mapeamentos sobre domínios PC0*.

| Cobertura | Itens |
| --- | --- |
| `domains_without_archetype` | `airports`, `aviation`, `construction`, `credit_loans`, `energy_utilities`, `field_service`, `hospitals`, `itsm`, `mro`, `subscription_saas`, `telecom`, `transit` |
| `organizations_without_anchor` | `construction_company`, `airport_ecosystem`, `transport_operator`, `utility_operator`, `digital_service_provider`, `hospital_network` |
| `unclassified_organizations` | `trading_company`, `industrial_manufacturer`, `construction_company`, `airport_ecosystem`, `transport_operator`, `utility_operator`, `digital_service_provider`, `financial_services_group`, `hospital_network`, `hospitality_operator` |
| `mappings_without_demonstrated_evidence` | `archetype_unification:p2p`, `archetype_unification:record_to_report`, `archetype_coordination:manufacturing`, `archetype_coordination:p2p`, `archetype_coordination:warehouse_management`, `archetype_coordination:order_to_cash`, `archetype_replication:hospitality`, `archetype_replication:p2p`, `archetype_replication:cards_payments`, `archetype_diversification:insurance`, `archetype_diversification:manufacturing`, `archetype_diversification:order_to_cash` |
| `mappings_on_unaudited_domains` | `archetype_replication:hospitality`, `archetype_diversification:insurance` |

| ID | Lacuna |
| --- | --- |
| MG01 | Nenhuma das dez organizações tem unidade #787 vinculada a componente: todas leem `inconclusive` (`single_unit`); nenhuma recebe quadrante até existir avaliação #788 sobre unidades reais. |
| MG02 | Doze domínios do catálogo não são usados por nenhum dos quatro arquétipos de referência (`domains_without_archetype`); para eles a única associação organizacional é a lista de domínios dos templates, que não classifica (#795 F2). |
| MG03 | Os fluxos Trading Company atravessam fronteiras de `p2p` e `record_to_report`, mas o modelo #791 classifica essas capacidades como `modeled`/`desired`: evidência de fronteira não promove capacidade a `demonstrated`. |
| MG04 | `financial_services_group` é `instancia_condicional` da Diversification no #790, mas o modelo #794 e o catálogo #796 não o tomam como caso candidato (`candidate_organization` nulo); a divergência fica registrada, sem editar #790, #794 nem #796. |
| MG05 | Dois mapeamentos usam domínios sem auditoria de processo (`hospitality`, `insurance`, PC0*): o vínculo é só do modelo de referência. |
| MG06 | O #790 TD4 declara escopo `organização inteira` para a identidade de owner único dos caminhos Trading Company; é afirmação de identidade (`owner_id`), não de comportamento organizacional, e não é reclassificada aqui (#790 fora do escopo). |
| MG07 | Os cenários do #795 são sintéticos (FG01): justificam reclassificar, não substituir; substituir um template exige cenário que compare a própria organização. |

## 8. Histórico

| Versão | Data | Base | Issue | Mudança |
| --- | --- | --- | --- | --- |
| `1.0.0` | 2026-10-16 | `42778f0` | — | Inventário inicial: cinco canônicos, 22 domínios auditados pelo ProcessManifest, dez organizações como arquétipos propostos e dois fluxos Trading Company. |
| `1.1.0` | 2026-12-06 | — | #797 | Reconciliação com #790–#796: as dez organizações passam a templates de composição de domínios com leitura `inconclusive` (#795 `single_unit`, F2), sem substituição; quatro arquétipos de referência mapeados a domínios com relação, escopo e fonte; fluxos Trading Company limitados a evidência de fronteira/processo; lacunas de cobertura. |
| `1.2.0` | 2027-01-01 | — | #1076 | Inventário verificado (#1076): os 8 domínios de workload do `metric_domain_catalog` e `fleet_management` (sem catálogo) entram na matriz com hipóteses de canônico e auditoria PC0*, e a organização de comércio da #1029 também; cada organização declara as fronteiras de que precisa (produtor, consumidor e fato de negócio), e o inventário gerado do código (`organization-inventory.v1.json`) mostra as existentes, as faltantes, a cobertura de fronteiras (`boundary_coverage`) e se um runner compõe a organização (`executable`). |
| `1.3.0` | 2027-01-01 | — | #1079 | Cadeia do provedor de serviço digital (#1079): `digital_service_chain` entra em `integrated_organizations` com os jobs de `marketing_funnel`, `sales_pipeline`, `subscription_saas` e `product_usage` ([runner](../../src/sose/examples/digital_service/organization.py) `DigitalServiceProvider`) e as três fronteiras que exige. O template `digital_service_provider` não muda: seus componentes são domínios auditados, e os da cadeia são de workload. |

Fontes normativas: [Process Canonical Roadmap](process-canonical-roadmap.md), [Organization Composition Contract v1](organization-composition-contract-v1.md), [Organizational Composition Roadmap](organizational-composition-roadmap.md), [ADR-0006 de fronteira causal](decisions/adr-0006-cross-domain-boundary-messages.md).
