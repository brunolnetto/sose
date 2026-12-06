# Rede replicada (Replication) — modelo de referência (#793)

- **Status:** modelo de referência (reference modeling); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition` e não é admissão.
- **Rastreamento:** #793 → #782 → #779. Depende de #790 ([arquétipos âncora](organization-anchor-archetypes.md)), #787 ([estrutura](organization-structure-model.md)), #788 ([operating model](organization-operating-model.md)), #789 ([direitos de decisão](organization-decision-rights-model.md)) e #786 ([crosswalk](organization-framework-crosswalk.md)).
- **Machine-readable e verificação:** [`organization-archetype-models.v1.json`](organization-archetype-models.v1.json), validado por `tests/unit/sose/examples/test_organization_archetype_models.py`; todas as tabelas e o diagrama abaixo são renderizados da JSON por `test_organization_archetype_models_docs.py`. Contrato comum, status de evidência e invariantes: [organization-archetype-models.md](organization-archetype-models.md).
- **Modelo:** `model_replication` — Rede replicada (Replication). Rede hoteleira com um hotel franqueado, um de subsidiária e uma filial própria que executam o mesmo padrão verificado, cada um com seus próprios registros, hóspedes e recursos.
- **Âncora (#790):** `790:anchor:anchor_replication`; quadrante `788:archetype:replication`; avaliação principal `r_ref`.
- **Caso candidato:** Rede de hotéis ou franquias com operações semelhantes (matriz: `matrix:organization:hospitality_operator`; status `condicional`). Ilustrativo: só se o padrão for observado na execução e os hotéis não compartilharem registros nem fluxos; não é alegação empírica sobre uma empresa específica.

## 1. Escopo e limites

Este documento especifica o modelo de referência do quadrante **Replication** (baixa integração, alta padronização) como uma rede hoteleira sintética com **três hotéis replicados sob três estruturas jurídicas diferentes**: um hotel franqueado (entidade independente, vínculo por contrato de franquia e afiliação à rede), um hotel de subsidiária controlada e uma filial própria da franqueadora.

- **Mesma estrutura jurídica não é presumida:** a franqueadora não alcança o hotel franqueado por hierarquia (#789), então o padrão vale ali por contrato e adoção local, e por decisão central nos hotéis da companhia.
- **Exemplo ilustrativo**, não alegação empírica sobre uma empresa específica.
- **Não é** `OrganizationDefinition`, admissão nem runtime; não edita a matriz nem o #790.

## 2. Diagrama: unidades, relações, owners, decisões e fronteiras

Não há dependência entre hotéis: as únicas arestas `depende: …` vão à plataforma comum (modo comum de tecnologia, não integração). `informação` é o relatório ao centro.

```mermaid
flowchart LR
  subgraph RB1["Franqueadora (hotel próprio, padrões e plataforma)"]
    fzor["Franqueadora e dona da marca<br/>legal_entity<br/>decide: central product_process_standards, central risk_compliance, central capital_investment"]
    htl_o["Hotel próprio (filial)<br/>operating_unit<br/>owner: hospitality, warehouse_management, p2p<br/>decide: local pricing, local workforce"]
    coe_r["Padrões de marca e treinamento<br/>department"]
    plat_r["Plataforma de gestão hoteleira da rede<br/>shared_service_unit<br/>owner: cards_payments"]
  end
  subgraph RB2["Subsidiária controlada"]
    sub_r["Subsidiária hoteleira controlada<br/>legal_entity"]
    htl_s["Hotel da subsidiária<br/>operating_unit<br/>owner: hospitality, warehouse_management<br/>decide: local pricing, local workforce"]
  end
  subgraph RB3["Franqueado (entidade independente)"]
    fzee["Franqueado<br/>legal_entity<br/>decide: local capital_investment"]
    htl_f["Hotel franqueado<br/>operating_unit<br/>owner: hospitality, warehouse_management<br/>decide: local product_process_standards, local pricing, local workforce"]
  end
  subgraph RB4["Rede de franquia"]
    net_r["Rede de franquia<br/>franchise_network"]
  end
  org_r["Perímetro da rede hoteleira<br/>organization"]
  fzor -->|membro legal| org_r
  fzee -->|membro legal| org_r
  sub_r -->|membro legal| org_r
  fzor ==>|controle sole| sub_r
  fzor ---|afiliação franchisor| net_r
  fzee ---|afiliação franchisee| net_r
  fzor ---|contrato franchise| fzee
  coe_r -->|membro legal| fzor
  plat_r -->|membro legal| fzor
  htl_f -->|membro legal| fzee
  htl_s -->|membro legal| sub_r
  htl_o -->|membro legal| fzor
  htl_f -->|membro operational| org_r
  plat_r -.->|serviço compartilhado| htl_f
  htl_f -.-|informação| fzor
  htl_s -->|membro operational| org_r
  plat_r -.->|serviço compartilhado| htl_s
  htl_s -.-|informação| fzor
  htl_o -->|membro operational| org_r
  plat_r -.->|serviço compartilhado| htl_o
  htl_o -.-|informação| fzor
  htl_f -.->|depende: shared_service| plat_r
  htl_s -.->|depende: shared_service| plat_r
  htl_o -.->|depende: shared_service| plat_r
