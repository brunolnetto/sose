# Organização integrada (Unification) — modelo de referência (#791)

- **Status:** modelo de referência (reference modeling); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition` e não é admissão.
- **Rastreamento:** #791 → #782 → #779. Depende de #790 ([arquétipos âncora](organization-anchor-archetypes.md)), #787 ([estrutura](organization-structure-model.md)), #788 ([operating model](organization-operating-model.md)), #789 ([direitos de decisão](organization-decision-rights-model.md)) e #786 ([crosswalk](organization-framework-crosswalk.md)).
- **Machine-readable e verificação:** [`organization-archetype-models.v1.json`](organization-archetype-models.v1.json), validado por `tests/unit/sose/examples/test_organization_archetype_models.py`; todas as tabelas e o diagrama abaixo são renderizados da JSON por `test_organization_archetype_models_docs.py`. Contrato comum, status de evidência e invariantes: [organization-archetype-models.md](organization-archetype-models.md).
- **Modelo:** `model_unification` — Organização integrada (Unification). Empresa comercial com varejo, atacado e centro de distribuição sobre o mesmo cadastro, o mesmo fluxo de pedido e o mesmo processo verificado, com serviços compartilhados e decisões centrais nos domínios integrados.
- **Âncora (#790):** `790:anchor:anchor_unification`; quadrante `788:archetype:unification`; avaliação principal `u_ref`.
- **Caso candidato:** Trading / retail / distribution enterprise (matriz: `matrix:organization:trading_company`; status `candidato_parcial`). O Trading Company só demonstra integração entre componentes de domínio de um único owner (TD1–TD4); unidades #787, padronização entre unidades e serviço compartilhado executando continuam desejados (TW1–TW6).

## 1. Escopo e limites

Este documento especifica o modelo de referência do quadrante **Unification** (alta integração, alta padronização) como uma empresa comercial sintética com **varejo**, **atacado/distribuição B2B** e **centro de distribuição** sobre o mesmo cadastro, o mesmo fluxo de pedido e o mesmo processo verificado, mais um **centro de serviços compartilhados** (dados mestres, compras, contas a pagar/receber).

- **Caso candidato:** Trading / retail / distribution enterprise. Os fluxos executáveis *customer-demand* e *replenishment* do Trading Company aparecem só como evidência de **fluxo composto entre componentes de domínio de um único owner** (TD1–TD4 do #790). Unidades #787, padronização entre unidades, controles testados por unidade e serviço compartilhado executando continuam `desired` (TW1–TW6); o invariante `trading_company_overclaim` impede o contrário.
- **Não é** `OrganizationDefinition`, admissão nem runtime; não edita a matriz (#783/#797) nem o #790.

## 2. Diagrama: unidades, relações, owners, decisões e fronteiras

Arestas sólidas: pertencimento (`membro legal`/`membro operational`); duplas: controle/propriedade; tracejadas: serviço compartilhado, delegação, informação e **dependências operacionais** (`depende: …`, do dependente para o provedor). Cada nó mostra os domínios de que é owner (componentes vinculados) e as classes de decisão que titula, com o modo (`central`, `delegated`, `local`, `joint`).

```mermaid
flowchart LR
  subgraph UB1["Companhia comercial (uma entidade legal)"]
    co_u["Companhia comercial<br/>legal_entity<br/>decide: central product_process_standards, central procurement, central pricing, central risk_compliance, central capacity_allocation"]
    bu_ret["Varejo (lojas e canal digital)<br/>business_unit<br/>owner: order_to_cash, cards_payments<br/>decide: delegated pricing, local workforce"]
    bu_ata["Atacado e distribuição B2B<br/>business_unit<br/>owner: order_to_cash"]
    dc_u["Centro de distribuição<br/>operating_unit<br/>owner: warehouse_fulfillment, warehouse_management, logistics<br/>decide: local workforce"]
    ssc_u["Serviços compartilhados (dados mestres, compras, finanças)<br/>shared_service_unit<br/>owner: p2p, record_to_report"]
  end
  subgraph UB2["Partes externas"]
    sup_u["Fornecedores<br/>external_party"]
    cus_u["Clientes<br/>external_party"]
  end
  org_u["Perímetro da empresa comercial integrada<br/>organization"]
  co_u -->|membro legal| org_u
  bu_ret -->|membro legal| co_u
  bu_ret -->|membro operational| org_u
  bu_ata -->|membro legal| co_u
  bu_ata -->|membro operational| org_u
  dc_u -->|membro legal| co_u
  dc_u -->|membro operational| org_u
  ssc_u -->|membro legal| co_u
  ssc_u -->|membro operational| org_u
  ssc_u -.->|serviço compartilhado| bu_ret
  ssc_u -.->|serviço compartilhado| bu_ata
  ssc_u -.->|serviço compartilhado| dc_u
  co_u -.->|delegação| bu_ret
  co_u ---|contrato supply| sup_u
  co_u ---|contrato sale| cus_u
  bu_ret -.->|depende: end_to_end_flow| dc_u
  bu_ata -.->|depende: end_to_end_flow| dc_u
  bu_ret -.->|depende: shared_record| ssc_u
  bu_ata -.->|depende: shared_record| ssc_u
  dc_u -.->|depende: shared_record| ssc_u
  bu_ret -.->|depende: shared_service| ssc_u
  bu_ata -.->|depende: shared_service| ssc_u
  dc_u -.->|depende: shared_service| ssc_u
