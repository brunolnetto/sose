# Arquétipos âncora e critérios de representatividade (#790)

- **Status:** seleção de referência (research / model selection); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition`, não é admissão e não promove os arquétipos propostos da matriz a fatos executáveis.
- **Versão da seleção:** `1.0.0` (machine-readable: [`organization-anchor-archetypes.v1.json`](organization-anchor-archetypes.v1.json)).
- **Modelos fixados:** `organization-structure-model.v1.json` `1.0.0` (#787), `organization-operating-model.v1.json` `1.0.0` (#788), `organization-decision-rights-model.v1.json` `1.0.0` (#789), `organization-framework-crosswalk.v1.json` `1.0.0` (#786) e `canonical-domain-organization-matrix.v1.json` `1` (matriz canônica × domínios × organizações).
- **Rastreamento:** #790 → #782 → #779. Depende de #786 ([crosswalk](organization-framework-crosswalk.md)), #787 ([modelo estrutural](organization-structure-model.md)), #788 ([operating model](organization-operating-model.md)) e #789 ([direitos de decisão](organization-decision-rights-model.md)). Usa o [registro de frameworks](organization-reference-frameworks.md) (#785), a [auditoria de ativos](organization-assets-baseline-audit.md) (#784) e a [matriz](canonical-domain-organization-matrix.md). Relacionadas: #791–#794 (uma ficha completa por arquétipo), #795 ([cenários de falsificação](organization-archetype-falsification.md)), #783 (catálogo e reconciliação).
- **Modelos completos por arquétipo (#791–#794):** [organization-archetype-models.md](organization-archetype-models.md) — [Unification](organization-archetype-unification.md), [Coordination](organization-archetype-coordination.md), [Replication](organization-archetype-replication.md), [Diversification](organization-archetype-diversification.md).
- **Verificação:** `tests/unit/sose/examples/test_organization_anchor_archetypes.py` contém o validador: toda referência resolve num termo do #787, #788, #789 ou da matriz; cada quadrante é coberto exatamente uma vez; todo domínio citado existe na matriz e em `builtin_catalog`; o leitor de arquétipo do #788 re-deriva o quadrante de cada ficha, suas fronteiras de exclusão, seus falsificadores, a leitura das testemunhas e a do Trading Company; evidências `caminho::símbolo` resolvem no código e nos testes; a seleção valida sem violação e cada contraexemplo produz exatamente a violação que declara. `tests/unit/sose/examples/test_organization_anchor_archetypes_docs.py` renderiza cada tabela deste documento a partir da JSON e exige que apareça literalmente aqui.
- **Impacto documental:** nenhum contrato, ADR, modelo (#787/#788/#789), crosswalk ou matriz é editado.

## 1. Escopo, proveniência e limites

Este documento escolhe **quatro arquétipos âncora**, um por quadrante MIT CISR (Unification, Coordination, Replication, Diversification), como pontos de referência para as fichas completas do #791–#794 e para os cenários do #795. Uma âncora é um **template de referência não executável**: um conjunto pequeno de propriedades dos modelos #787/#788/#789 que discrimina o quadrante, não uma empresa, um setor ou uma `OrganizationDefinition`.

- **O que define uma âncora.** Só facetas de integração e padronização do #788, cada uma com polo e observáveis que a sustentam (`defining_properties`). Estrutura #787, direitos de decisão #789, autonomia e domínios são **ilustrativos** e nunca definem o quadrante (H06 do #788, DRH07 do #789).
- **Leitura derivada.** Quadrante, fronteiras de exclusão e falsificadores não são opinião: o validador monta uma avaliação sintética #788 com as facetas da ficha e aplica o leitor de arquétipo do #788 (`reading`).
- **Instâncias setoriais são ilustrações condicionais.** Cada uma traz a condição sobre as facetas observadas sob a qual ilustra a âncora; nenhuma empresa específica vira definição universal do quadrante (guardrail do #782).
- **Proveniência.** Critérios, fichas, polos atribuídos e disposições são hipóteses SOSE (`provenance: sose_hipotese`). A única âncora externa é a recomendação `XA02` do crosswalk (#786), que cita os nomes dos quatro operating models de `mit_cisr_operating_models_2005` com `claim_gate` `citavel_com_ressalva` e **metadados não verificados na fonte primária** (§10).
- **Fora de escopo:** fichas completas (estrutura, autonomia, direitos, fronteiras externas, compartilhamento: #791–#794), cenários comparativos (#795), reconciliação da matriz e catálogo versionado (#783), qualquer mudança de runtime.

## 2. Critérios de seleção

Cada critério é aplicado pelos invariantes listados (§9); `duplicate_id` é invariante de integridade.

| ID | Critério | Enunciado | Invariantes |
| --- | --- | --- | --- |
| SC1 | Distinção semântica (`semantic_distinction`) | Cada quadrante tem exatamente uma âncora; a leitura do #788 sobre as propriedades definidoras de cada âncora é o seu quadrante; dois arquétipos quaisquer discordam de polo em pelo menos uma faceta que ambos declaram; cada âncora tem testemunha nos exemplos do #788 e do #789 lida no seu quadrante; uma organização da matriz ilustra no máximo uma âncora. | `quadrant_coverage`, `pole_mismatch`, `indistinct_pair`, `witness_mismatch`, `shared_instance` |
| SC2 | Cobertura de propriedades (`property_coverage`) | Toda propriedade definidora é uma faceta de integração ou padronização do #788 com polo e observáveis que a sustentam; cada âncora cobre as duas dimensões; nenhuma faceta se repete numa ficha; autonomia, estrutura, direitos de decisão e domínios nunca definem o arquétipo. | `unresolved_ref`, `non_defining_property`, `dimension_not_covered`, `observable_mismatch`, `redundant_property` |
| SC3 | Evidência externa (`external_evidence`) | O nome e o quadrante de cada âncora são citados só pela recomendação XA02 do crosswalk #786 e pelo mapeamento que a sustenta, com o claim gate do registro #785 e a ressalva de metadados não verificados; instâncias ilustrativas não têm evidência externa e são condicionais, e toda organização da matriz recebe uma disposição explícita em vez de um quadrante por setor. | `external_evidence_mismatch`, `sector_as_definition`, `matrix_disposition_mismatch` |
| SC4 | Mapeabilidade aos domínios SOSE (`sose_domain_mapping`) | Todo domínio citado existe na matriz canônica e no catálogo executável; cada âncora inclui os domínios da sua testemunha #788, e a mesma coleção de domínios aparece nos quatro quadrantes, de modo que domínio nunca decide o quadrante. | `unknown_domain`, `witness_domain_missing` |
| SC5 | Possibilidade de falsificação (`falsifiability`) | Cada âncora declara, para cada dimensão, a fronteira de exclusão que a leva a outro quadrante e ao menos um falsificador de faceta única que a torna híbrida, todos recalculados pelo leitor do #788; propriedades demonstradas citam testes executáveis, propriedades só desejadas não citam evidência, e a leitura declarada do Trading Company é a que o #788 deriva do que foi demonstrado. | `missing_exclusion`, `exclusion_mismatch`, `not_falsifiable`, `falsifier_mismatch`, `unresolved_evidence`, `demonstrated_without_test`, `desired_with_evidence`, `reading_mismatch` |

## 3. Candidatos avaliados

Os candidatos sugeridos pelo #790 foram avaliados contra os critérios. Nenhum foi aceito pelo rótulo setorial: o quadrante vem das facetas observadas.

| ID | Candidato | Quadrante sugerido | Decisão | Justificativa |
| --- | --- | --- | --- | --- |
| K1 | Trading Company | `unification` | `candidato_parcial` | Demonstra integração entre componentes de domínio de um único owner (registro único de estoque, fluxo ponta a ponta, dependência causal), mas não tem unidades #787 nem evidência de padronização entre unidades; fica como instância ilustrativa parcial, não como definição do quadrante (§6). |
| K2 | Grupo industrial federado | `coordination` | `condicional` | "Federado" é ambíguo: plantas que compartilham clientes e planejamento com processos próprios leem Coordination; plantas independentes leem Diversification. O quadrante vem das facetas observadas, não do rótulo. |
| K3 | Rede de franquias ou hotéis | `replication` | `aceito_como_ilustracao` | Sustentado por testemunhas sintéticas do #788 (franqueados e lojas próprias) e do #789 (rede de lojas); franquia sem hierarquia societária é representável pelo #787. |
| K4 | Holding diversificada | `diversification` | `aceito_como_ilustracao` | Sustentado pela testemunha do #789 (holding com investimento central e preço local) e do #788; o vínculo é de propriedade e controle (#787), que não implica integração. |

## 4. Fichas-resumo

Cada ficha lista as propriedades definidoras (faceta #788, polo, observáveis que podem sustentá-lo), as fronteiras de exclusão (inverter uma dimensão inteira leva a outro quadrante) e os falsificadores (inverter uma única faceta torna o escopo `hybrid`, pela regra H04 do #788). As leituras são recalculadas pelo validador.

### 4.1 `anchor_unification` — Unification

- **Quadrante:** `788:archetype:unification`
- **Ficha:** Operação integrada e padronizada sobre registros e serviços comuns. Unidades que executam o mesmo processo de forma observavelmente uniforme e operam sobre os mesmos registros e fluxos de ponta a ponta; tipicamente com serviços compartilhados que executam por conta das unidades consumidoras.
- **Testemunhas (leitura derivada pelo #788):** `788:example:same_domains_four_quadrants` → `a_uni`, `789:example:unified_shared_services` → `u_om`
- **Domínios SOSE:** `order_to_cash`, `warehouse_fulfillment`, `warehouse_management`, `logistics`, `cards_payments`, `record_to_report`, `p2p`
- **Estrutura característica (não definidora, #787):** `787:kind:organizational_group`, `787:kind:legal_entity`, `787:kind:shared_service_unit`, `787:relation_type:shared_service_provision`, `787:relation_type:delegation`
- **Direitos de decisão ilustrativos (não definidores, #789):** `789:mode:central`, `789:mode:delegated`, `789:decision_class:procurement`, `789:decision_class:risk_compliance`, `789:provider_role:shared_service`
- **Evidência externa:** recomendação `XA02`, mapeamento `XM06`, fonte `mit_cisr_operating_models_2005` (`citavel_com_ressalva`; metadados não verificados na fonte primária).

| ID | Faceta | Polo | Observáveis | Propriedade definidora |
| --- | --- | --- | --- | --- |
| U1 | `shared_data` | alto | `shared_master_record` | As unidades leem e escrevem o mesmo registro de referência (clientes, itens, fornecedores, estoque) sem cópia local reconciliada. |
| U2 | `end_to_end_flow` | alto | `end_to_end_trace`, `declared_flow_dependency` | Um mesmo caso de negócio atravessa as unidades como um único fluxo rastreável. |
| U3 | `process` | alto | `same_process_definition`, `conformance_observation` | As unidades executam a mesma definição de processo, verificada na execução. |
| U4 | `controls` | alto | `conformance_observation` | As mesmas verificações e aprovações operam nas unidades, com teste de operação. |

| ID | Dimensão invertida | Leitura | Fronteira de exclusão |
| --- | --- | --- | --- |
| UX1 | `integration` | `replication` | Se as unidades seguem o mesmo padrão mas não compartilham registros nem fluxos, a leitura é Replication, não Unification. |
| UX2 | `standardization` | `coordination` | Se as unidades compartilham registros e fluxos mas executam processos próprios, a leitura é Coordination, não Unification. |

| ID | Propriedade | Leitura | Falsificador |
| --- | --- | --- | --- |
| UF1 | U3 | `hybrid` | Uma unidade com processo próprio (padronização de processo no polo baixo) enquanto os controles seguem padrão comum: o escopo é híbrido, não Unification. |
| UF2 | U1 | `hybrid` | Cópias locais reconciliadas apenas por relatório (dados no polo baixo) com fluxo único de ponta a ponta: o escopo é híbrido. |

| Instância | Rótulo | Matriz | Status | Condição |
| --- | --- | --- | --- | --- |
| `inst_trading_company` | Trading Company (fluxos executáveis SOSE) | `trading_company` | `candidato_parcial` | Ilustra apenas a metade de integração, entre componentes de domínio de um único owner; a padronização entre unidades não é demonstrada (§6). |
| `inst_shared_services_group` | Grupo com centro de serviços compartilhados de compras e finanças | — | `condicional` | Só se as facetas observadas de integração e padronização caírem no polo alto para o escopo avaliado. |

### 4.2 `anchor_coordination` — Coordination

- **Quadrante:** `788:archetype:coordination`
- **Ficha:** Unidades com clientes, dados e capacidade comuns e processos próprios. Unidades que dependem de registros, decisões e fluxos comuns (clientes, capacidade, planejamento conjunto), mas executam cada uma o seu processo, sem padrão comum efetivo.
- **Testemunhas (leitura derivada pelo #788):** `788:example:same_domains_four_quadrants` → `a_coo`, `789:example:coordinated_regions` → `c_om`
- **Domínios SOSE:** `order_to_cash`, `warehouse_fulfillment`, `logistics`, `warehouse_management`
- **Estrutura característica (não definidora, #787):** `787:kind:business_unit`, `787:kind:operating_unit`, `787:kind:region`, `787:relation_type:organizational_membership`, `787:view:operational`
- **Direitos de decisão ilustrativos (não definidores, #789):** `789:mode:joint`, `789:mode:central`, `789:mode:local`, `789:decision_class:capacity_allocation`, `789:decision_class:pricing`, `789:rule_kind:escalation`, `789:rule_kind:veto`
- **Evidência externa:** recomendação `XA02`, mapeamento `XM04`, fonte `mit_cisr_operating_models_2005` (`citavel_com_ressalva`; metadados não verificados na fonte primária).

| ID | Faceta | Polo | Observáveis | Propriedade definidora |
| --- | --- | --- | --- | --- |
| C1 | `shared_data` | alto | `shared_master_record` | As unidades operam sobre o mesmo cadastro de clientes ou de capacidade. |
| C2 | `decision_coordination` | alto | `joint_planning_rule`, `single_scope_decision` | Uma regra explícita faz a decisão de uma unidade condicionar a da outra (por exemplo, alocação de capacidade em ciclo conjunto). |
| C3 | `end_to_end_flow` | alto | `end_to_end_trace`, `declared_flow_dependency` | Casos comuns atravessam as unidades como um fluxo rastreável. |
| C4 | `process` | baixo | `common_template` | Cada unidade executa seu próprio processo; um template comum publicado não muda o polo. |
| C5 | `technology` | baixo | `same_platform` | Mesmo produto adquirido com configurações divergentes não é padronização. |

| ID | Dimensão invertida | Leitura | Fronteira de exclusão |
| --- | --- | --- | --- |
| CX1 | `standardization` | `unification` | Se, além de compartilhar dados e decisões, as unidades seguem um padrão comum verificado, a leitura é Unification. |
| CX2 | `integration` | `diversification` | Se as unidades só trocam relatórios ou se reúnem com frequência, sem dependência de execução, a leitura é Diversification. |

| ID | Propriedade | Leitura | Falsificador |
| --- | --- | --- | --- |
| CF1 | C2 | `hybrid` | Reuniões frequentes sem regra que condicione decisões (coordenação no polo baixo) com cadastro e fluxo comuns: híbrido, e reunião nunca prova integração. |
| CF2 | C4 | `hybrid` | Processo comum verificado (polo alto) com tecnologia divergente: híbrido, não Coordination. |

| Instância | Rótulo | Matriz | Status | Condição |
| --- | --- | --- | --- | --- |
| `inst_federated_industrial_group` | Grupo industrial federado com clientes e planejamento de suprimento comuns | `industrial_manufacturer` | `condicional` | Só se as plantas dependerem de cadastro, planejamento ou fluxo comuns com processos próprios; um grupo federado de plantas independentes lê Diversification. |

### 4.3 `anchor_replication` — Replication

- **Quadrante:** `788:archetype:replication`
- **Ficha:** Rede de unidades que replicam um padrão sem compartilhar registros. Unidades (lojas, hotéis, franqueados) que executam o mesmo padrão de processo, tecnologia e controle, cada uma com seus próprios clientes, registros e fluxos.
- **Testemunhas (leitura derivada pelo #788):** `788:example:same_domains_four_quadrants` → `a_rep`, `788:example:same_archetype_different_autonomy` → `f_franchisees`, `789:example:replicated_store_chain` → `r_om`
- **Domínios SOSE:** `order_to_cash`, `warehouse_fulfillment`, `hospitality`, `p2p`
- **Estrutura característica (não definidora, #787):** `787:kind:franchise_network`, `787:role:franchisor`, `787:role:franchisee`, `787:relation_type:contract`, `787:kind:operating_unit`
- **Direitos de decisão ilustrativos (não definidores, #789):** `789:mode:central`, `789:mode:local`, `789:decision_class:product_process_standards`, `789:decision_class:workforce`, `789:policy_layer:global_policy`, `789:policy_layer:configurable_parameter`, `789:policy_layer:local_exception`, `789:provider_role:center_of_excellence`
- **Evidência externa:** recomendação `XA02`, mapeamento `XM05`, fonte `mit_cisr_operating_models_2005` (`citavel_com_ressalva`; metadados não verificados na fonte primária).

| ID | Faceta | Polo | Observáveis | Propriedade definidora |
| --- | --- | --- | --- | --- |
| R1 | `shared_data` | baixo | `reporting_exchange` | Cada unidade tem seus próprios registros; relatórios ao centro não são dados compartilhados. |
| R2 | `end_to_end_flow` | baixo | — | Os casos de negócio começam e terminam em uma unidade. |
| R3 | `process` | alto | `same_process_definition`, `conformance_observation` | As unidades executam o mesmo processo, verificado na execução. |
| R4 | `technology` | alto | `conformance_observation` | Mesma plataforma com a mesma configuração, verificada. |
| R5 | `controls` | alto | `conformance_observation` | Os mesmos controles de operação de unidade, com teste de operação. |

| ID | Dimensão invertida | Leitura | Fronteira de exclusão |
| --- | --- | --- | --- |
| RX1 | `integration` | `unification` | Se as unidades passam a operar sobre um mesmo registro ou fluxo (por exemplo, reservas centrais com estoque comum), a leitura é Unification. |
| RX2 | `standardization` | `diversification` | Se o padrão é só template ou marca, sem execução conforme, a leitura é Diversification. |

| ID | Propriedade | Leitura | Falsificador |
| --- | --- | --- | --- |
| RF1 | R3 | `hybrid` | Manual de marca publicado sem conformidade observada no processo (polo baixo) com tecnologia e controles uniformes: híbrido. |

| Instância | Rótulo | Matriz | Status | Condição |
| --- | --- | --- | --- | --- |
| `inst_hotel_franchise_network` | Rede de hotéis ou franquias com padrão de marca | `hospitality_operator` | `condicional` | Só se o padrão for observado na execução e as unidades não compartilharem registros nem fluxos; um operador hoteleiro único ou com reservas centrais lê outro quadrante. |

### 4.4 `anchor_diversification` — Diversification

- **Quadrante:** `788:archetype:diversification`
- **Ficha:** Holding de negócios operacionalmente independentes. Unidades ou subsidiárias que não dependem de registros, resultados ou decisões umas das outras e definem cada uma seus próprios padrões; o vínculo é societário e financeiro.
- **Testemunhas (leitura derivada pelo #788):** `788:example:same_domains_four_quadrants` → `a_div`, `789:example:diversified_holding` → `d_om`
- **Domínios SOSE:** `order_to_cash`, `warehouse_fulfillment`, `manufacturing`, `insurance`, `record_to_report`
- **Estrutura característica (não definidora, #787):** `787:kind:organizational_group`, `787:kind:legal_entity`, `787:role:controlling_entity`, `787:role:subsidiary`, `787:relation_type:legal_ownership`, `787:relation_type:control`, `787:view:legal`
- **Direitos de decisão ilustrativos (não definidores, #789):** `789:mode:central`, `789:mode:local`, `789:decision_class:capital_investment`, `789:decision_class:pricing`
- **Evidência externa:** recomendação `XA02`, mapeamento `XM03`, fonte `mit_cisr_operating_models_2005` (`citavel_com_ressalva`; metadados não verificados na fonte primária).

| ID | Faceta | Polo | Observáveis | Propriedade definidora |
| --- | --- | --- | --- | --- |
| D1 | `shared_data` | baixo | `reporting_exchange` | Consolidação ou relatório ao grupo depois da execução não é dado compartilhado. |
| D2 | `decision_coordination` | baixo | `reporting_exchange`, `communication_frequency` | Reuniões e relatórios do grupo não condicionam, por regra, as decisões das subsidiárias. |
| D3 | `process` | baixo | `common_template` | Cada unidade define seu processo; política escrita do grupo não muda o polo. |
| D4 | `controls` | baixo | `common_template` | Cada subsidiária opera seus próprios controles; matriz de controles do grupo publicada sem teste de operação não muda o polo. |

| ID | Dimensão invertida | Leitura | Fronteira de exclusão |
| --- | --- | --- | --- |
| DX1 | `integration` | `coordination` | Se as subsidiárias passam a depender de clientes, registros ou fluxos comuns, a leitura é Coordination. |
| DX2 | `standardization` | `replication` | Se as subsidiárias passam a seguir um padrão comum verificado, a leitura é Replication. |

| ID | Propriedade | Leitura | Falsificador |
| --- | --- | --- | --- |
| DF1 | D2 | `hybrid` | Uma regra explícita de planejamento conjunto entre subsidiárias (coordenação no polo alto) com dados separados: híbrido, não Diversification. |

| Instância | Rótulo | Matriz | Status | Condição |
| --- | --- | --- | --- | --- |
| `inst_diversified_holding` | Holding diversificada com subsidiárias em negócios sem relação operacional | `financial_services_group` | `condicional` | Só se as subsidiárias (crédito, seguros) não compartilharem clientes, registros nem fluxos; um grupo financeiro com cadastro único de clientes lê Coordination. |

## 5. Matriz de cobertura

Facetas do #788 usadas como propriedades definidoras × quadrantes (célula: polo; `—`: faceta não definidora daquela âncora). A matriz é derivada das fichas pelo teste de documentação.

| Faceta | `unification` | `coordination` | `replication` | `diversification` |
| --- | --- | --- | --- | --- |
| `shared_data` | alto | alto | baixo | baixo |
| `decision_coordination` | — | alto | — | baixo |
| `end_to_end_flow` | alto | alto | baixo | — |
| `process` | alto | baixo | alto | baixo |
| `technology` | — | baixo | alto | — |
| `controls` | alto | — | alto | baixo |

Regras que impedem sobreposição gratuita:

- **Um quadrante, uma âncora** (`quadrant_coverage`): não há duas âncoras no mesmo quadrante, por setor ou por porte.
- **Discordância observável** (`indistinct_pair`): duas âncoras quaisquer discordam de polo numa faceta que ambas declaram (`shared_data` separa integração alta de baixa; `process` separa padronização alta de baixa).
- **Sem faceta repetida** (`redundant_property`) e **sem instância compartilhada** (`shared_instance`): uma organização da matriz ilustra no máximo uma âncora.
- **O núcleo de domínios é comum** (`order_to_cash`, `warehouse_fulfillment` em todas as fichas, vindos das testemunhas do exemplo `same_domains_four_quadrants` do #788): domínios não discriminam âncoras, e essa sobreposição é intencional, não gratuita.

## 6. Trading Company: propriedades demonstradas e desejadas

O Trading Company foi considerado candidato a Unification. Separando o que os fluxos executáveis demonstram do que só se deseja:

| ID | Propriedade | Polo | Observável | Escopo | Demonstração | Evidência |
| --- | --- | --- | --- | --- | --- | --- |
| TD1 | `788:facet:end_to_end_flow` | alto | `end_to_end_trace` | entre componentes de domínio | Os oito contratos de fronteira do caminho de demanda e os três da reposição compartilham um único `correlation_id`, com cadeia de causação contígua. | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock`<br>`tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_preserves_boundary_and_domain_causality`<br>`tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_domain_events_share_composition_correlation` |
| TD2 | `788:facet:causal_dependency` | alto | `declared_flow_dependency` | entre componentes de domínio | Cada mensagem de fronteira é causada pela anterior (cadeia de `causation_id` contígua) e todas as entregas terminam `CONSUMED`: cada etapa consome o resultado da etapa anterior, em outro domínio. | `src/sose/composition/trading_company_customer.py::run_customer_demand_path`<br>`tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock`<br>`tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_path_keeps_warehouse_management_as_stock_owner` |
| TD3 | `788:facet:shared_data` | alto | `shared_master_record` | entre componentes de domínio | Warehouse Management é a única verdade de estoque: o fulfillment composto reserva e consome o estoque do WM sem lotes próprios, e a reposição entrega o recebimento ao mesmo registro. | `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock`<br>`tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_path_keeps_warehouse_management_as_stock_owner` |
| TD4 | `787:identity:owner_id` | — | — | organização inteira | Um único owner operacional explícito por caminho: o `organization_id` vira `owner_id` do runtime O2C, e a reposição recusa owner vazio. | `src/sose/composition/trading_company_customer.py::run_customer_demand_path`<br>`tests/integration/sose/composition/test_trading_company_replenishment_path.py::test_replenishment_rejects_missing_operational_owner` |