```

| ID | Tipo | Fronteira | Nós | Significado |
| --- | --- | --- | --- | --- |
| RB1 | `legal` | Franqueadora (hotel próprio, padrões e plataforma) | `fzor`, `htl_o`, `coe_r`, `plat_r` | Filial própria na mesma entidade legal da franqueadora. |
| RB2 | `legal` | Subsidiária controlada | `sub_r`, `htl_s` | Controle societário pela franqueadora. |
| RB3 | `legal` | Franqueado (entidade independente) | `fzee`, `htl_f` | Sem controle societário: vínculo só por contrato e afiliação à rede. |
| RB4 | `arrangement` | Rede de franquia | `net_r` | Arranjo, não unidade avaliável. |

## 3. Perfil mínimo

| ID | Perfil mínimo da issue | Realização no modelo | Referências |
| --- | --- | --- | --- |
| RP1 | Várias unidades/sites/franquias com formatos operacionais equivalentes. | Três hotéis com o mesmo formato avaliados juntos. | `local:assessment:r_ref`, `787:kind:operating_unit` |
| RP2 | Padrões, treinamento, marca, compliance e sistemas comuns. | Processo, tecnologia e controles uniformes; contratos mínimos por tema. | `local:contract:RK1`, `local:contract:RK3`, `local:contract:RK5`, `local:provider:r_plat` |
| RP3 | Operação local independente e interações interunidades limitadas. | Nenhuma dependência entre hotéis; só relatório à franqueadora. | `local:relation:ix_htl_f`, `788:observable:reporting_exchange` |
| RP4 | Autoridade central sobre padrões e autoridade local sobre execução/recursos no escopo delegado. | Padrão central nos hotéis da companhia; tarifa, equipe e compras locais. | `local:allocation:r_std`, `local:allocation:r_wf_htl_o`, `789:mode:central`, `789:mode:local` |
| RP5 | Separação entre franqueador/franqueado, controladora/subsidiária e filial própria. | Três estruturas jurídicas distintas para o mesmo formato; a franqueadora não alcança o franqueado por hierarquia. | `local:relation:k_fr`, `local:relation:c_sub_r`, `local:relation:l_htl_o`, `787:role:franchisee`, `787:role:subsidiary` |

## 4. Consistência com a ficha âncora (#790)

O leitor do #788 lê `r_ref` como `replication`, e as facetas R1–R5 da ficha `anchor_replication` estão nos polos da ficha.

| Propriedade da ficha | Faceta | Polo da ficha | Nível no modelo | Polo no modelo |
| --- | --- | --- | --- | --- |
| R1 | `shared_data` | baixo | `informational` | baixo |
| R2 | `end_to_end_flow` | baixo | `none` | baixo |
| R3 | `process` | alto | `uniform` | alto |
| R4 | `technology` | alto | `uniform` | alto |
| R5 | `controls` | alto | `uniform` | alto |

## 5. Processos/capacidades × domínios SOSE

Status: `demonstrated` (teste executável citado, válido só no escopo declarado), `modeled` (só neste modelo sintético) e `desired` (sem evidência, com bloqueio).

| ID | Processo/capacidade | Domínio SOSE | Owner | Decisão | Status | Escopo | Leitura | Âncora #790 | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RC1 | Hospedagem no padrão da marca | `hospitality` | `htl_o` | `r_std` | `modeled` | — | Mesmo processo verificado nos três hotéis, sob três estruturas jurídicas diferentes. | — | — |
| RC2 | Hospedagem no hotel franqueado | `hospitality` | `htl_f` | `r_std_f` | `modeled` | — | O padrão vale por contrato de franquia, não por hierarquia: a franqueadora não alcança o hotel franqueado (#789). | — | — |
| RC3 | Almoxarifado por hotel | `warehouse_management` | `htl_s` | `r_wf_htl_s` | `demonstrated` | entre instâncias isoladas de Logistics + WM na mesma persistência; não entre hotéis #787 | Duas instâncias do mesmo componente com as mesmas entradas não compartilham identidades nem estoque. | — | `tests/integration/sose/composition/test_pc6_scoped_logistics_warehouse.py::test_two_isolated_logistics_and_warehouse_instances_survive_restart` |
| RC4 | Compras locais do hotel próprio | `p2p` | `htl_o` | `r_wf_htl_o` | `modeled` | — | Recurso local no escopo delegado; sem central de compras comum. | — | — |
| RC5 | Cobrança na plataforma comum | `cards_payments` | `plat_r` | `r_risk` | `modeled` | — | Mesma tecnologia, sem registro compartilhado de hóspedes entre hotéis. | — | — |
| RC6 | Conformidade observada entre unidades #787 | `hospitality` | `htl_f` | `r_std_f` | `desired` | — | Observação de conformidade de processo entre unidades vinculadas a nós #787. | — | bloqueio: [organization-operating-model.md](organization-operating-model.md) |

## 6. Decisões

**Padronizados** (`uniform`): padrão de operação e conformidade nos hotéis da companhia. **Locais** (`local`): tarifa, equipe, compras e, no franqueado, a adoção do padrão obrigada por contrato. Override da franqueadora só sobre a tarifa dos hotéis que ela alcança.

| ID | Categoria | Alocação | Classe | Escopo | Modo | Titulares | Afetados | Por quê |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RD1 | `uniform` | `r_std` | `product_process_standards` | padrão de operação de hotel da marca | `central` | `fzor` | `htl_s`, `htl_o` | Padrão de operação da marca nos hotéis da companhia: decisão central. |
| RD2 | `uniform` | `r_risk` | `risk_compliance` | requisitos de conformidade e auditoria da rede | `central` | `fzor` | `htl_s`, `htl_o` | Conformidade e auditoria nos hotéis da companhia: decisão central. |
| RD3 | `local` | `r_std_f` | `product_process_standards` | adoção do padrão da marca no hotel franqueado | `local` | `htl_f` | `htl_f` | No franqueado, a adoção do padrão é decisão local obrigada por contrato. |
| RD4 | `local` | `r_price_htl_f` | `pricing` | tarifa diária do hotel | `local` | `htl_f` | `htl_f` | Tarifa do franqueado: local, sem política da franqueadora. |
| RD5 | `local` | `r_price_htl_o` | `pricing` | tarifa diária do hotel | `local` | `htl_o` | `htl_o` | Tarifa da filial: local dentro da faixa, sujeita a override. |
| RD6 | `local` | `r_wf_htl_s` | `workforce` | quadro e escala da equipe do hotel | `local` | `htl_s` | `htl_s` | Equipe e escala: recurso local de cada hotel. |

| Regra | Tipo | Alocação | Por | Gatilho |
| --- | --- | --- | --- | --- |
| `r_ovr_price_o` | `override` | `r_price_htl_o` | `fzor` | Tarifa fora da faixa da política de preços da rede. |
| `r_ovr_price_s` | `override` | `r_price_htl_s` | `fzor` | Tarifa fora da faixa da política de preços da rede. |

| Política | Camada | Classe | Owner | Aplica-se a | Enunciado |
| --- | --- | --- | --- | --- | --- |
| `r_pol_std` | `global_policy` | `product_process_standards` | `fzor` | `htl_s`, `htl_o` | Hotéis da companhia seguem o padrão de operação da marca. |
| `r_pol_price` | `global_policy` | `pricing` | `fzor` | `htl_s`, `htl_o` | Tarifas dentro da faixa por categoria da rede. |
| `r_par_s` | `configurable_parameter` | `pricing` | `htl_s` | `htl_s` | O hotel da subsidiária fixa sua faixa sazonal. |

### 6.2 Contratos

| ID | Tema | Partes | Base | Obrigações | Incompatibilidade local |
| --- | --- | --- | --- | --- | --- |
| RK1 | `brand` | `fzor`, `fzee` | `local:relation:k_fr` | Uso da marca e padrão de operação em troca de royalties. | — |
| RK2 | `brand` | `fzor`, `htl_s`, `htl_o` | `local:policy:r_pol_std` | Hotéis da companhia seguem o padrão por política interna. | — |
| RK3 | `training` | `coe_r`, `htl_s`, `htl_o` | `local:provider:r_coe` | Treinamento e certificação de equipe pelo centro de excelência. | — |
| RK4 | `training` | `fzor`, `fzee` | `local:relation:k_fr` | Treinamento inicial e reciclagem obrigatória previstos no contrato. | — |
| RK5 | `compliance` | `fzor`, `htl_s`, `htl_o` | `local:allocation:r_risk` | Requisitos de conformidade e auditoria definidos centralmente. | — |
| RK6 | `compliance` | `fzor`, `fzee` | `local:relation:k_fr` | Direito de auditoria e rescisão por descumprimento do padrão. | — |
| RK7 | `reporting` | `htl_f`, `fzor` | `local:relation:ix_htl_f` | Relatório mensal de ocupação e qualidade; não é dado compartilhado. | — |
| RK8 | `reporting` | `htl_o`, `fzor` | `local:relation:ix_htl_o` | Relatório mensal de ocupação e qualidade. | — |

## 7. Dependências operacionais

Uma dependência diz que o dependente perde um insumo se o provedor falha. O raio de impacto de cada cenário (§8) e o acoplamento entre unidades (`coupling_pole_mismatch`) são derivados delas.

| ID | Dependente | Provedor | Tipo | Base | Dependência |
| --- | --- | --- | --- | --- | --- |
| dr_htl_f_plat | `htl_f` | `plat_r` | `shared_service` | `local:relation:ss_htl_f` | O hotel opera na plataforma comum; seus registros ficam isolados por hotel. |
| dr_htl_s_plat | `htl_s` | `plat_r` | `shared_service` | `local:relation:ss_htl_s` | O hotel opera na plataforma comum; seus registros ficam isolados por hotel. |
| dr_htl_o_plat | `htl_o` | `plat_r` | `shared_service` | `local:relation:ss_htl_o` | O hotel opera na plataforma comum; seus registros ficam isolados por hotel. |

## 8. Cenários de falha

| ID | Tipo | Cenário | Origem | Raio de impacto | Gatilho | Contenção | Resposta | Mecanismos | Status | Escopo | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RS1 | `unit_degradation` | Hotel franqueado degradado | `htl_f` | — | O hotel franqueado perde a equipe de recepção e degrada o serviço. | Nenhum outro hotel depende de registro, fluxo ou decisão do franqueado: a falha não se propaga. | Auditoria e plano de correção pelo contrato de franquia; persistindo, o escopo lê híbrido (RF1) até a correção. | `local:contract:RK6`, `790:falsifier:RF1` | `modeled` | — | — |
| RS2 | `unit_degradation` | Escritor degradado de uma unidade | `htl_s` | — | Uma unidade mantém uma transação longa aberta no armazenamento. | A outra unidade continua comprometendo sem ser cercada nem serializada. | Nenhuma coordenação global; demonstrado entre organizações SOSE com escritores independentes, não entre hotéis #787. | `local:dependency:dr_htl_s_plat` | `demonstrated` | entre organizações SOSE com escritores independentes; não entre hotéis #787 | `tests/e2e/sose/persistence/test_postgres_pc6_federated_recovery.py::test_pg_independent_org_writer_commits_while_another_org_holds_its_lease` |
| RS3 | `common_mode_outage` | Plataforma comum indisponível | `plat_r` | `htl_f`, `htl_s`, `htl_o` | A plataforma de gestão hoteleira cai. | Os três hotéis são afetados por modo comum (mesma tecnologia), não por propagação de um hotel a outro. | Procedimento manual padronizado de contingência em cada hotel; sem registro compartilhado a reconciliar. | `local:provider:r_plat` | `modeled` | — | — |

## 9. Propriedades que distinguem este arquétipo dos vizinhos

| ID | Vizinho | Faceta | Polo aqui | Polo no vizinho | Distinção |
| --- | --- | --- | --- | --- | --- |
| RN1 | `anchor_unification` | `shared_data` | baixo | alto | Cada hotel tem seus registros; reservas centrais com estoque comum de quartos levariam a Unification (RX1). |
| RN2 | `anchor_unification` | `end_to_end_flow` | baixo | alto | A estadia começa e termina no hotel. |
| RN3 | `anchor_diversification` | `process` | alto | baixo | O padrão é observado na execução, não só publicado. |
| RN4 | `anchor_diversification` | `controls` | alto | baixo | Os mesmos controles com teste de operação em todos os hotéis. |

## 10. Critérios de aceitação do #793

- **Estrutura com pelo menos duas unidades replicadas e seus limites:** §2 (três hotéis, fronteiras legais RB1–RB4).
- **Elementos padronizados versus decisões/recursos locais:** §4 (facetas no polo alto), §5 (capacidades) e §6 (RD1–RD2 `uniform`; RD3–RD6 `local`).
- **Contratos mínimos com grupo central (marca, treinamento, compliance, reporting):** §6.2 (RK1–RK8, cada tema para cada estrutura jurídica).
- **Cenário de unidade degradada sem propagar automaticamente falha às demais:** §8 (RS1, RS2 com raio de impacto vazio; RS3 distingue modo comum de propagação).
- **Propriedades que distinguem Replication de Unification e Diversification:** §9 (RN1–RN4).

## Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada, e as referências abaixo são **bibliográficas e não verificadas**.

- **`mit_cisr_operating_models_2005`** (registro #785, via `XA02` do crosswalk #786): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelo nome do quadrante e pelos eixos integração × padronização. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Contexto bibliográfico dos quatro operating models; **não verificada e não registrada no #785** (lacuna AG02 do #790). Nenhum registro, polo, decisão ou cenário deste modelo depende dela.
