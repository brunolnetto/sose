# Holding diversificada (Diversification) — modelo de referência (#794)

- **Status:** modelo de referência (reference modeling); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition` e não é admissão.
- **Rastreamento:** #794 → #782 → #779. Depende de #790 ([arquétipos âncora](organization-anchor-archetypes.md)), #787 ([estrutura](organization-structure-model.md)), #788 ([operating model](organization-operating-model.md)), #789 ([direitos de decisão](organization-decision-rights-model.md)) e #786 ([crosswalk](organization-framework-crosswalk.md)).
- **Machine-readable e verificação:** [`organization-archetype-models.v1.json`](organization-archetype-models.v1.json), validado por `tests/unit/sose/examples/test_organization_archetype_models.py`; todas as tabelas e o diagrama abaixo são renderizados da JSON por `test_organization_archetype_models_docs.py`. Contrato comum, status de evidência e invariantes: [organization-archetype-models.md](organization-archetype-models.md).
- **Modelo:** `model_diversification` — Holding diversificada (Diversification). Grupo com seguradora, indústria e varejo controlados por uma holding que decide capital, portfólio e risco; cada subsidiária define seus processos, sistemas e controles, e compartilhamentos são seletivos e contratados.
- **Âncora (#790):** `790:anchor:anchor_diversification`; quadrante `788:archetype:diversification`; avaliação principal `d_ref`.
- **Caso candidato:** Grupo empresarial com negócios de setores diferentes e autonomia local (matriz: —; status `condicional`). Só se as subsidiárias não compartilharem clientes, registros nem fluxos e o vínculo for de controle societário registrado; uma lista de domínios sem relações de controle não é holding.

## 1. Escopo e limites

Este documento especifica o modelo de referência do quadrante **Diversification** (baixa integração, baixa padronização) como um grupo sintético com **seguradora, indústria e varejo** controlados por uma holding que exerce direitos societários e decide capital, portfólio e risco, sem executar as operações.

- **Controle não é coordenação operacional:** o vínculo é `legal_ownership` + `control` (#787); compartilhamentos (tesouraria para duas subsidiárias, fornecimento intragrupo de mercado) são seletivos e contratados.
- **Ownership ≠ controle ≠ contrato:** a coligada tem propriedade minoritária sem controle; o fornecedor externo só contrato. Nenhum dos dois recebe decisão do grupo.
- **Consolidação ≠ estado operacional agregado** (§5, DC4).
- **Não é** `OrganizationDefinition`, admissão nem runtime; não edita a matriz nem o #790.

## 2. Diagrama: unidades, relações, owners, decisões e fronteiras

Não há dependência entre negócios: as únicas arestas `depende: …` ligam duas subsidiárias à tesouraria contratada. Controle e propriedade (arestas duplas) não são dependência operacional.

```mermaid
flowchart LR
  subgraph DB1["Holding e funções corporativas"]
    hold_d["Holding<br/>legal_entity<br/>decide: central capital_investment, central risk_compliance"]
    fin_d["Controladoria e consolidação do grupo<br/>department<br/>owner: record_to_report"]
    tsy_d["Tesouraria do grupo<br/>shared_service_unit"]
  end
  subgraph DB2["Seguradora"]
    sub_ins["Seguradora<br/>legal_entity"]
    ou_ins["Operação de seguros<br/>operating_unit<br/>owner: insurance, record_to_report<br/>decide: local pricing, local product_process_standards, local procurement"]
  end
  subgraph DB3["Indústria"]
    sub_mfg["Indústria de alimentos<br/>legal_entity"]
    ou_mfg["Operação industrial<br/>operating_unit<br/>owner: manufacturing, p2p, warehouse_management<br/>decide: local pricing, local product_process_standards, local procurement"]
  end
  subgraph DB4["Varejo"]
    sub_ret["Rede varejista<br/>legal_entity"]
    ou_ret["Operação de varejo<br/>operating_unit<br/>owner: order_to_cash, warehouse_fulfillment<br/>decide: local pricing, local product_process_standards, local procurement"]
  end
  subgraph DB5["Fora do perímetro de controle"]
    assoc_d["Coligada com participação minoritária<br/>legal_entity"]
    sup_d["Fornecedor não controlado<br/>external_party"]
  end
  org_d["Perímetro do grupo diversificado<br/>organization"]
  grp_d["Grupo empresarial<br/>organizational_group"]
  grp_d -->|membro legal| org_d
  hold_d -->|membro legal| grp_d
  sub_ins -->|membro legal| grp_d
  hold_d ==>|propriedade| sub_ins
  hold_d ==>|controle sole| sub_ins
  ou_ins -->|membro legal| sub_ins
  ou_ins -->|membro operational| org_d
  ou_ins -.-|informação| hold_d
  sub_mfg -->|membro legal| grp_d
  hold_d ==>|propriedade| sub_mfg
  hold_d ==>|controle sole| sub_mfg
  ou_mfg -->|membro legal| sub_mfg
  ou_mfg -->|membro operational| org_d
  ou_mfg -.-|informação| hold_d
  sub_ret -->|membro legal| grp_d
  hold_d ==>|propriedade| sub_ret
  hold_d ==>|controle sole| sub_ret
  ou_ret -->|membro legal| sub_ret
  ou_ret -->|membro operational| org_d
  ou_ret -.-|informação| hold_d
  hold_d ==>|propriedade| assoc_d
  fin_d -->|membro legal| hold_d
  tsy_d -->|membro legal| hold_d
  tsy_d -.->|serviço compartilhado| sub_ins
  tsy_d -.->|serviço compartilhado| sub_mfg
  sub_mfg ---|contrato supply| sub_ret
  sub_mfg ---|contrato supply| sup_d
  sub_ins -.->|depende: shared_service| tsy_d
  sub_mfg -.->|depende: shared_service| tsy_d