| ID | Propriedade | Polo | O que falta | Bloqueio |
| --- | --- | --- | --- | --- |
| TW1 | `788:facet:process` | alto | Duas ou mais unidades executando o mesmo domínio com o mesmo `process_version` (observável `same_process_definition`): cada domínio roda uma única vez. | [organization-assets-baseline-audit.md](organization-assets-baseline-audit.md) |
| TW2 | `788:facet:data` | alto | Observação de conformidade de dados entre unidades (`conformance_observation`). | [organization-operating-model.md](organization-operating-model.md) |
| TW3 | `788:facet:controls` | alto | Controles comuns testados em mais de uma unidade. | [organization-operating-model.md](organization-operating-model.md) |
| TW4 | `787:kind:operating_unit` | — | Componentes vinculados a unidades #787 distintas: na matriz todos os componentes são `unbound_template` e os fluxos não constroem `OrganizationDefinition` (auditoria #784, D7). | [organization-assets-baseline-audit.md](organization-assets-baseline-audit.md) |
| TW5 | `787:relation_type:shared_service_provision` | — | Nenhum serviço compartilhado executa por conta de unidades consumidoras. | [organization-structure-model.md](organization-structure-model.md) |
| TW6 | `789:mode:central` | — | Nenhuma alocação de direito de decisão (por exemplo, padrão de processo central) está registrada para o Trading Company. | [organization-decision-rights-model.md](organization-decision-rights-model.md) |

