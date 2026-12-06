# Grupo federado (Coordination) — modelo de referência (#792)

- **Status:** modelo de referência (reference modeling); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition` e não é admissão.
- **Rastreamento:** #792 → #782 → #779. Depende de #790 ([arquétipos âncora](organization-anchor-archetypes.md)), #787 ([estrutura](organization-structure-model.md)), #788 ([operating model](organization-operating-model.md)), #789 ([direitos de decisão](organization-decision-rights-model.md)) e #786 ([crosswalk](organization-framework-crosswalk.md)).
- **Machine-readable e verificação:** [`organization-archetype-models.v1.json`](organization-archetype-models.v1.json), validado por `tests/unit/sose/examples/test_organization_archetype_models.py`; todas as tabelas e o diagrama abaixo são renderizados da JSON por `test_organization_archetype_models_docs.py`. Contrato comum, status de evidência e invariantes: [organization-archetype-models.md](organization-archetype-models.md).
- **Modelo:** `model_coordination` — Grupo federado (Coordination). Grupo industrial com duas plantas em subsidiárias distintas que dependem de clientes, cadastro, fluxo e planejamento comuns, mas executam processos e sistemas próprios com autoridade local real.
- **Âncora (#790):** `790:anchor:anchor_coordination`; quadrante `788:archetype:coordination`; avaliação principal `c_ref`.
- **Caso candidato:** Grupo industrial ou rede de operações regionais com supply chain integrado e execução local heterogênea (matriz: `matrix:organization:industrial_manufacturer`; status `condicional`). Só se as plantas dependerem de cadastro, planejamento ou fluxo comuns com processos próprios; nenhuma empresa real é tomada como réplica fiel.

## 1. Escopo e limites

Este documento especifica o modelo de referência do quadrante **Coordination** (alta integração, baixa padronização) como um grupo industrial sintético com duas **plantas em subsidiárias distintas** que dependem de clientes, cadastro, fluxo de semiacabado e planejamento comuns, mas executam processos, sistemas e compras próprios.

- **Integração não é DAG de mensagens:** a integração aparece como registro comum, decisão conjunta com escalonamento, veto e dependência causal de fluxo, todos com base registrada (`dependency_basis_mismatch`).
- **Autonomia real:** cada planta tem autonomia `self_directed` em execução, decisão e configuração (#788) e alocações locais sem política-mãe (#789); o invariante `nominal_autonomy` recusa autonomia só paramétrica.
- **Caso candidato:** grupo industrial ou rede regional com supply chain integrado; nenhuma empresa real (por exemplo Toyota Europe) é tratada como réplica fiel.
- **Não é** `OrganizationDefinition`, admissão nem runtime; não edita a matriz nem o #790.

## 2. Diagrama: unidades, relações, owners, decisões e fronteiras

Arestas tracejadas `depende: …` são as ligações causais/informacionais que contam como integração; `informação` (troca entre plantas) não dá alcance nem autoridade (#789). Cada nó mostra os domínios de que é owner e as decisões que titula.

```mermaid
flowchart LR
  subgraph CB1["Subsidiária Norte"]
    sub_cn["Subsidiária Norte<br/>legal_entity<br/>decide: joint pricing"]
    pl_n["Planta Norte<br/>operating_unit<br/>owner: manufacturing, p2p, warehouse_management<br/>decide: joint capacity_allocation, local procurement, local product_process_standards"]
  end
  subgraph CB2["Subsidiária Sul"]
    sub_cs["Subsidiária Sul<br/>legal_entity<br/>decide: joint pricing"]
    pl_s["Planta Sul<br/>operating_unit<br/>owner: manufacturing, p2p, warehouse_management<br/>decide: joint capacity_allocation, local procurement, local product_process_standards"]
  end
  subgraph CB3["Holding e funções de coordenação"]
    hold_c["Holding industrial<br/>legal_entity<br/>decide: central risk_compliance"]
    bu_sc["Planejamento integrado de suprimentos e contas comuns<br/>business_unit<br/>owner: order_to_cash, logistics<br/>decide: central capacity_allocation"]
    mdm_c["Dados mestres do grupo (clientes e itens)<br/>shared_service_unit"]
  end
  subgraph CB4["Partes externas"]
    cus_c["Clientes atendidos pelas duas plantas<br/>external_party"]
  end
  org_c["Perímetro do grupo industrial federado<br/>organization"]
  grp_c["Grupo industrial<br/>organizational_group"]
  grp_c -->|membro legal| org_c
  hold_c -->|membro legal| grp_c
  sub_cn -->|membro legal| grp_c
  sub_cs -->|membro legal| grp_c
  hold_c ==>|controle sole| sub_cn
  hold_c ==>|controle sole| sub_cs
  bu_sc -->|membro legal| hold_c
  mdm_c -->|membro legal| hold_c
  pl_n -->|membro legal| sub_cn
  pl_s -->|membro legal| sub_cs
  bu_sc -->|membro operational| org_c
  mdm_c -->|membro operational| org_c
  pl_n -->|membro operational| bu_sc
  pl_s -->|membro operational| bu_sc
  mdm_c -.->|serviço compartilhado| pl_n
  mdm_c -.->|serviço compartilhado| pl_s
  sub_cn ---|contrato supply| sub_cs
  pl_n -.-|informação| pl_s
  hold_c ---|contrato sale| cus_c
  pl_s -.->|depende: end_to_end_flow| pl_n
  pl_n -.->|depende: joint_decision| pl_s
  pl_n -.->|depende: shared_record| mdm_c
  pl_s -.->|depende: shared_record| mdm_c