```

| ID | Tipo | Fronteira | Nós | Significado |
| --- | --- | --- | --- | --- |
| UB1 | `legal` | Companhia comercial (uma entidade legal) | `co_u`, `bu_ret`, `bu_ata`, `dc_u`, `ssc_u` | Todas as unidades estão na mesma entidade legal; a integração não depende de contrato interno. |
| UB2 | `external` | Partes externas | `sup_u`, `cus_u` | Fornecedores e clientes participam por contrato e nunca de hierarquias internas. |

## 3. Perfil mínimo

| ID | Perfil mínimo da issue | Realização no modelo | Referências |
| --- | --- | --- | --- |
| UP1 | Múltiplas unidades operacionais ou linhas de negócio sob processos e dados fortemente integrados. | Varejo, atacado e CD avaliados juntos com dados unificados e processo uniforme. | `local:assessment:u_ref`, `787:kind:business_unit`, `787:kind:operating_unit` |
| UP2 | Padrões corporativos compartilhados e decisões centrais para os domínios escolhidos. | Padrão de processo, compras, preço e risco decididos centralmente pela companhia. | `local:allocation:u_std`, `local:allocation:u_proc`, `local:allocation:u_price`, `789:mode:central` |
| UP3 | Visão end-to-end comum para clientes, pedidos, recursos e desempenho. | Cadastro único e fluxo pedido → separação → entrega com um único rastro. | `local:dependency:dp_ret_dc`, `788:facet:end_to_end_flow`, `788:facet:shared_data` |
| UP4 | Serviços compartilhados e responsabilidades locais claramente diferenciados. | O centro de serviços executa compras sem ser titular; escala de turnos é local. | `local:provider:u_ssc`, `local:allocation:u_wf_ret`, `789:provider_role:shared_service` |
| UP5 | Mecanismos de exceção/escalonamento sem destruir a padronização. | Exceção local temporária aprovada pelo dono da política, parâmetro configurável e escalonamento da delegação. | `local:policy:u_exc_dc`, `local:policy:u_par_promo`, `local:rule:u_esc_promo`, `789:policy_layer:local_exception` |

## 4. Consistência com a ficha âncora (#790)

O leitor do #788 lê a avaliação `u_ref` como `unification`, e cada faceta definidora da ficha `anchor_unification` (U1–U4) é observada no polo da ficha (`anchor_pole_mismatch`).

| Propriedade da ficha | Faceta | Polo da ficha | Nível no modelo | Polo no modelo |
| --- | --- | --- | --- | --- |
| U1 | `shared_data` | alto | `unified` | alto |
| U2 | `end_to_end_flow` | alto | `unified` | alto |
| U3 | `process` | alto | `uniform` | alto |
| U4 | `controls` | alto | `uniform` | alto |

## 5. Processos/capacidades × domínios SOSE

Status: `demonstrated` (teste executável citado, válido só no escopo declarado), `modeled` (só neste modelo sintético) e `desired` (sem evidência, com bloqueio).

| ID | Processo/capacidade | Domínio SOSE | Owner | Decisão | Status | Escopo | Leitura | Âncora #790 | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UC1 | Captura e faturamento de pedido | `order_to_cash` | `bu_ret` | `u_price` | `demonstrated` | entre componentes de domínio | O pedido O2C compõe-se com fulfillment, estoque do WM e logística num único fluxo correlacionado. | `790:trading_demonstrated:TD1`, `790:trading_demonstrated:TD2` | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock`<br>`tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_preserves_boundary_and_domain_causality`<br>`src/sose/composition/trading_company_customer.py::run_customer_demand_path` |
| UC2 | Pagamento do pedido | `cards_payments` | `bu_ret` | `u_risk` | `demonstrated` | entre componentes de domínio | O pedido entregue solicita o pagamento (`o2c.payment_requested`) na mesma cadeia causal. | `790:trading_demonstrated:TD1` | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_preserves_boundary_and_domain_causality` |
| UC3 | Separação contra estoque único | `warehouse_fulfillment` | `dc_u` | `u_std` | `demonstrated` | entre componentes de domínio | O fulfillment reserva e consome o estoque do WM sem lotes próprios. | `790:trading_demonstrated:TD3` | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock` |
| UC4 | Registro único de estoque e reposição | `warehouse_management` | `dc_u` | `u_std` | `demonstrated` | entre componentes de domínio | A reposição entrega o recebimento ao mesmo registro de estoque do WM. | `790:trading_demonstrated:TD3` | `tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_path_keeps_warehouse_management_as_stock_owner`<br>`tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_domain_events_share_composition_correlation` |
| UC5 | Expedição e entrega | `logistics` | `dc_u` | `u_cap` | `demonstrated` | entre componentes de domínio | A expedição consome o `warehouse.dispatch_ready` e devolve a entrega ao O2C na mesma correlação. | `790:trading_demonstrated:TD1` | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_preserves_boundary_and_domain_causality` |
| UC6 | Compras por serviço compartilhado | `p2p` | `ssc_u` | `u_proc` | `modeled` | — | O centro de serviços executa compras para as três unidades sob alocação central; existe só neste modelo de referência. | — | — |
| UC7 | Fechamento contábil comum | `record_to_report` | `ssc_u` | `u_risk` | `modeled` | — | Lançamentos das três unidades no mesmo plano de contas; existe só neste modelo de referência. | — | — |
| UC8 | Atacado no mesmo processo de pedido | `order_to_cash` | `bu_ata` | `u_std` | `desired` | — | Duas unidades #787 executando O2C com a mesma definição de processo; cada domínio roda uma única vez no Trading Company. | `790:trading_desired:TW1`, `790:trading_desired:TW4` | bloqueio: [organization-assets-baseline-audit.md](organization-assets-baseline-audit.md) |
| UC9 | Controles comuns testados por unidade | `order_to_cash` | `bu_ata` | `u_risk` | `desired` | — | Controles de crédito e aprovação testados em mais de uma unidade. | `790:trading_desired:TW3` | bloqueio: [organization-operating-model.md](organization-operating-model.md) |
| UC10 | Serviço compartilhado executando para unidades | `p2p` | `ssc_u` | `u_proc` | `desired` | — | Nenhum serviço compartilhado executa por conta de unidades consumidoras no runtime. | `790:trading_desired:TW5` | bloqueio: [organization-structure-model.md](organization-structure-model.md) |

## 6. Decisões

**Decisões que precisam ser uniformes** (`uniform`): padrão de processo, fornecedores, preço de lista e limites de crédito — uma variante local quebraria o registro único ou o fluxo ponta a ponta. **Decisões delegadas** (`delegated`): promoções do varejo dentro da faixa, com o delegante accountable e escalonamento. **Locais** (`local`): escalas de turnos. A exceção (`u_exc_dc`) é temporária, aprovada pelo dono da política-mãe e não altera a política global.

| ID | Categoria | Alocação | Classe | Escopo | Modo | Titulares | Afetados | Por quê |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UD1 | `uniform` | `u_std` | `product_process_standards` | processo padrão de pedido, separação e reposição | `central` | `co_u` | `bu_ret`, `bu_ata`, `dc_u` | Processo padrão de pedido, separação e reposição: uma variante local quebraria o fluxo ponta a ponta e o registro único. |
| UD2 | `uniform` | `u_proc` | `procurement` | seleção de fornecedores e condições de compra | `central` | `co_u` | `bu_ret`, `bu_ata`, `dc_u` | Fornecedores homologados e condições de compra: o cadastro de fornecedores é único. |
| UD3 | `uniform` | `u_price` | `pricing` | tabela de preços e política comercial | `central` | `co_u` | `bu_ret`, `bu_ata` | Preço de lista por canal: o cliente atendido por varejo e atacado vê o mesmo preço-base. |
| UD4 | `uniform` | `u_risk` | `risk_compliance` | limites de crédito de clientes e controles de aprovação | `central` | `co_u` | `bu_ret`, `bu_ata`, `dc_u`, `ssc_u` | Limites de crédito e controles de aprovação: um cliente tem um único limite em todas as unidades. |
| UD5 | `delegated` | `u_promo` | `pricing` | promoções locais dentro da faixa delegada | `delegated` | `bu_ret` | `bu_ret` | Promoções locais: o varejo decide por delegação, dentro da faixa, com escalonamento à companhia. |
| UD6 | `local` | `u_wf_ret` | `workforce` | escala de turnos da unidade | `local` | `bu_ret` | `bu_ret` | Escala de turnos do varejo: decisão local sobre recurso próprio, sem efeito no padrão. |
| UD7 | `local` | `u_wf_dc` | `workforce` | escala de turnos da unidade | `local` | `dc_u` | `dc_u` | Escala de turnos do CD: local, sujeita a override se violar a jornada máxima. |

| Regra | Tipo | Alocação | Por | Gatilho |
| --- | --- | --- | --- | --- |
| `u_esc_promo` | `escalation` | `u_promo` | `co_u` | Promoção abaixo da margem mínima da faixa delegada. |
| `u_veto_cap` | `veto` | `u_cap` | `bu_ata` | Prioridade retira capacidade já comprometida com contratos B2B. |
| `u_ovr_wf_dc` | `override` | `u_wf_dc` | `co_u` | Escala do CD viola a jornada máxima da política da companhia. |

| Política | Camada | Classe | Owner | Aplica-se a | Enunciado |
| --- | --- | --- | --- | --- | --- |
| `u_pol_std` | `global_policy` | `product_process_standards` | `co_u` | `bu_ret`, `bu_ata`, `dc_u` | Pedido, separação e reposição seguem o processo padrão da companhia. |
| `u_exc_dc` | `local_exception` | `product_process_standards` | `dc_u` | `dc_u` | Inventário cíclico manual no CD durante a troca dos coletores. |
| `u_pol_proc` | `global_policy` | `procurement` | `co_u` | `bu_ret`, `bu_ata`, `dc_u` | Compras só com fornecedores homologados pelos serviços compartilhados. |
| `u_pol_price` | `global_policy` | `pricing` | `co_u` | `bu_ret`, `bu_ata` | Preço de lista único por canal; descontos só dentro da faixa configurável. |
| `u_par_promo` | `configurable_parameter` | `pricing` | `bu_ret` | `bu_ret` | O varejo fixa sua faixa de desconto promocional dentro da política. |

### 6.2 Contratos

| ID | Tema | Partes | Base | Obrigações | Incompatibilidade local |
| --- | --- | --- | --- | --- | --- |
| UK1 | `supply` | `co_u`, `sup_u` | `local:relation:k_sup` | Fornecimento sob condições negociadas centralmente para as três unidades. | — |

## 7. Dependências operacionais

Uma dependência diz que o dependente perde um insumo se o provedor falha. O raio de impacto de cada cenário (§8) e o acoplamento entre unidades (`coupling_pole_mismatch`) são derivados delas.

| ID | Dependente | Provedor | Tipo | Base | Dependência |
| --- | --- | --- | --- | --- | --- |
| dp_ret_dc | `bu_ret` | `dc_u` | `end_to_end_flow` | `local:assessment:u_ref` | Pedidos do varejo só são entregues pela separação e expedição do CD. |
| dp_ata_dc | `bu_ata` | `dc_u` | `end_to_end_flow` | `local:assessment:u_ref` | Pedidos do atacado só são entregues pela separação e expedição do CD. |
| dp_bu_ret_md | `bu_ret` | `ssc_u` | `shared_record` | `local:assessment:u_ref` | A unidade lê e escreve o cadastro único de itens, clientes e estoque. |
| dp_bu_ata_md | `bu_ata` | `ssc_u` | `shared_record` | `local:assessment:u_ref` | A unidade lê e escreve o cadastro único de itens, clientes e estoque. |
| dp_dc_u_md | `dc_u` | `ssc_u` | `shared_record` | `local:assessment:u_ref` | A unidade lê e escreve o cadastro único de itens, clientes e estoque. |
| dp_bu_ret_ss | `bu_ret` | `ssc_u` | `shared_service` | `local:relation:ss_bu_ret` | Compras e contas a pagar/receber da unidade são executadas pelos serviços compartilhados. |
| dp_bu_ata_ss | `bu_ata` | `ssc_u` | `shared_service` | `local:relation:ss_bu_ata` | Compras e contas a pagar/receber da unidade são executadas pelos serviços compartilhados. |
| dp_dc_u_ss | `dc_u` | `ssc_u` | `shared_service` | `local:relation:ss_dc_u` | Compras e contas a pagar/receber da unidade são executadas pelos serviços compartilhados. |

## 8. Cenários de falha

| ID | Tipo | Cenário | Origem | Raio de impacto | Gatilho | Contenção | Resposta | Mecanismos | Status | Escopo | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| US1 | `master_data_divergence` | Divergência de dados mestres | `ssc_u` | `bu_ret`, `bu_ata`, `dc_u` | Um item é cadastrado com unidade de medida errada no cadastro único. | Não há cópia local para conter o erro: ele chega às três unidades (custo da integração alta). | Correção na origem pelo dono do cadastro; a observação de conformidade de dados detecta a divergência; nenhuma unidade cria cadastro paralelo. | `local:dependency:dp_bu_ret_md`, `local:dependency:dp_dc_u_md`, `local:provider:u_ssc` | `modeled` | — | — |
| US2 | `policy_conflict` | Conflito de política de preço | `bu_ret` | — | O varejo quer uma promoção abaixo da margem mínima da faixa delegada. | A decisão é do varejo só dentro da faixa; nenhuma unidade depende operacionalmente do varejo. | Escalonamento à companhia (delegante); a exceção, se aprovada, é registrada como exceção local com fim de vigência, sem mudar a política global. | `local:rule:u_esc_promo`, `local:policy:u_pol_price`, `local:policy:u_par_promo` | `modeled` | — | — |
| US3 | `shared_service_outage` | Indisponibilidade do serviço compartilhado | `ssc_u` | `bu_ret`, `bu_ata`, `dc_u` | O centro de serviços compartilhados fica indisponível (dados mestres e compras). | As três unidades são afetadas; a padronização não é suspensa: nenhuma unidade compra fora dos fornecedores homologados. | Fila de pedidos de compra retida até a volta do serviço; leitura do cadastro em modo somente-leitura; nenhuma delegação nova é criada no incidente. | `local:provider:u_ssc`, `local:policy:u_pol_proc`, `local:allocation:u_proc` | `modeled` | — | — |
| US4 | `unit_outage` | Interrupção do CD | `dc_u` | `bu_ret`, `bu_ata` | O CD para por falha de operação. | Varejo e atacado deixam de entregar: a integração alta propaga a falha entre unidades. | Prioridade de capacidade decidida centralmente na retomada, com veto do atacado para contratos comprometidos. | `local:allocation:u_cap`, `local:rule:u_veto_cap` | `modeled` | — | — |
| US5 | `flow_recovery` | Morte do worker no fluxo integrado | `dc_u` | `bu_ret`, `bu_ata` | O processo que executa o caminho de demanda morre no meio do fluxo. | O fluxo retoma de forma contínua e equivalente; nenhuma etapa é duplicada. | Reinício com recuperação durável; demonstrado só entre componentes de domínio, não entre unidades #787. | `local:dependency:dp_ret_dc` | `demonstrated` | entre componentes de domínio | `tests/integration/sose/composition/test_trading_company_recovery_conformance.py::test_customer_path_is_continuous_equivalent_across_worker_death_and_restart` |

## 9. Propriedades que distinguem este arquétipo dos vizinhos

| ID | Vizinho | Faceta | Polo aqui | Polo no vizinho | Distinção |
| --- | --- | --- | --- | --- | --- |
| UN1 | `anchor_coordination` | `process` | alto | baixo | Unification exige a mesma definição de processo verificada; em Coordination cada unidade executa o seu. |
| UN2 | `anchor_coordination` | `controls` | alto | baixo | Os mesmos controles com teste de operação; Coordination não exige controles comuns. |
| UN3 | `anchor_replication` | `shared_data` | alto | baixo | Unification opera sobre o mesmo registro; em Replication cada unidade tem seus próprios registros. |
| UN4 | `anchor_replication` | `end_to_end_flow` | alto | baixo | Um caso atravessa unidades (varejo → CD); em Replication o caso começa e termina na unidade. |

## 10. Critérios de aceitação do #791

- **Diagrama de unidades, relações, owners, decisões centrais/locais e boundaries:** §2 (Mermaid gerado da estrutura #787, das vinculações de componente, das alocações #789 e das fronteiras).
- **Matriz de processos/capacidades e domínios SOSE com status de evidência:** §5 (`demonstrated` só entre componentes de domínio, com `caminho::símbolo`; `modeled`; `desired` com bloqueio).
- **Exemplos de decisão que precisam ser uniformes e decisões delegadas:** §6 (UD1–UD4 `uniform`, UD5 `delegated`, UD6–UD7 `local`).
- **Cenários de falha: divergência de dados mestres, conflito de política e indisponibilidade de serviço compartilhado:** §8 (US1, US2, US3; mais US4 e US5).
- **Propriedades que distinguem Unification de Coordination e Replication:** §9 (UN1–UN4, polos re-derivados do #788).

## Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada, e as referências abaixo são **bibliográficas e não verificadas**.

- **`mit_cisr_operating_models_2005`** (registro #785, via `XA02` do crosswalk #786): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelo nome do quadrante e pelos eixos integração × padronização. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Contexto bibliográfico dos quatro operating models; **não verificada e não registrada no #785** (lacuna AG02 do #790). Nenhum registro, polo, decisão ou cenário deste modelo depende dela.