**Veredito: `candidato_parcial`.** As propriedades demonstradas (TD1–TD3) são todas de integração e valem **entre componentes de domínio sob um único owner**, não entre unidades #787: na matriz todos os componentes são `unbound_template`, e os fluxos não constroem `OrganizationDefinition` (auditoria #784, A14/D7). Nenhuma faceta de padronização é demonstrada, porque cada domínio roda uma única vez. Pelo leitor do #788, o escopo é `undetermined` (o validador recalcula essa leitura). O Trading Company fica como **instância ilustrativa parcial** da metade de integração da Unification; a ficha da âncora é definida pelas propriedades, com testemunhas sintéticas (`a_uni` do #788 e `unified_shared_services` do #789). Promovê-lo a âncora plena exige TW1–TW6 (lacuna AG03, #791).

## 7. Por que não criar arquétipos por indústria

- **NI1.** A mesma coleção de domínios (order_to_cash e warehouse_fulfillment) ocupa os quatro quadrantes no exemplo do #788: domínio e setor não determinam o quadrante. Referências: `788:example:same_domains_four_quadrants`.
- **NI2.** Os dez arquétipos propostos da matriz são listas de domínios rotuladas por setor; nenhum é ancorado pela recomendação XA02, e cada um pode ocupar qualquer quadrante conforme integração e padronização observadas. Referências: `matrix:organization:trading_company`, `matrix:organization:hospital_network`.
- **NI3.** O crosswalk registra que um operating model não se converte em categorias de processo nem o contrário (XI01), e o registro #785 exclui o uso da fonte MIT CISR como taxonomia de indústrias; um arquétipo por indústria reintroduziria essa conversão. Referências: `788:dimension:integration`, `788:dimension:standardization`.
- **NI4.** Diferenças setoriais que importam aparecem como domínios, estrutura #787 e direitos de decisão #789, que são ortogonais ao quadrante; criar um arquétipo por indústria duplicaria quadrantes sem nova distinção semântica (SC1). Referências: `787:view:legal`, `789:decision_class:product_process_standards`.