```

| ID | Tipo | Fronteira | Nós | Significado |
| --- | --- | --- | --- | --- |
| CB1 | `legal` | Subsidiária Norte | `sub_cn`, `pl_n` | Entidade legal própria; dados compartilhados não transferem ownership. |
| CB2 | `legal` | Subsidiária Sul | `sub_cs`, `pl_s` | Entidade legal própria; dados compartilhados não transferem ownership. |
| CB3 | `legal` | Holding e funções de coordenação | `hold_c`, `bu_sc`, `mdm_c` | Coordenação e dados mestres ficam na holding, sem executar a produção. |
| CB4 | `external` | Partes externas | `cus_c` | Clientes comuns por contrato com o grupo. |

## 3. Perfil mínimo

| ID | Perfil mínimo da issue | Realização no modelo | Referências |
| --- | --- | --- | --- |
| CP1 | Unidades preservam processos, sistemas e políticas operacionais distintos. | Processo e tecnologia no polo baixo; processo e compras decididos localmente. | `local:assessment:c_ref`, `local:allocation:c_std_pl_n`, `788:facet:technology` |
| CP2 | Integração por dados compartilhados, contratos, dependências, coordenação e compromissos interunidades. | Cadastro comum, contrato intercompany, fluxo Norte → Sul e ciclo conjunto. | `local:dependency:dc_s_n`, `local:relation:k_inter`, `local:allocation:c_plan`, `788:facet:decision_coordination` |
| CP3 | Autonomia local é real, não apenas parâmetro de configuração sem autoridade. | Autonomia `self_directed` em execução, decisão e configuração, com alocações locais e nenhum parâmetro configurável. | `local:autonomy:au_pl_n_dec`, `local:autonomy:au_pl_s_cfg`, `789:mode:local`, `788:dimension:autonomy` |
| CP4 | Mecanismos de reconciliação, compatibilidade e resolução de conflitos. | Escalonamentos do ciclo conjunto e do preço de transferência, veto da planta e contratos de interoperabilidade. | `local:rule:c_esc_plan`, `local:rule:c_veto_cap`, `local:contract:CK1`, `789:rule_kind:escalation` |
| CP5 | Compartilhamento de informação não transfere ownership de entidade ou autoridade operacional. | A troca de informação entre plantas não é base de alcance nem de execução (#789); cada planta segue em sua subsidiária. | `local:relation:ix_plan`, `787:relation_type:information_exchange`, `787:relation_type:control` |

## 4. Consistência com a ficha âncora (#790)

O leitor do #788 lê `c_ref` como `coordination`, e as facetas C1–C5 da ficha `anchor_coordination` estão nos polos da ficha.

| Propriedade da ficha | Faceta | Polo da ficha | Nível no modelo | Polo no modelo |
| --- | --- | --- | --- | --- |
| C1 | `shared_data` | alto | `unified` | alto |
| C2 | `decision_coordination` | alto | `dependent` | alto |
| C3 | `end_to_end_flow` | alto | `dependent` | alto |
| C4 | `process` | baixo | `nominal` | baixo |
| C5 | `technology` | baixo | `nominal` | baixo |

## 5. Processos/capacidades × domínios SOSE

Status: `demonstrated` (teste executável citado, válido só no escopo declarado), `modeled` (só neste modelo sintético) e `desired` (sem evidência, com bloqueio).

| ID | Processo/capacidade | Domínio SOSE | Owner | Decisão | Status | Escopo | Leitura | Âncora #790 | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CC1 | Produção com roteiro próprio | `manufacturing` | `pl_n` | `c_std_pl_n` | `modeled` | — | Cada planta define seu processo produtivo (padronização baixa por direito local). | — | — |
| CC2 | Montagem com semiacabado interplantas | `manufacturing` | `pl_s` | `c_plan` | `modeled` | — | Fluxo causal Norte → Sul sob decisão conjunta de volume. | — | — |
| CC3 | Compras locais | `p2p` | `pl_s` | `c_proc_pl_s` | `modeled` | — | Compras decididas pela planta, sem aprovação do planejamento. | — | — |
| CC4 | Estoque de semiacabado por planta | `warehouse_management` | `pl_n` | `c_plan` | `modeled` | — | Cada planta é dona do seu estoque; o cadastro de itens é comum. | — | — |
| CC5 | Pedido de cliente comum | `order_to_cash` | `bu_sc` | `c_cap` | `modeled` | — | Contas comuns alocadas entre plantas centralmente, com veto da planta comprometida. | — | — |
| CC6 | Recurso físico compartilhado entre participantes autônomos | `logistics` | `bu_sc` | `c_cap` | `demonstrated` | entre duas organizações SOSE autônomas que compartilham um recurso físico (Logistics) | A falha de um participante não reverte o checkpoint do outro, que progride no seu próprio relógio; o recurso físico é arbitrado por um ledger autoritativo. | — | `tests/e2e/sose/persistence/test_postgres_pc6_federated_recovery.py::test_pg_real_killed_worker_recovers_two_autonomous_organizations_without_global_lock`<br>`tests/e2e/sose/persistence/test_postgres_pc6_federated_recovery.py::test_pg_independent_org_writer_commits_while_another_org_holds_its_lease` |
| CC7 | Plantas #787 com componentes vinculados | `manufacturing` | `pl_n` | — | `desired` | — | Componentes de domínio vinculados a unidades #787 distintas; hoje são `unbound_template`. | — | bloqueio: [organization-assets-baseline-audit.md](organization-assets-baseline-audit.md) |

## 6. Decisões

**Decisões que permanecem locais** (`local`): processo produtivo e compras de cada planta, por direito original. **Decisões que exigem coordenação** (`coordinated`): volume interplantas (conjunta, com escalonamento), capacidade para clientes comuns (central, com veto da planta afetada) e preço de transferência entre subsidiárias (conjunta entre entidades legais).

| ID | Categoria | Alocação | Classe | Escopo | Modo | Titulares | Afetados | Por quê |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CD1 | `local` | `c_std_pl_n` | `product_process_standards` | processo produtivo e roteiros da planta | `local` | `pl_n` | `pl_n` | Processo produtivo da Planta Norte: autoridade local original, não parâmetro. |
| CD2 | `local` | `c_proc_pl_s` | `procurement` | compras locais de insumos da planta | `local` | `pl_s` | `pl_s` | Compras locais da Planta Sul: a planta escolhe fornecedores e sistemas próprios. |
| CD3 | `coordinated` | `c_plan` | `capacity_allocation` | volume semanal de semiacabado transferido entre plantas | `joint` | `pl_n`, `pl_s` | `pl_n`, `pl_s` | Volume interplantas: decisão conjunta com escalonamento ao planejamento. |
| CD4 | `coordinated` | `c_cap` | `capacity_allocation` | alocação de capacidade entre plantas para pedidos de clientes comuns | `central` | `bu_sc` | `pl_n`, `pl_s` | Capacidade para clientes comuns: central, com veto da planta afetada. |
| CD5 | `coordinated` | `c_terms` | `pricing` | preço de transferência do semiacabado entre subsidiárias | `joint` | `sub_cn`, `sub_cs` | `sub_cn`, `sub_cs` | Preço de transferência entre subsidiárias: conjunta entre entidades legais, com escalonamento à holding. |

| Regra | Tipo | Alocação | Por | Gatilho |
| --- | --- | --- | --- | --- |
| `c_esc_plan` | `escalation` | `c_plan` | `bu_sc` | As plantas não fecham o volume semanal até o corte do ciclo. |
| `c_esc_terms` | `escalation` | `c_terms` | `hold_c` | As subsidiárias não acordam o preço de transferência no trimestre. |
| `c_veto_cap` | `veto` | `c_cap` | `pl_s` | Realocação retira capacidade já comprometida com pedidos da Planta Sul. |

### 6.1 Autonomia local (#788)

| ID | Unidade | Relativa a | Faceta | Nível | Observável | Nota |
| --- | --- | --- | --- | --- | --- | --- |
| `au_pl_n_exec` | `pl_n` | `bu_sc` | `execution` | `self_directed` | `local_execution_choice` | A planta define sequência, turnos e roteiro de produção. |
| `au_pl_n_dec` | `pl_n` | `bu_sc` | `decision` | `self_directed` | `local_decision_record` | A planta registra suas decisões de compras locais e de processo sem aprovação do planejamento. |
| `au_pl_n_cfg` | `pl_n` | `bu_sc` | `configuration` | `self_directed` | `local_definition_change` | A planta muda a definição do seu processo produtivo, não só parâmetros. |
| `au_pl_s_exec` | `pl_s` | `bu_sc` | `execution` | `self_directed` | `local_execution_choice` | A planta define sequência, turnos e roteiro de produção. |
| `au_pl_s_dec` | `pl_s` | `bu_sc` | `decision` | `self_directed` | `local_decision_record` | A planta registra suas decisões de compras locais e de processo sem aprovação do planejamento. |
| `au_pl_s_cfg` | `pl_s` | `bu_sc` | `configuration` | `self_directed` | `local_definition_change` | A planta muda a definição do seu processo produtivo, não só parâmetros. |

### 6.2 Contratos

| ID | Tema | Partes | Base | Obrigações | Incompatibilidade local |
| --- | --- | --- | --- | --- | --- |
| CK1 | `interoperability` | `sub_cn`, `sub_cs` | `local:relation:k_inter` | Especificação do semiacabado, janela de entrega e aviso de expedição no formato do grupo. | A Planta Norte mede lotes em unidades e a Sul em kg: a conversão fica no contrato, não no processo. |
| CK2 | `interoperability` | `pl_n`, `pl_s` | `local:relation:ix_plan` | Troca semanal de estoque e capacidade para o ciclo conjunto. | A Planta Norte publica estoque diário e a Sul em tempo real: o ciclo usa o corte diário. |
| CK3 | `interoperability` | `mdm_c`, `pl_n`, `pl_s` | `local:provider:c_mdm` | Chaves comuns de cliente e item; cada planta mantém atributos locais fora do cadastro. | A Planta Sul usa códigos internos de item: mapeamento obrigatório para a chave do grupo. |

## 7. Dependências operacionais

Uma dependência diz que o dependente perde um insumo se o provedor falha. O raio de impacto de cada cenário (§8) e o acoplamento entre unidades (`coupling_pole_mismatch`) são derivados delas.

| ID | Dependente | Provedor | Tipo | Base | Dependência |
| --- | --- | --- | --- | --- | --- |
| dc_s_n | `pl_s` | `pl_n` | `end_to_end_flow` | `local:assessment:c_ref` | A montagem da Planta Sul consome o semiacabado da Planta Norte. |
| dc_n_plan | `pl_n` | `pl_s` | `joint_decision` | `local:allocation:c_plan` | O volume que a Planta Norte produz depende da decisão conjunta com a Planta Sul. |
| dc_n_md | `pl_n` | `mdm_c` | `shared_record` | `local:assessment:c_ref` | A planta lê o cadastro comum de clientes e itens. |
| dc_s_md | `pl_s` | `mdm_c` | `shared_record` | `local:assessment:c_ref` | A planta lê o cadastro comum de clientes e itens. |

## 8. Cenários de falha

| ID | Tipo | Cenário | Origem | Raio de impacto | Gatilho | Contenção | Resposta | Mecanismos | Status | Escopo | Evidência |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CS1 | `integration_break` | Parada da Planta Norte | `pl_n` | `pl_s` | A Planta Norte para e não entrega semiacabado. | A Planta Sul perde o insumo (integração alta), mas mantém processo, compras e decisões locais. | A Planta Sul replaneja localmente; o planejamento realoca contas comuns; nenhum direito local é suspenso. | `local:dependency:dc_s_n`, `local:allocation:c_cap`, `local:rule:c_veto_cap` | `modeled` | — | — |
| CS2 | `integration_break` | Cadastro comum indisponível | `mdm_c` | `pl_n`, `pl_s` | O serviço de dados mestres fica indisponível. | As plantas não criam novos clientes ou itens comuns, mas continuam executando com seus processos próprios. | Fila de cadastros pendentes; nenhuma planta cria chave comum paralela. | `local:provider:c_mdm`, `local:contract:CK3` | `modeled` | — | — |
| CS3 | `integration_break` | Impasse no ciclo conjunto | `pl_s` | `pl_n` | As plantas não fecham o volume semanal. | A Planta Norte depende da decisão conjunta; nenhuma planta impõe sua decisão à outra. | Escalonamento ao planejamento, que decide só o volume, não o processo das plantas. | `local:rule:c_esc_plan`, `local:allocation:c_plan` | `modeled` | — | — |
| CS4 | `integration_break` | Falha de participante com recurso compartilhado | `pl_n` | `pl_s` | Um participante morre depois de usar um recurso físico comum. | O outro participante não tem seu estado revertido nem serializado pela falha. | Recuperação do participante falho a partir do seu próprio armazenamento; demonstrado entre organizações SOSE, não entre plantas #787. | `local:capability:CC6` | `demonstrated` | entre duas organizações SOSE autônomas que compartilham um recurso físico (Logistics) | `tests/e2e/sose/persistence/test_postgres_pc6_federated_recovery.py::test_pg_real_killed_worker_recovers_two_autonomous_organizations_without_global_lock`<br>`tests/e2e/sose/persistence/test_postgres_pc6_federated_recovery.py::test_pg_os_kill_at_multiple_federated_causal_commit_windows_is_equivalent` |

## 9. Propriedades que distinguem este arquétipo dos vizinhos

| ID | Vizinho | Faceta | Polo aqui | Polo no vizinho | Distinção |
| --- | --- | --- | --- | --- | --- |
| CN1 | `anchor_unification` | `process` | baixo | alto | Coordination mantém processos próprios; Unification exige a mesma definição verificada. |
| CN2 | `anchor_unification` | `technology` | baixo | alto | Mesmo ERP com configurações divergentes não é padronização. |
| CN3 | `anchor_diversification` | `shared_data` | alto | baixo | As plantas operam sobre o cadastro comum; em Diversification só há relatório ao grupo. |
| CN4 | `anchor_diversification` | `decision_coordination` | alto | baixo | Uma regra faz a decisão de uma planta condicionar a da outra; em Diversification reuniões não condicionam decisões. |

## 10. Critérios de aceitação do #792

- **Diagrama de unidades autônomas e ligações informacionais/causais:** §2 (Mermaid com dependências `depende: …` e troca de informação) e §7 (dependências com base).
- **Decisões que permanecem locais versus decisões que exigem coordenação:** §6 (CD1–CD2 `local`; CD3–CD5 `coordinated`) e a autonomia da §6.1.
- **Contratos de interoperabilidade e exemplos de incompatibilidade local:** §6.2 (CK1–CK3, cada um com incompatibilidade).
- **Cenários de quebra de integração sem perda de autonomia:** §8 (CS1–CS4; CS4 demonstrado entre organizações SOSE autônomas).
- **Propriedades que distinguem Coordination de Unification e Diversification:** §9 (CN1–CN4).

## Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada, e as referências abaixo são **bibliográficas e não verificadas**.

- **`mit_cisr_operating_models_2005`** (registro #785, via `XA02` do crosswalk #786): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelo nome do quadrante e pelos eixos integração × padronização. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Contexto bibliográfico dos quatro operating models; **não verificada e não registrada no #785** (lacuna AG02 do #790). Nenhum registro, polo, decisão ou cenário deste modelo depende dela.