```

| ID | Tipo | Fronteira | Nós | Significado |
| --- | --- | --- | --- | --- |
| DB1 | `legal` | Holding e funções corporativas | `hold_d`, `fin_d`, `tsy_d` | Exerce direitos societários; não executa as operações. |
| DB2 | `legal` | Seguradora | `sub_ins`, `ou_ins` | Subsidiária controlada com operação própria. |
| DB3 | `legal` | Indústria | `sub_mfg`, `ou_mfg` | Subsidiária controlada com operação própria. |
| DB4 | `legal` | Varejo | `sub_ret`, `ou_ret` | Subsidiária controlada com operação própria. |
| DB5 | `external` | Fora do perímetro de controle | `assoc_d`, `sup_d` | Coligada sem controle e fornecedor não controlado: propriedade ou contrato sem direito de decisão. |

## 3. Perfil mínimo

| ID | Perfil mínimo da issue | Realização no modelo | Referências |
| --- | --- | --- | --- |
| DP1 | Subsidiárias com mercados, produtos, processos e capacidades distintos. | Seguros, indústria e varejo com domínios, processos e sistemas próprios. | `local:assessment:d_ref`, `local:allocation:d_std_ou_ins` |
| DP2 | Holding exerce direitos societários e decisões de portfólio/capital, sem executar operações. | Capital, portfólio e risco decididos pela holding e executados pelas subsidiárias. | `local:allocation:d_capex`, `local:allocation:d_portfolio`, `787:relation_type:control`, `789:decision_class:capital_investment` |
| DP3 | Compartilhamentos seletivos e explicitamente contratados; sem ERP, dados mestres ou processos unificados. | Tesouraria só para duas subsidiárias; fornecimento intragrupo de mercado. | `local:contract:DK1`, `local:contract:DK2`, `local:provider:d_tsy` |
| DP4 | Consolidação/visão de grupo não significa estado operacional agregado. | Consolidação somente-leitura sobre lançamentos (demonstrada entre componentes de um owner). | `local:capability:DC4` |
| DP5 | Relações jurídicas e direitos de controle distintos de contratos entre empresas não controladas. | Controle sobre subsidiárias, propriedade minoritária sem controle e contrato com fornecedor não controlado. | `local:relation:c_sub_ret`, `local:relation:own_assoc`, `local:relation:k_mfg_sup`, `787:relation_type:legal_ownership` |

## 4. Consistência com a ficha âncora (#790)

O leitor do #788 lê `d_ref` como `diversification`, e as facetas D1–D4 da ficha `anchor_diversification` estão nos polos da ficha.

| Propriedade da ficha | Faceta | Polo da ficha | Nível no modelo | Polo no modelo |
| --- | --- | --- | --- | --- |
| D1 | `shared_data` | baixo | `informational` | baixo |
| D2 | `decision_coordination` | baixo | `informational` | baixo |
| D3 | `process` | baixo | `none` | baixo |
| D4 | `controls` | baixo | `nominal` | baixo |

## 5. Processos/capacidades × domínios SOSE

Status: `demonstrated` (teste executável citado, válido só no escopo declarado), `modeled` (só neste modelo sintético) e `desired` (sem evidência, com bloqueio).

| ID | Processo/capacidade | Domínio SOSE | Owner | Decisão | Status | Escopo | Leitura | Âncora #790 | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DC1 | Subscrição e sinistros | `insurance` | `ou_ins` | `d_std_ou_ins` | `modeled` | — | Processo e sistemas próprios da seguradora. | — | — |
| DC2 | Produção de alimentos | `manufacturing` | `ou_mfg` | `d_std_ou_mfg` | `modeled` | — | Processo e sistemas próprios da indústria. | — | — |
| DC3 | Venda e entrega no varejo | `order_to_cash` | `ou_ret` | `d_price_ou_ret` | `modeled` | — | Preço, sortimento e processo próprios do varejo. | — | — |
| DC4 | Consolidação financeira do grupo | `record_to_report` | `fin_d` | `d_risk` | `demonstrated` | entre componentes de um owner SOSE; não entre subsidiárias #787 | A consolidação é projeção somente-leitura sobre lançamentos e soma cada componente uma vez, com proveniência; não cria estado operacional agregado. | — | `tests/unit/sose/accounting/test_accounting_financial_report.py::test_consolidation_is_read_only_and_deterministic`<br>`tests/unit/sose/accounting/test_accounting_financial_report.py::test_owner_adds_each_component_once_and_keeps_provenance`<br>`src/sose/accounting/consolidate.py::consolidate` |
| DC5 | Consolidação por entidade legal controlada | `record_to_report` | `fin_d` | `d_risk` | `desired` | — | Consolidação por entidade legal com direitos de controle do #787; o owner SOSE não é entidade legal. | — | bloqueio: [organization-structure-model.md](organization-structure-model.md) |

## 6. Decisões

**Decisões do grupo** (`group`): capital acima do limite, portfólio e risco. **Decisões das subsidiárias** (`subsidiary`): preço, processos, sistemas, controles e fornecedores de cada negócio.

| ID | Categoria | Alocação | Classe | Escopo | Modo | Titulares | Afetados | Por quê |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DD1 | `group` | `d_capex` | `capital_investment` | investimentos acima do limite do grupo | `central` | `hold_d` | `sub_ins`, `sub_mfg`, `sub_ret` | Investimento acima do limite: decisão do conselho da holding. |
| DD2 | `group` | `d_portfolio` | `capital_investment` | aquisição e alienação de participações | `central` | `hold_d` | `sub_ins`, `sub_mfg`, `sub_ret` | Compra e venda de participações: direito societário da holding. |
| DD3 | `group` | `d_risk` | `risk_compliance` | apetite de risco e reporte ao grupo | `central` | `hold_d` | `sub_ins`, `sub_mfg`, `sub_ret` | Apetite de risco e reporte: decisão do grupo, executada por cada subsidiária. |
| DD4 | `subsidiary` | `d_price_ou_ret` | `pricing` | preços e descontos do negócio | `local` | `ou_ret` | `ou_ret` | Preço do varejo: decisão da subsidiária. |
| DD5 | `subsidiary` | `d_std_ou_ins` | `product_process_standards` | processos, sistemas e controles do negócio | `local` | `ou_ins` | `ou_ins` | Processo, sistemas e controles da seguradora: decisão da subsidiária. |
| DD6 | `subsidiary` | `d_proc_ou_mfg` | `procurement` | fornecedores e compras do negócio | `local` | `ou_mfg` | `ou_mfg` | Fornecedores da indústria: decisão da subsidiária. |

| Regra | Tipo | Alocação | Por | Gatilho |
| --- | --- | --- | --- | --- |
| `d_veto_capex` | `veto` | `d_capex` | `sub_mfg` | Investimento imposto exige capital acima do covenant da Indústria. |

| Política | Camada | Classe | Owner | Aplica-se a | Enunciado |
| --- | --- | --- | --- | --- | --- |
| `d_pol_capex` | `global_policy` | `capital_investment` | `hold_d` | `sub_ins`, `sub_mfg`, `sub_ret` | Investimento acima do limite do grupo exige aprovação do conselho da holding. |

### 6.2 Contratos

| ID | Tema | Partes | Base | Obrigações | Incompatibilidade local |
| --- | --- | --- | --- | --- | --- |
| DK1 | `selective_sharing` | `tsy_d`, `sub_ins`, `sub_mfg` | `local:provider:d_tsy` | Tesouraria contratada pela seguradora e pela indústria; o varejo não a usa. | — |
| DK2 | `selective_sharing` | `sub_mfg`, `sub_ret` | `local:relation:k_mfg_ret` | Fornecimento intragrupo em condições de mercado, sem exclusividade nem dependência de execução. | — |
| DK3 | `market_contract` | `sub_mfg`, `sup_d` | `local:relation:k_mfg_sup` | Contrato com empresa não controlada: nenhum direito de controle ou de decisão do grupo. | — |

### 6.3 Ausência de integração

| ID | Assunto | Unidades | Ausência de integração |
| --- | --- | --- | --- |
| DN1 | Cadastro de clientes | `ou_ins`, `ou_mfg`, `ou_ret` | Cada negócio tem seus clientes e registros; não há cadastro, ERP ou dados mestres comuns. |
| DN2 | Fornecimento intragrupo | `ou_mfg`, `ou_ret` | O varejo compra da indústria como de qualquer fornecedor e tem alternativas: contrato não é dependência de execução. |
| DN3 | Consolidação | `ou_ins`, `ou_mfg`, `ou_ret` | A visão de grupo é consolidação financeira depois da execução, não estado operacional agregado. |

## 7. Dependências operacionais

Uma dependência diz que o dependente perde um insumo se o provedor falha. O raio de impacto de cada cenário (§8) e o acoplamento entre unidades (`coupling_pole_mismatch`) são derivados delas.

| ID | Dependente | Provedor | Tipo | Base | Dependência |
| --- | --- | --- | --- | --- | --- |
| dd_sub_ins_tsy | `sub_ins` | `tsy_d` | `shared_service` | `local:relation:ss_ins` | A subsidiária usa a tesouraria do grupo por contratação explícita; não há dependência operacional entre negócios. |
| dd_sub_mfg_tsy | `sub_mfg` | `tsy_d` | `shared_service` | `local:relation:ss_mfg` | A subsidiária usa a tesouraria do grupo por contratação explícita; não há dependência operacional entre negócios. |

## 8. Cenários de falha

| ID | Tipo | Cenário | Origem | Raio de impacto | Gatilho | Contenção | Resposta | Mecanismos | Status | Escopo | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DS1 | `subsidiary_restructuring` | Venda da rede varejista | `sub_ret` | — | A holding aliena a rede varejista. | Só registros do grupo que citam o varejo mudam; as decisões, políticas e serviços das demais subsidiárias ficam intactos. | Retirar o varejo das decisões do grupo; encerrar o contrato intragrupo; a indústria segue com outros clientes. | `local:allocation:d_portfolio`, `local:contract:DK2` | `modeled` | — | — |
| DS2 | `subsidiary_failure` | Parada da operação industrial | `ou_mfg` | — | A indústria para por recall. | Nenhum outro negócio depende de execução da indústria. | O varejo compra de fornecedores alternativos; a holding decide só sobre capital e risco. | `local:contract:DK2`, `local:allocation:d_risk` | `modeled` | — | — |

| Cenário | Removidos | Não afetados | Registros alterados |
| --- | --- | --- | --- |
| DS1 | `sub_ret`, `ou_ret` | `sub_ins`, `sub_mfg`, `ou_ins`, `ou_mfg` | `local:allocation:d_capex`, `local:allocation:d_portfolio`, `local:allocation:d_risk`, `local:policy:d_pol_capex`, `local:contract:DK2` |

## 9. Propriedades que distinguem este arquétipo dos vizinhos

| ID | Vizinho | Faceta | Polo aqui | Polo no vizinho | Distinção |
| --- | --- | --- | --- | --- | --- |
| DX1 | `anchor_coordination` | `shared_data` | baixo | alto | Relatório e consolidação ao grupo não são dados compartilhados; Coordination opera sobre o mesmo cadastro. |
| DX2 | `anchor_coordination` | `decision_coordination` | baixo | alto | O comitê do grupo não condiciona por regra as decisões das subsidiárias; Coordination tem regra de planejamento conjunto. |

## 10. Critérios de aceitação do #794

- **Estrutura de controle/participação e unidades independentes:** §2 (controle e propriedade, coligada sem controle, fornecedor não controlado).
- **Decisões do grupo versus decisões das subsidiárias:** §6 (DD1–DD3 `group`; DD4–DD6 `subsidiary`).
- **Exemplos de ausência de integração e de compartilhamento seletivo:** §6.2 (DK1–DK3) e §6.3 (DN1–DN3, checados contra o raio de impacto).
- **Cenário de falha/reestruturação em uma subsidiária sem alterar indevidamente as demais:** §8 (DS1 com registros alterados derivados; DS2).
- **Propriedades que distinguem Diversification de Coordination:** §9 (DX1–DX2).

## Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada, e as referências abaixo são **bibliográficas e não verificadas**.

- **`mit_cisr_operating_models_2005`** (registro #785, via `XA02` do crosswalk #786): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelo nome do quadrante e pelos eixos integração × padronização. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Contexto bibliográfico dos quatro operating models; **não verificada e não registrada no #785** (lacuna AG02 do #790). Nenhum registro, polo, decisão ou cenário deste modelo depende dela.