Disposição de cada organização proposta da matriz (nenhuma recebe quadrante pelo setor; `instancia_condicional` vale só sob a condição da ficha):

| Organização da matriz | Disposição | Âncora |
| --- | --- | --- |
| `trading_company` | `candidato_parcial` | `anchor_unification` |
| `industrial_manufacturer` | `instancia_condicional` | `anchor_coordination` |
| `construction_company` | `quadrante_nao_atribuido` | — |
| `airport_ecosystem` | `nao_coberto` | — |
| `transport_operator` | `quadrante_nao_atribuido` | — |
| `utility_operator` | `quadrante_nao_atribuido` | — |
| `digital_service_provider` | `quadrante_nao_atribuido` | — |
| `financial_services_group` | `instancia_condicional` | `anchor_diversification` |
| `hospital_network` | `quadrante_nao_atribuido` | — |
| `hospitality_operator` | `instancia_condicional` | `anchor_replication` |

## 8. Casos híbridos e não cobertos

### 8.1 Híbridos

| ID | Caso | Leitura SOSE | Referências | Seguimento |
| --- | --- | --- | --- | --- |
| HY1 | Híbrido por escopo de processo | As mesmas unidades integram e padronizam compras e operam vendas separadamente; a organização não tem um quadrante único e nenhuma âncora a absorve. | `788:example:hybrid_by_process_scope` | #795 |
| HY2 | Organização matricial | A leitura depende da visão e do contêiner: no exemplo do #788, o agrupamento na visão operacional lê Coordination e o agrupamento na visão funcional lê Unification, sem visão privilegiada. | `788:example:matrix_views`, `787:view:functional` | #795 |
| HY3 | Transição no tempo | Um período de transição entre quadrantes é híbrido; âncoras descrevem pontos estáveis, não trajetórias. | `788:example:transition_over_time` | #795 |
| HY4 | Mesmo quadrante, autonomias diferentes | Franqueados e lojas próprias leem Replication com autonomias diferentes; autonomia não define nem distingue âncoras. | `788:example:same_archetype_different_autonomy`, `788:dimension:autonomy` | #793 |
| HY5 | Trading Company sem padronização avaliada | Integração alta entre componentes de domínio sem faceta de padronização avaliada lê `undetermined`, não Unification. | `matrix:organization:trading_company`, `matrix:flow:trading_customer`, `matrix:flow:trading_replenishment` | #791 |

### 8.2 Não cobertos

| ID | Caso | Leitura SOSE | Referências | Seguimento |
| --- | --- | --- | --- | --- |
| UC1 | Organização de uma unidade | Integração e padronização são entre unidades (#788 `too_few_units`); uma organização com uma única unidade avaliável não tem quadrante. | `788:dimension:integration` | — |
| UC2 | Ecossistemas e integração com partes externas | Aeroporto, cadeia de suprimento ou plataforma com várias organizações: só nós internos do #787 são avaliáveis (#788 D06). | `matrix:organization:airport_ecosystem`, `787:kind:external_party` | #795 |
| UC3 | Joint ventures, consórcios e alianças | Arranjos não são unidades avaliáveis; o quadrante só se aplica às unidades internas de cada participante. | `787:kind:joint_venture`, `787:kind:consortium`, `787:kind:alliance` | #783 |
| UC4 | Organização majoritariamente terceirizada | Quando os processos são executados por terceiros, a integração e a padronização relevantes são externas e ficam fora do #788. | `787:role:outsourcer` | — |
| UC5 | Setor público e organizações reguladas | Hipótese SOSE: mandato legal e regulador alteram direitos de decisão e fronteiras externas, não o quadrante; nenhuma âncora específica é proposta. | `787:role:regulator`, `789:decision_class:risk_compliance` | — |

## 9. Invariantes e contraexemplos

Cada código é produzido pelo validador de `tests/unit/sose/examples/test_organization_anchor_archetypes.py`. Contraexemplos aplicam mutações (`set`, `remove`, `append`) a uma cópia da seleção e violam exatamente um invariante.

| Código | Invariante |
| --- | --- |
| `quadrant_coverage` | Os quadrantes das âncoras são exatamente os quatro arquétipos do #788, cada um uma única vez. |
| `pole_mismatch` | O polo de cada propriedade definidora é o polo que o arquétipo do #788 dá à dimensão da faceta, e a leitura do #788 sobre as propriedades da ficha é o seu quadrante. |
| `indistinct_pair` | Duas âncoras de quadrantes diferentes que cobrem as duas dimensões discordam de polo em pelo menos uma faceta declarada por ambas. |
| `witness_mismatch` | Cada âncora tem testemunha nos exemplos do #788 e do #789; cada testemunha existe e a leitura do #788 sobre ela é o quadrante da âncora. |
| `unresolved_ref` | Toda referência `<modelo>:<grupo>:<id>` resolve num termo do grupo declarado no modelo #787, #788, #789 ou na matriz, e o grupo pertence à gramática. |
| `non_defining_property` | Propriedades definidoras são só facetas de integração ou padronização do #788; autonomia, estrutura, direitos de decisão e domínios não definem arquétipo. |
| `dimension_not_covered` | Cada âncora tem ao menos uma propriedade definidora em integração e uma em padronização. |
| `observable_mismatch` | Cada observável citado se aplica à faceta; propriedade no polo alto cita ao menos um observável que o alcança; propriedade no polo baixo só cita observáveis cujo nível máximo fica no polo baixo. |
| `redundant_property` | Uma faceta aparece no máximo uma vez nas propriedades definidoras de uma ficha. |
| `external_evidence_mismatch` | A evidência externa de cada âncora é a recomendação XA02 do crosswalk, um mapeamento que a sustenta e cujo alvo é o quadrante da âncora, com fonte e claim gate iguais aos do registro #785. |
| `sector_as_definition` | Nenhuma ficha declara setor ou indústria, e toda instância ilustrativa é condicionada às facetas observadas. |
| `unknown_domain` | Todo domínio citado existe na matriz canônica e no catálogo executável `builtin_catalog`. |
| `witness_domain_missing` | Os domínios de cada âncora incluem os domínios dos componentes da sua testemunha #788. |
| `missing_exclusion` | Cada âncora declara uma fronteira de exclusão por dimensão. |
| `exclusion_mismatch` | A leitura declarada de cada fronteira é a que o leitor do #788 dá às facetas da ficha com a dimensão invertida. |
| `not_falsifiable` | Cada âncora declara pelo menos um falsificador. |
| `falsifier_mismatch` | Cada falsificador cita uma propriedade da ficha, e sua leitura declarada é a que o leitor do #788 dá às facetas da ficha com só essa faceta invertida. |
| `unresolved_evidence` | Toda evidência `caminho::símbolo` aponta para um arquivo existente que define o símbolo, e todo `blocked_by` aponta para um documento existente. |
| `demonstrated_without_test` | Toda propriedade demonstrada do Trading Company cita ao menos um teste executável. |
| `desired_with_evidence` | Propriedades apenas desejadas não citam evidência. |
| `reading_mismatch` | A leitura declarada do Trading Company é a que o leitor do #788 dá às suas facetas demonstradas. |
| `shared_instance` | Uma organização da matriz ilustra no máximo uma âncora. |
| `matrix_disposition_mismatch` | Cada organização da matriz tem exatamente uma disposição; a âncora citada existe e a ilustra; organização não coberta aparece num caso não coberto. |
| `duplicate_id` | Ids de âncoras, instâncias, casos e itens do Trading Company são únicos; ids de propriedades, fronteiras e falsificadores são únicos na ficha. |

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `two_unification_anchors` | `quadrant_coverage` | Uma segunda âncora para Unification, como se setores diferentes pedissem arquétipos diferentes no mesmo quadrante. |
| `controls_low_in_unification` | `pole_mismatch` | Ficha de Unification com controles no polo baixo. |
| `replication_without_shared_integration_facet` | `indistinct_pair` | Replication descrita só por facetas de integração que a Unification não declara: as duas fichas deixam de discordar numa faceta comum. |
| `witness_reads_another_quadrant` | `witness_mismatch` | A testemunha #788 da Unification é a avaliação lida como Coordination. |
| `witness_without_789_example` | `witness_mismatch` | Âncora sem testemunha no #789. |
| `structure_term_outside_787` | `unresolved_ref` | Estrutura característica cita `holding_company`, termo que o #787 não define. |
| `autonomy_as_defining_property` | `non_defining_property` | Autonomia de decisão usada como propriedade definidora, contra H06 do #788. |
| `structure_kind_as_defining_property` | `non_defining_property` | Serviço compartilhado (#787) usado como propriedade definidora de Unification. |
| `replication_without_integration` | `dimension_not_covered` | Replication definida só por padronização. |
| `meetings_as_high_integration` | `observable_mismatch` | Troca de relatórios citada como prova de dados compartilhados no polo alto. |
| `conformance_for_low_pole` | `observable_mismatch` | Observação de conformidade citada para sustentar processo no polo baixo. |
| `process_declared_twice` | `redundant_property` | A faceta processo aparece duas vezes na ficha de Unification. |
| `evidence_mapping_for_other_quadrant` | `external_evidence_mismatch` | Unification cita o mapeamento XM05, cujo alvo é Replication. |
| `evidence_above_gate` | `external_evidence_mismatch` | Evidência externa citada com claim gate acima do registro #785. |
| `hospitality_as_replication_sector` | `sector_as_definition` | A ficha de Replication declara o setor hoteleiro como definição. |
| `unconditional_instance` | `sector_as_definition` | Rede de hotéis citada como instância de Replication sem condição sobre as facetas observadas. |
| `domain_outside_catalog` | `unknown_domain` | Âncora cita um domínio `retail` que não existe na matriz nem no catálogo. |
| `witness_domain_dropped` | `witness_domain_missing` | Unification omite `warehouse_fulfillment`, domínio da sua testemunha #788. |
| `no_standardization_exclusion` | `missing_exclusion` | Unification sem fronteira para padronização. |
| `exclusion_redirects_wrongly` | `exclusion_mismatch` | Inverter integração em Unification declarado como Diversification. |
| `replication_without_falsifier` | `not_falsifiable` | Replication sem nenhum falsificador. |
| `single_facet_flip_as_new_quadrant` | `falsifier_mismatch` | Uma única faceta discordante declarada como mudança de quadrante, contra H04 do #788. |
| `falsifier_for_missing_property` | `falsifier_mismatch` | Falsificador cita uma propriedade que a ficha não declara. |
| `evidence_test_missing` | `unresolved_evidence` | Propriedade demonstrada cita um teste que não existe. |
| `blocked_by_missing_document` | `unresolved_evidence` | Propriedade desejada bloqueada por documento inexistente. |
| `owner_demonstrated_by_code_only` | `demonstrated_without_test` | Owner único dado como demonstrado só pelo código, sem teste. |
| `desired_standardization_with_evidence` | `desired_with_evidence` | Padronização de processo, apenas desejada, cita o teste do caminho de demanda como evidência. |
| `trading_company_read_as_unification` | `reading_mismatch` | Trading Company declarado Unification sem faceta de padronização demonstrada. |
| `matrix_organization_in_two_anchors` | `shared_instance` | A mesma organização da matriz ilustra Unification e Replication. |
| `matrix_organization_without_disposition` | `matrix_disposition_mismatch` | Uma organização da matriz fica sem disposição. |
| `disposition_to_wrong_anchor` | `matrix_disposition_mismatch` | Disposição aponta o operador hoteleiro para a âncora de Diversification, que não o ilustra. |
| `duplicate_exclusion_id` | `duplicate_id` | Duas fronteiras com o mesmo id na mesma ficha. |

## 10. Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada.

- **`mit_cisr_operating_models_2005`** (registro #785): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelos nomes dos quatro operating models e dos eixos integração × padronização, via `XA02`/`XM03`–`XM06` do crosswalk. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Citada só como referência bibliográfica de contexto para os quatro operating models; **não verificada nesta entrega e não registrada no #785** (lacuna AG02). Nenhuma propriedade, polo ou fronteira desta seleção depende dela.

## 11. Lacunas

| ID | Lacuna |
| --- | --- |
| AG01 | Nenhuma fonte primária foi acessada: a única âncora externa é XA02 (nomes MIT CISR, `citavel_com_ressalva`, metadados não verificados). |
| AG02 | Ross, Weill e Robertson (2006) é citado só como referência bibliográfica não verificada e não está no registro #785; registrá-lo exige atualização do #785. |
| AG03 | A padronização entre unidades do Trading Company não é demonstrada (TW1–TW6); promovê-lo a âncora exige unidades #787 e evidência de padronização (#791). |
| AG04 | As fichas completas por arquétipo (estrutura, autonomia, direitos, fronteiras externas, compartilhamento) são do #791–#794; aqui só há fichas-resumo. |
| AG05 | Cenários comparativos de falsificação com a mesma coleção de domínios são do #795; os falsificadores aqui são de faceta única e dimensão. |
| AG06 | A reconciliação da matriz com as disposições desta seleção é do #783; a matriz não foi editada. |

## 12. Política de versão

- **`selection_versioning`:** SemVer em `selection_version`: MAJOR troca uma âncora, remove critério ou invariante; MINOR adiciona propriedade, falsificador, instância ou caso; PATCH corrige texto.
- **`pins`:** Cada pino repete a versão do modelo citado; mudança MAJOR de #787, #788, #789 ou do crosswalk exige revisar esta seleção na mesma entrega.
- **`counterexamples`:** Todo invariante tem pelo menos um contraexemplo que o viola sozinho.
- **`runtime`:** Esta seleção não altera contratos de runtime; transformar âncoras em `OrganizationDefinition` ou admissão exige ADR própria.

## 13. Critérios de aceitação do #790

- **Critérios de seleção explícitos (distinção semântica, cobertura de propriedades, evidência externa, mapeabilidade aos domínios SOSE, falsificação):** §2, SC1–SC5, cada um com os invariantes que o aplicam e pelo menos um contraexemplo por invariante (§9).
- **Uma ficha-resumo por arquétipo, com propriedades definidoras e fronteiras de exclusão:** §4.1–§4.4; quadrante, fronteiras e falsificadores re-derivados pelo leitor do #788; testemunhas do #788 e do #789 lidas no quadrante da ficha.
- **Justificativa para não criar arquétipos por indústria:** §7 (NI1–NI4) e a disposição explícita das dez organizações da matriz; invariantes `sector_as_definition` e `matrix_disposition_mismatch`.
- **Matriz de cobertura sem sobreposição gratuita:** §5, derivada das fichas; invariantes `quadrant_coverage`, `indistinct_pair`, `redundant_property` e `shared_instance`.
- **Trading Company como candidato a Unification só após separar demonstrado de desejado:** §6, com evidência `caminho::símbolo` resolvida no código e nos testes (`unresolved_evidence`, `demonstrated_without_test`, `desired_with_evidence`, `reading_mismatch`).
- **Casos híbridos e não cobertos:** §8.
