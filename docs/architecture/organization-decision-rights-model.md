# Direitos de decisão, delegação, políticas e serviços compartilhados (#789)

- **Status:** modelo de referência e vocabulário (research / governance modeling); **não** é PRD, TRD nem ADR, não é API de runtime, não amplia `OrganizationDefinition` e não cria StateChart de governança.
- **Versão do modelo:** `1.0.0` (machine-readable: [`organization-decision-rights-model.v1.json`](organization-decision-rights-model.v1.json)).
- **Modelos fixados:** [`organization-structure-model.v1.json`](organization-structure-model.v1.json) `1.0.0` (#787) e [`organization-operating-model.v1.json`](organization-operating-model.v1.json) `1.0.0` (#788).
- **Rastreamento:** #789 → #781 → #779. Depende de #787 ([modelo estrutural](organization-structure-model.md)) e #788 ([operating model](organization-operating-model.md)). Usa o [registro de frameworks](organization-reference-frameworks.md) (#785). Relacionadas: #786 (crosswalk, aberto), #783 (catálogo e reconciliação), #782 (arquétipos).
- **Verificação:** `tests/unit/sose/examples/test_organization_decision_rights_model.py` contém o validador: a estrutura de cada exemplo é validada pelo validador do #787, suas avaliações de operating model pelo validador do #788 (que também deriva a leitura de arquétipo), todo exemplo valida sem violação e todo contraexemplo produz exatamente a violação que declara. `tests/unit/sose/examples/test_organization_decision_rights_model_docs.py` confere os pinos do #787 e do #788, a ausência de colisão de ids, a citação do registro #785, resolve cada contrato SOSE citado contra o código e compara as tabelas deste documento com a JSON.
- **Impacto documental:** nenhum contrato, ADR ou runtime muda; os modelos #787 e #788 não são editados.

## 1. Escopo, proveniência e limites

O modelo registra **quem decide, quem responde, quem executa, quem é consultado e quem é informado** sobre uma classe de decisão, para um escopo, um conjunto de unidades afetadas e um intervalo de tempo. A unidade de registro é a **alocação** (linha da matriz da §11); regras de override, veto e escalonamento, políticas e provedores são registros próprios ligados a ela.

- **Fonte externa.** A única fonte citada é `iso_37000_2021` do registro #785 (versão `1.1.0`), com `claim_gate` `citavel_com_ressalva` e edição, data e URL em estado `declarado_na_issue`: **metadados não verificados na fonte primária**. Dela se usam só nomes dos conceitos de topo autoridade (direito de decisão) e accountability. Não se usa para: definições dos papéis, modos, classes de decisão, regras ou camadas de política; estrutura de grupo ou controle societário; qualquer requisito normativo.
- **Definições autorais.** Papéis, modos, classes, regras, camadas de política, alcance e provedores têm `provenance: sose_hipotese` (§9.1): são hipóteses de modelagem SOSE, não citações.
- **Sem autoridade implícita.** Nenhum direito é derivado de controle, ownership, pertencimento, provisão de serviço, troca de informação, arquétipo ou autonomia observada: todo direito é um registro com fonte de autoridade (`authority_source`, com os kinds do #787). Alcance é condição necessária, nunca suficiente (DRH02).
- **Fora de escopo:** indivíduos, cargos e comitês (DRG06); partes externas como titulares (DRG03); limites quantitativos calculáveis (DRG04); qualquer imposição em runtime (§13).

## 2. Vínculo com os modelos #787 e #788

Titulares, afetadas, executoras, owners e provedores são nós do #787; delegação e provisão de serviço são relações do #787; cada exemplo embute uma estrutura válida pelo validador do #787. Este modelo não define kind, relação nem visão.

Cada exemplo embute avaliações de operating model válidas pelo validador do #788, cuja leitura de arquétipo é derivada por ele; este modelo recebe os campos que o #788 recusa como `decision_right_out_of_scope` (`handoff_from_788`).

- **Titulares** (`holder_kinds`): `organization`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` — os kinds que o #787 admite como origem ou destino de `delegation`.
- **Unidades afetadas e executoras** (`affected_kinds`): `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation` — as mesmas unidades avaliáveis do #788.
- **Consultadas e informadas** (`participant_kinds`): `organization`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation`.
- **Alcance:** Um nó alcança uma unidade num instante se há caminho da unidade até ele subindo por `organizational_membership` vigente (origem → destino, em qualquer visão) e por `control` vigente (controlada → controladora). `shared_service_provision`, `information_exchange`, `contract`, `affiliation`, `legal_ownership`, `operational_responsibility` e `delegation` não dão alcance.
- **Por que arquivo próprio.** Direitos de decisão são registros sobre uma estrutura (#787) e convivem com leituras de operating model (#788), com ciclo de versão próprio; um arquivo próprio mantém os dois modelos e seus testes intactos, e os pinos tornam explícitas as versões usadas (política na §15).

Campos que o #788 recusa com `decision_right_out_of_scope` e onde ficam aqui:

| Campo recusado no #788 | Registro e campo aqui |
| --- | --- |
| `decision_right` | `allocation.holders` |
| `accountability` | `allocation.accountable` |
| `policy_authority` | `policy.owner` |
| `authority_source` | `allocation.authority_source` |

## 3. Papéis de autoridade

| Papel | Rótulo | Campo da alocação | Definição | Não confundir com | Âncora externa |
| --- | --- | --- | --- | --- | --- |
| `decision_right` | Direito de decisão | `holders` | Poder registrado de escolher a alternativa no escopo da alocação; a decisão tomada pelos titulares vale para as unidades afetadas. | Autonomia observada (#788), controle societário, ownership ou pertencimento (#787); executar o processo. | `iso_37000_2021` |
| `accountability` | Accountability | `accountable` | Unidade que responde pelo resultado da decisão perante quem a alcança; exatamente uma por alocação. | Executar o processo ou ser informado do resultado. | `iso_37000_2021` |
| `execution_responsibility` | Responsabilidade de execução | `executes` | Unidades que executam o processo que aplica a decisão; cada uma é afetada ou tem relação `operational_responsibility` ou `shared_service_provision` (#787) com uma unidade afetada. | Direito de decisão: executar não dá direito de decidir, e decidir não implica executar. | — |
| `consultation_right` | Direito de consulta | `consulted` | Unidades ouvidas antes da decisão; sua opinião não vincula os titulares. | Veto (regra `veto`) ou decisão conjunta (modo `joint`). | — |
| `information_right` | Direito de informação | `informed` | Unidades informadas da decisão depois de tomada. | Relação `information_exchange` do #787 ou `BoundaryBinding`: fluxo de informação não cria direito. | — |

Override, veto e escalonamento não são papéis da alocação: são regras próprias (§6).

## 4. Modos de autoridade

Todo modo tem escopo (`decision_scope`, unidades afetadas) e vigência (`valid_from`, `valid_to`).

| Modo | Rótulo | Definição | Titulares | Alcance exigido |
| --- | --- | --- | --- | --- |
| `central` | Autoridade central | Um titular acima das unidades afetadas decide por elas. | exatamente 1 | O titular não é unidade afetada e alcança todas as afetadas em todo o intervalo. |
| `delegated` | Autoridade delegada | Um titular decide por delegação explícita de quem tem o direito. | exatamente 1 | Cita uma relação `delegation` do #787 vigente em todo o intervalo, cujo destino é o titular; o delegante (origem) tem alocação da mesma classe que cobre as unidades afetadas e o intervalo. |
| `local` | Autonomia local (autoridade local) | A própria unidade afetada decide por si, por direito original, não delegado. | exatamente 1 | O titular é unidade afetada e alcança as demais afetadas. |
| `joint` | Autoridade conjunta | Dois ou mais titulares precisam concordar para a decisão valer. | 2 ou mais | Cada titular é unidade afetada ou alcança todas as afetadas; exige regra de escalonamento. |

## 5. Classes de decisão

| Classe | Rótulo | Exemplos de escopo |
| --- | --- | --- |
| `procurement` | Compras | Seleção de fornecedores, aprovação de pedidos, contratos de suprimento. |
| `pricing` | Preços | Listas de preço, descontos, preço de contratos. |
| `capacity_allocation` | Alocação de capacidade | Distribuição de frota, linhas, estoque ou horas entre unidades. |
| `workforce` | Pessoal | Quadro, escalas, jornada, contratação. |
| `product_process_standards` | Padrões de produto e processo | Especificação de produto, procedimento operacional, padrão de loja. |
| `risk_compliance` | Risco e conformidade | Apetite de risco, controles internos, conformidade regulatória. |
| `capital_investment` | Investimento de capital | Aprovação de investimentos, aquisições, desinvestimentos. |

## 6. Delegação, override, veto e escalonamento

Delegação é um modo (§4) apoiado numa relação `delegation` do #787 e contido no direito do delegante (DRR02). As demais regras são registros ligados a uma alocação, com gatilho, fonte de autoridade e vigência contida na dela.

| Regra | Rótulo | Definição | Quem pode deter |
| --- | --- | --- | --- |
| `override` | Override | Quem alcança os titulares substitui a decisão quando o gatilho ocorre. | Não titular que alcança todos os titulares, ou o delegante de alocação delegada. |
| `veto` | Veto | Bloqueia a decisão quando o gatilho ocorre, sem decidir no lugar. | Não titular que é unidade afetada ou alcança todos os titulares. |
| `escalation` | Escalonamento | Leva a decisão a outra instância quando o gatilho ocorre (impasse, limite excedido); obrigatório em decisão conjunta. | Não titular que alcança todos os titulares, ou o delegante de alocação delegada. |

## 7. Políticas: global, exceção local e parâmetro configurável

Quem pode alterar cada camada é parte do registro (`owner`, `approved_by`): política não é texto solto, e direito de decidir dentro de uma política não é direito de alterá-la.

| Camada | Rótulo | Campos próprios | Definição | Quem altera |
| --- | --- | --- | --- | --- |
| `global_policy` | Política global | `configurable` | Regra que vale para as unidades declaradas; declara quais parâmetros são configuráveis (`configurable`, possivelmente vazio). | O `owner`, que alcança (ou é) cada unidade a que a política se aplica. |
| `local_exception` | Exceção local | `parent`, `approved_by` | Desvio temporário de uma política global para parte das suas unidades, dentro da vigência da política-mãe. | Pedida pelo `owner` (unidade que alcança as unidades da exceção) e aprovada (`approved_by`) pelo owner da política-mãe; sempre com fim de vigência. |
| `configurable_parameter` | Parâmetro configurável | `parent`, `parameter` | Valor local de um parâmetro que a política global declara configurável. | O `owner` do parâmetro, dentro da política-mãe; parâmetro fora de `configurable` é recusado. |

## 8. Serviços compartilhados e centros de excelência

| Papel | Rótulo | Kinds | Definição | Base exigida | O que não é |
| --- | --- | --- | --- | --- | --- |
| `shared_service` | Serviço compartilhado | `legal_entity`, `shared_service_unit` | Provedor de capacidade/processo que executa para as unidades consumidoras. | Para cada consumidora, cita uma relação `shared_service_provision` do #787 do provedor para ela, vigente em todo o intervalo. | Não é dono, controlador nem titular por presunção: decide só com alocação explícita (tipicamente delegada) e não pode ser accountable sem ser titular. |
| `center_of_excellence` | Centro de excelência | `business_unit`, `operating_unit`, `department`, `shared_service_unit` | Provedor de conhecimento, padrão ou método para as unidades consumidoras. | Para cada consumidora, é consultado numa alocação que a afeta ou é owner de uma política que se aplica a ela; não cita relações de serviço. | Não é titular por presunção: padrão que propõe só vale por alocação ou política registrada. |

## 9. Hipóteses e regras de composição

### 9.1 Hipóteses SOSE

| ID | Hipótese |
| --- | --- |
| DRH01 | A decomposição em cinco papéis (decisão, accountability, execução, consulta, informação), os quatro modos, as sete classes de decisão, as três regras e as três camadas de política é autoral SOSE; `iso_37000_2021` só nomeia autoridade e accountability como conceitos de topo. |
| DRH02 | Alcance (pertencimento em qualquer visão do #787 mais controle societário) é condição necessária, nunca suficiente: autoridade central, override, escalonamento e autoria de política exigem alcance e um registro com fonte de autoridade. |
| DRH03 | Delegação transfere o direito de decidir no escopo delegado, não a accountability: o accountable de uma alocação delegada é o titular ou o delegante, declarado. |
| DRH04 | Toda alocação tem exatamente um accountable, também na decisão conjunta. |
| DRH05 | Exceção local é sempre temporária e aprovada por quem pode alterar a política-mãe; parâmetro configurável só existe se a política-mãe o declara. |
| DRH06 | Serviço compartilhado e centro de excelência são provedores: executam ou aconselham; só decidem com alocação explícita, e prover serviço não dá alcance. |
| DRH07 | Direito de decisão é independente da leitura de operating model (#788) e da autonomia observada: o mesmo arquétipo convive com autoridade central e autonomia local, e nenhum é derivado do outro. |

### 9.2 Regras

| ID | Tema | Regra |
| --- | --- | --- |
| DRR01 | unidade da matriz | Uma alocação é classe × escopo × modo × titulares × unidades afetadas × intervalo. Não existe alocação da organização inteira nem da classe inteira sem escopo declarado. |
| DRR02 | delegação | Delegar exige uma relação `delegation` do #787 vigente do delegante para o titular, e uma alocação do delegante da mesma classe que cubra as unidades afetadas e o intervalo; a delegação não ultrapassa o direito do delegante, e uma alocação delegada pode ser delegante de outra (subdelegação). |
| DRR03 | override | Não titular que alcança todos os titulares, ou o delegante de alocação delegada. O gatilho é declarado. |
| DRR04 | veto | Não titular que é unidade afetada ou alcança todos os titulares. O veto bloqueia, não substitui. |
| DRR05 | escalonamento | Decisão conjunta tem pelo menos uma regra de escalonamento; o destino alcança todos os titulares ou é o delegante. Regras ficam dentro da vigência da alocação. |
| DRR06 | quem altera a política | Política global é alterada pelo seu owner; exceção local é aprovada pelo owner da política-mãe; parâmetro é ajustado pelo owner do parâmetro dentro do que a política-mãe declara configurável. |
| DRR07 | decidir não é executar | Uma autoridade central (por exemplo, a holding) não executa por presunção os processos das unidades afetadas: cada executor é unidade afetada ou tem relação `operational_responsibility` ou `shared_service_provision` com uma unidade afetada. |
| DRR08 | conflito e tempo | Duas alocações não delegadas da mesma classe e do mesmo escopo não se sobrepõem no tempo sobre uma mesma unidade afetada. Mudança de autoridade é novo registro com intervalo semiaberto `[valid_from, valid_to)`. |

## 10. Registros tipados e invariantes

### 10.1 Registros

| Registro | Campos obrigatórios | Campos opcionais |
| --- | --- | --- |
| `allocation` | `id`, `decision_class`, `decision_scope`, `mode`, `holders`, `accountable`, `executes`, `consulted`, `informed`, `affected`, `delegation`, `policy`, `authority_source`, `valid_from`, `valid_to` | — |
| `rule` | `id`, `kind`, `allocation`, `by`, `trigger`, `authority_source`, `valid_from`, `valid_to` | — |
| `policy` | `id`, `layer`, `decision_class`, `statement`, `owner`, `applies_to`, `authority_source`, `valid_from`, `valid_to` | `configurable`, `parent`, `parameter`, `approved_by` |
| `provider` | `id`, `role`, `node`, `capability`, `consumers`, `relations`, `valid_from`, `valid_to` | — |
| `authority_source` | `kind`, `reference` | — |

Campos reservados produzem um código próprio em vez de `unknown_field`:

| Campo reservado | Código |
| --- | --- |
| `derived_from` | `derived_authority` |
| `inferred_from` | `derived_authority` |
| `archetype` | `derived_authority` |
| `owns` | `ownership_asserted` |
| `controls` | `ownership_asserted` |
| `statechart_type` | `runtime_governance_out_of_scope` |
| `runtime_guard` | `runtime_governance_out_of_scope` |

### 10.2 Invariantes

Cada código é produzido pelo validador de `tests/unit/sose/examples/test_organization_decision_rights_model.py` e tem pelo menos um contraexemplo na §12.

| Código | Invariante |
| --- | --- |
| `unknown_field` | Cada registro (alocação, regra, política, provedor, fonte de autoridade) só aceita os campos do seu tipo e traz todos os obrigatórios. |
| `derived_authority` | Autoridade é registrada, nunca derivada: `derived_from`, `inferred_from` e `archetype` são recusados (nem controle, nem arquétipo do #788, nem autonomia observada geram direito). |
| `ownership_asserted` | Ownership e controle são relações do #787: `owns` e `controls` em qualquer registro são recusados (provedor não é dono). |
| `runtime_governance_out_of_scope` | O modelo não cria StateChart nem guarda de runtime de governança: `statechart_type` e `runtime_guard` são recusados. |
| `duplicate_id` | Identificadores de alocações, regras, políticas e provedores são únicos no exemplo. |
| `invalid_structure` | A estrutura do exemplo é válida pelo validador do modelo #787. |
| `invalid_operating_model` | A leitura de operating model do exemplo é válida pelo validador do modelo #788. |
| `unknown_reference` | Nós, relações, alocações e políticas citados existem no exemplo. |
| `unknown_vocabulary` | Classe de decisão, modo, tipo de regra, camada de política e papel de provedor pertencem ao vocabulário fechado. |
| `kind_not_allowed` | Titulares, accountable, quem aprova, quem tem regra e owner de política têm kind em `holder_kinds`; afetadas, executoras, consumidoras e unidades de política em `affected_kinds`; consultadas e informadas em `participant_kinds`; provedores no kind do seu papel. |
| `invalid_interval` | Todo registro tem `valid_from` ISO e `valid_to` nulo ou posterior. |
| `missing_authority_source` | Alocações, regras e políticas citam fonte de autoridade com kind do #787 e referência: nenhuma autoridade é implícita, nem a autonomia local. |
| `missing_scope` | Alocação declara escopo de decisão e unidades afetadas; regra declara gatilho; política declara enunciado e unidades; provedor declara capacidade. |
| `holder_count_mismatch` | Decisão conjunta tem pelo menos dois titulares distintos; os demais modos têm exatamente um. |
| `mode_reach_mismatch` | O modo é coerente com o alcance (§4): central acima das afetadas, local na própria unidade, conjunta com titulares afetados ou acima. |
| `delegation_mismatch` | Alocação delegada cita relação `delegation` do #787 vigente em todo o intervalo cujo destino é o titular; as demais não citam delegação. |
| `delegation_exceeds_delegator` | O delegante tem alocação da mesma classe que cobre as unidades afetadas e o intervalo da delegada. |
| `accountability_mismatch` | O accountable é titular, ou o delegante numa alocação delegada. |
| `role_overlap` | Titulares e accountable não são consultados nem informados, e ninguém é consultado e informado na mesma alocação. |
| `execution_without_basis` | Toda alocação nomeia executor, e cada executor é afetado ou tem relação `operational_responsibility` ou `shared_service_provision` vigente com uma unidade afetada. |
| `conflicting_allocation` | Alocações não delegadas com mesma classe e escopo não se sobrepõem no tempo sobre uma mesma unidade afetada. |
| `rule_authority_mismatch` | Quem detém override, veto ou escalonamento não é titular e tem a posição exigida pelo tipo de regra (§6). |
| `rule_outside_allocation` | A vigência de uma regra está contida na vigência da alocação. |
| `joint_without_escalation` | Toda decisão conjunta tem pelo menos uma regra de escalonamento. |
| `policy_owner_out_of_reach` | O owner de uma política é ou alcança cada unidade a que ela se aplica, em todo o intervalo. |
| `policy_layer_mismatch` | Cada camada carrega só os campos próprios (§7); exceção e parâmetro têm política global mãe da mesma classe, com unidades e vigência contidas nas dela. |
| `exception_mismatch` | Exceção local é aprovada pelo owner da política-mãe e tem fim de vigência. |
| `parameter_not_declared` | Parâmetro configurável está em `configurable` da política-mãe. |
| `policy_mismatch` | A política citada por uma alocação tem a mesma classe, se aplica a todas as unidades afetadas e cobre a vigência da alocação. |
| `provider_without_basis` | Provedor tem a base exigida pelo seu papel (§8) para cada consumidora. |

## 11. Matriz decisão × autoridade × unidade responsável × unidades afetadas

Todas as alocações dos exemplos, na ordem da JSON. Titulares detêm o direito de decisão; o accountable responde pelo resultado; executoras aplicam a decisão.

| Alocação | Classe | Escopo | Modo | Titulares | Accountable | Executoras | Afetadas | Consultadas | Informadas | Exemplo |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `d_capex` | `capital_investment` | investimentos de capital acima do limite do grupo | `central` | `hold_d` | `hold_d` | `sub_dn`, `sub_ds` | `sub_dn`, `sub_ds` | `sub_dn`, `sub_ds` | — | `diversified_holding` |
| `d_price_n` | `pricing` | preços e descontos da operação | `local` | `ou_dn` | `ou_dn` | `ou_dn` | `ou_dn` | — | `sub_dn` | `diversified_holding` |
| `d_price_s` | `pricing` | preços e descontos da operação | `local` | `ou_ds` | `ou_ds` | `ou_ds` | `ou_ds` | — | `sub_ds` | `diversified_holding` |
| `r_std` | `product_process_standards` | padrão de operação de loja (layout, sortimento-base e procedimentos) | `central` | `co_r` | `co_r` | `store_ra`, `store_rb` | `store_ra`, `store_rb` | `coe_r` | `store_ra`, `store_rb` | `replicated_store_chain` |
| `r_wf_a` | `workforce` | escala de turnos da loja | `local` | `store_ra` | `store_ra` | `store_ra` | `store_ra` | — | — | `replicated_store_chain` |
| `r_wf_b` | `workforce` | escala de turnos da loja | `local` | `store_rb` | `store_rb` | `store_rb` | `store_rb` | — | — | `replicated_store_chain` |
| `c_cap` | `capacity_allocation` | alocação de capacidade de frota entre regiões | `central` | `bu_c` | `bu_c` | `ou_c1`, `ou_c2` | `ou_c1`, `ou_c2` | `ou_c1`, `ou_c2` | — | `coordinated_regions` |
| `c_price` | `pricing` | preço de contratos de clientes atendidos pelas duas regiões | `joint` | `ou_c1`, `ou_c2` | `ou_c1` | `ou_c1`, `ou_c2` | `ou_c1`, `ou_c2` | — | `bu_c` | `coordinated_regions` |
| `c_proc_1` | `procurement` | compras locais de insumos da região | `local` | `ou_c1` | `ou_c1` | `ou_c1` | `ou_c1` | — | — | `coordinated_regions` |
| `c_proc_2` | `procurement` | compras locais de insumos da região | `local` | `ou_c2` | `ou_c2` | `ou_c2` | `ou_c2` | — | — | `coordinated_regions` |
| `u_proc_strat` | `procurement` | seleção de fornecedores estratégicos do grupo | `central` | `hold_u` | `hold_u` | `ssc_u` | `sub_ua`, `sub_ub` | `sub_ua`, `sub_ub` | — | `unified_shared_services` |
| `u_proc_a` | `procurement` | pedidos de compra operacionais | `local` | `sub_ua` | `sub_ua` | `ssc_u` | `sub_ua` | — | — | `unified_shared_services` |
| `u_proc_b` | `procurement` | pedidos de compra operacionais | `local` | `sub_ub` | `sub_ub` | `ssc_u` | `sub_ub` | — | — | `unified_shared_services` |
| `u_proc_deleg` | `procurement` | aprovação de pedidos de compra até o limite interno | `delegated` | `ssc_u` | `sub_ua` | `ssc_u` | `sub_ua` | — | — | `unified_shared_services` |
| `u_risk` | `risk_compliance` | apetite de risco e controles de conformidade | `central` | `hold_u` | `hold_u` | `sub_ua`, `sub_ub` | `sub_ua`, `sub_ub` | — | `ssc_u` | `unified_shared_services` |

Regras, políticas e provedores dos exemplos:

| Regra | Tipo | Alocação | Quem | Gatilho |
| --- | --- | --- | --- | --- |
| `r_ovr_wf_a` | `override` | `r_wf_a` | `co_r` | Escala da loja viola a jornada máxima da política da companhia. |
| `c_esc_price` | `escalation` | `c_price` | `bu_c` | As regiões não chegam a acordo sobre o preço em cinco dias úteis. |
| `c_veto_cap` | `veto` | `c_cap` | `ou_c2` | Realocação retira capacidade já comprometida com clientes da região 2. |
| `c_ovr_proc_1` | `override` | `c_proc_1` | `bu_c` | Fornecedor escolhido pela região está bloqueado por risco. |
| `u_esc_deleg` | `escalation` | `u_proc_deleg` | `sub_ua` | Pedido acima do limite delegado. |

| Política | Camada | Classe | Owner | Aplica-se a | Mãe | Enunciado |
| --- | --- | --- | --- | --- | --- | --- |
| `d_pol_capex` | `global_policy` | `capital_investment` | `hold_d` | `sub_dn`, `sub_ds` | — | Investimento acima do limite do grupo exige aprovação da holding. |
| `r_pol_std` | `global_policy` | `product_process_standards` | `co_r` | `store_ra`, `store_rb` | — | Lojas seguem o padrão de operação publicado pela companhia. |
| `r_pol_wf` | `global_policy` | `workforce` | `co_r` | `store_ra`, `store_rb` | — | Jornada e horas extras seguem a política de pessoal da companhia. |
| `r_par_a` | `configurable_parameter` | `workforce` | `store_ra` | `store_ra` | `r_pol_wf` | A loja A fixa seu limite semanal de horas extras dentro da política. |
| `r_exc_b` | `local_exception` | `workforce` | `store_rb` | `store_rb` | `r_pol_wf` | Turno noturno adicional na loja B durante o inventário anual. |
| `u_pol_proc` | `global_policy` | `procurement` | `hold_u` | `sub_ua`, `sub_ub` | — | Compras usam fornecedores homologados pela holding. |

| Provedor | Papel | Nó | Capacidade | Consumidoras |
| --- | --- | --- | --- | --- |
| `r_coe` | `center_of_excellence` | `coe_r` | padrões de operação de loja | `store_ra`, `store_rb` |
| `u_ssc` | `shared_service` | `ssc_u` | processamento de compras | `sub_ua`, `sub_ub` |

## 12. Exemplos e contraexemplos

Todos sintéticos. Cada exemplo tem uma estrutura #787 e uma avaliação #788; a leitura de arquétipo é derivada pelo validador do #788, e cada arquétipo tem um exemplo com pelo menos uma autoridade central e uma autonomia local.

| Exemplo | Leitura #788 | Alocações | Regras | Políticas | Provedores | Descrição |
| --- | --- | --- | --- | --- | --- | --- |
| `diversified_holding` | `diversification` | 3 | 0 | 1 | 0 | Holding com duas subsidiárias em negócios sem relação operacional: a holding decide centralmente investimentos de capital acima do limite do grupo, e cada operação decide localmente seus preços. |
| `replicated_store_chain` | `replication` | 3 | 1 | 4 | 1 | Rede de lojas próprias de uma companhia com o mesmo padrão de operação: a companhia decide centralmente o padrão de loja (com um centro de excelência consultado), e cada loja decide localmente sua escala de turnos dentro de uma política com parâmetro configurável e exceção local temporária. |
| `coordinated_regions` | `coordination` | 4 | 3 | 0 | 0 | Unidade de negócio com duas regiões que atendem os mesmos clientes com cadastro e frota compartilhados, mas processos próprios: a unidade de negócio aloca capacidade centralmente, as regiões decidem em conjunto o preço de contratos comuns e cada região decide localmente suas compras. |
| `unified_shared_services` | `unification` | 5 | 1 | 1 | 1 | Grupo integrado e padronizado com centro de serviços compartilhados: a holding decide centralmente fornecedores estratégicos e o apetite de risco, cada subsidiária decide localmente seus pedidos operacionais, o centro de serviços executa as compras das duas e só aprova pedidos da subsidiária A por delegação explícita. |

- **`diversified_holding`** demonstra: Autoridade central sobre capital apoiada em controle societário (alcance), registrada com fonte de autoridade própria. Autonomia local de preço sem delegação: direito original da unidade, com fonte declarada. Quem executa o investimento são as subsidiárias, não a holding.
- **`replicated_store_chain`** demonstra: Política global, parâmetro configurável pela loja e exceção local aprovada por quem pode alterar a política-mãe. Centro de excelência como provedor de conhecimento consultado, sem direito de decisão. Override pela companhia de uma decisão local em gatilho declarado.
- **`coordinated_regions`** demonstra: Autoridade conjunta com escalonamento obrigatório para quem alcança os dois titulares. Veto de uma unidade afetada sobre decisão central, sem decidir no lugar. Override da unidade de negócio sobre compra local em gatilho declarado.
- **`unified_shared_services`** demonstra: Shared service como provedor de processo: executa sem ser dono nem titular por presunção. Delegação apoiada em relação `delegation` do #787, contida no direito do delegante, com o delegante mantendo a accountability e recebendo o escalonamento. A holding decide sem executar os processos das subsidiárias.

Contraexemplos aplicam mutações (`set`, `add`, `remove`) a um exemplo-base (`base`) e violam exatamente um invariante.

| Contraexemplo | Viola | Base | Descrição |
| --- | --- | --- | --- |
| `allocation_with_organization_id` | `unknown_field` | `diversified_holding` | Alocação carrega `organization_id` como se o direito de decisão fosse atributo da `OrganizationDefinition`. |
| `authority_derived_from_control` | `derived_authority` | `diversified_holding` | Direito central de capital declarado como derivado da relação de controle, em vez de registrado com fonte própria. |
| `authority_derived_from_archetype` | `derived_authority` | `replicated_store_chain` | Direito central de padrão de loja justificado pelo arquétipo `replication` do #788. |
| `shared_service_owns_consumers` | `ownership_asserted` | `unified_shared_services` | O registro do centro de serviços declara possuir as subsidiárias que atende. |
| `allocation_as_governance_statechart` | `runtime_governance_out_of_scope` | `coordinated_regions` | Alocação de capacidade declarada como tipo de StateChart de governança executável. |
| `rule_reuses_allocation_id` | `duplicate_id` | `coordinated_regions` | Regra de escalonamento com o mesmo id da alocação que ela governa. |
| `structure_breaks_787_model` | `invalid_structure` | `diversified_holding` | A estrutura dá identidade legal a uma unidade operacional, violando o modelo #787. |
| `operating_model_violates_788` | `invalid_operating_model` | `coordinated_regions` | A leitura de operating model do exemplo avalia uma unidade só, violando o modelo #788. |
| `executor_not_in_structure` | `unknown_reference` | `coordinated_regions` | Alocação cita um executor que não existe na estrutura #787. |
| `unknown_decision_class` | `unknown_vocabulary` | `coordinated_regions` | Alocação usa a classe de decisão `marketing`, fora do vocabulário fechado. |
| `site_as_decision_holder` | `kind_not_allowed` | `coordinated_regions` | Um site decide compras: locais operam, mas não são titulares de direito de decisão. |
| `allocation_inverted_interval` | `invalid_interval` | `coordinated_regions` | Alocação termina antes de começar. |
| `local_autonomy_without_source` | `missing_authority_source` | `coordinated_regions` | Autonomia local de compras sem fonte de autoridade: seria autoridade implícita. |
| `joint_with_single_holder` | `holder_count_mismatch` | `coordinated_regions` | Decisão conjunta com um único titular. |
| `shared_service_as_central_authority` | `mode_reach_mismatch` | `unified_shared_services` | O centro de serviços aparece como autoridade central sobre as subsidiárias que só atende: prover serviço não dá alcance nem direito de decisão. |
| `local_decision_for_sibling` | `mode_reach_mismatch` | `coordinated_regions` | Região 1 decide localmente compras que afetam a região 2, que ela não alcança. |
| `delegation_after_revocation` | `delegation_mismatch` | `unified_shared_services` | Alocação delegada continua vigente depois que a relação `delegation` do #787 terminou. |
| `delegation_beyond_delegator` | `delegation_exceeds_delegator` | `unified_shared_services` | Subsidiária A delega ao centro de serviços a aprovação de pedidos também da subsidiária B, sobre a qual não tem direito. |
| `shared_service_accountable_for_consumer` | `accountability_mismatch` | `unified_shared_services` | O centro de serviços é declarado accountable por pedidos que a subsidiária A decide. |
| `holder_also_consulted` | `role_overlap` | `coordinated_regions` | A unidade de negócio decide e também aparece como consultada na mesma decisão. |
| `holding_executes_subsidiary_process` | `execution_without_basis` | `unified_shared_services` | A holding é declarada executora dos controles de conformidade das subsidiárias sem responsabilidade operacional nem provisão de serviço. |
| `central_and_local_same_scope` | `conflicting_allocation` | `unified_shared_services` | Subsidiária B declara decisão local sobre o mesmo escopo que a holding decide centralmente, no mesmo período. |
| `allocation_without_scope` | `missing_scope` | `coordinated_regions` | Alocação sem escopo de decisão, lida como direito sobre toda a classe de decisão. |
| `shared_service_overrides_consumer` | `rule_authority_mismatch` | `unified_shared_services` | O centro de serviços se atribui override sobre pedidos da subsidiária B. |
| `escalation_outlives_allocation` | `rule_outside_allocation` | `coordinated_regions` | Regra de escalonamento continua vigente depois do fim da decisão conjunta. |
| `joint_without_escalation` | `joint_without_escalation` | `coordinated_regions` | Decisão conjunta de preço sem regra de escalonamento para impasse. |
| `shared_service_owns_global_policy` | `policy_owner_out_of_reach` | `unified_shared_services` | O centro de serviços aparece como quem altera a política de compras das subsidiárias. |
| `global_policy_with_parent` | `policy_layer_mismatch` | `replicated_store_chain` | Política global declarada como filha de outra política global. |
| `open_ended_exception` | `exception_mismatch` | `replicated_store_chain` | Exceção local sem fim de vigência: viraria política paralela. |
| `exception_self_approved` | `exception_mismatch` | `replicated_store_chain` | Loja B aprova a própria exceção em vez de quem pode alterar a política-mãe. |
| `undeclared_parameter` | `parameter_not_declared` | `replicated_store_chain` | Loja A configura um parâmetro que a política global não declara configurável. |
| `allocation_under_wrong_policy` | `policy_mismatch` | `replicated_store_chain` | Escala de turnos vinculada à política de padrão de loja (outra classe de decisão). |
| `shared_service_without_provision` | `provider_without_basis` | `unified_shared_services` | O centro de serviços declara atender a subsidiária B sem relação `shared_service_provision` com ela. |

## 13. Relação com SOSE (sem mudança de runtime)

Os contratos citados existem no código e são resolvidos pelo teste de documentação; nenhum deles representa direito de decisão, e o modelo não cria contrato novo.

| Conceito | Contrato SOSE | Relação |
| --- | --- | --- |
| execution_responsibility ↔ owner de componente | `src/sose/composition/organization.py::ProcessComponent.owner_id` | Pelo binding #787 (nó → `component_id`, `owner_id`), o owner de um componente é no máximo evidência de responsabilidade de execução da unidade; não é titular, accountable nem owner de política. |
| atribuição qualificada por owner (#496) | `src/sose/composition/model.py::BoundaryMessage.source_owner_id` | Uma `BoundaryMessage` v2 atribui a publicação a componentes e owners admitidos (`source_owner_id`, `destination_owner_id`); prova roteamento e atribuição, não direito de decidir o conteúdo. |
| autoridade de transição (#545, #494) | `src/sose/core/transition_authority.py::TransitionAuthority` | Atestação criptográfica de que o Engine executou uma transição de StateChart; a chave de assinatura não representa titular de direito de decisão e um recibo não prova que a decisão foi autorizada. |
| continuidade de owner na cadeia de recibos | `src/sose/core/attestation_chain.py::verify_entity_history` | A cadeia autenticada de uma entidade não troca de owner; isso atesta continuidade de execução, não delegação: delegar um direito não muda o `owner_id` de nenhum componente. |
| política ↔ referência de configuração | `src/sose/composition/organization.py::OperationalConfigReference` | Uma política deste modelo poderia ser citada por uma `OperationalConfigReference` de kind `policy`, mas o contrato declara que a referência não é autoridade de execução. |
| admissão recusa políticas (fail closed) | `src/sose/composition/organization_admission.py::validate_organization_admission` | A admissão recusa qualquer definição com referência operacional: não há caminho de runtime pelo qual uma política ou alocação deste modelo mude o comportamento SOSE. |
| capacity_allocation ↔ pool físico | `src/sose/composition/organization.py::PhysicalPoolRef.owner_id` | O owner de um pool físico é escopo de recurso; não é titular da decisão de alocação de capacidade, que exige alocação registrada. |
| information_right ↔ fronteira entre componentes | `src/sose/composition/organization.py::BoundaryBinding` | Uma `BoundaryBinding` é no máximo `information_exchange` (#787); não cria direito de consulta nem de informação. |

- Não há Governance StateChart: estado de entidade continua mudando só por StateCharts de domínio, e nenhuma alocação, regra ou política vira estado, evento ou guarda (`runtime_governance_out_of_scope`).
- Não há autoridade implícita: `owner_id`, `TransitionAuthority`, `BoundaryMessage` e `PhysicalPoolRef` atribuem execução ou recurso, nunca direito de decisão; o teste de documentação verifica que nenhum módulo de `src/sose` define direito de decisão ou governança.

## 14. Lacunas e dependências

| ID | Depende de | Lacuna |
| --- | --- | --- |
| DRG01 | — | A página da ISO não foi lida (iso.org exibiu verificação anti-bot em 2026-12-18; registro #785, lacunas G01/G02): o único uso externo são os nomes autoridade e accountability de `iso_37000_2021`, `citavel_com_ressalva` com metadados `declarado_na_issue`. |
| DRG02 | #786 | O crosswalk entre frameworks é do #786 (aberto): papéis, modos, classes, regras e camadas permanecem hipóteses SOSE até lá; `iso_dis_37014` (draft) sobre grupos controlados é só acompanhado, nunca citado como norma. |
| DRG03 | — | Só nós internos do #787 são titulares, consultados ou informados: reguladores, auditores, conselhos externos e arbitragem entre sócios de joint venture (escalonamento sem nó interno que alcance os sócios) não são modelados. |
| DRG04 | — | Alçadas e limites (valores, moedas, faixas) ficam em texto no escopo da decisão: não há limite calculável nem comparação de limites entre delegante e delegado. |
| DRG05 | #783 | Os exemplos são sintéticos e sem bindings; ligar alocações a `OrganizationDefinition` reais e a arquétipos catalogados é do #783 (e #782); impor direitos em runtime exigiria ADR própria. |
| DRG06 | — | Indivíduos, cargos e comitês estão fora de escopo (guardrail do #781): titulares são unidades do #787, não pessoas. |

## 15. Política de versão

- **`model_versioning`:** SemVer em `model_version`: MAJOR muda esquema ou remove papel, modo, classe, regra, camada ou invariante; MINOR adiciona vocabulário, invariante ou exemplo; PATCH corrige texto sem mudar semântica.
- **`pinned_models`:** `structure_model.model_version` (#787) e `operating_model.model_version` (#788) fixam as versões usadas; um MAJOR de qualquer um exige revisar este modelo na mesma entrega; MINOR/PATCH só atualizam o pino.
- **`sources`:** Cada fonte citada repete `registry_version`, `claim_gate` e estados de verificação do registro #785; um `claim_gate` bloqueado retira a fonte de `external_anchor`.
- **`counterexamples`:** Todo invariante tem pelo menos um contraexemplo que o viola sozinho; remover um invariante exige remover seus contraexemplos na mesma versão MAJOR.
- **`runtime`:** Este modelo não altera contratos de runtime SOSE; transformar alocações em campos de `OrganizationDefinition`, admissão ou StateChart exige ADR própria.

## 16. Critérios de aceitação do #789

- **Matriz decisão × autoridade × unidade responsável × unidades afetadas:** §11 (todas as alocações dos exemplos, com titulares, accountable, executoras, afetadas, consultadas e informadas); registro `allocation` e invariantes `missing_scope`, `holder_count_mismatch`, `mode_reach_mismatch`, `accountability_mismatch`, `role_overlap`, `conflicting_allocation`.
- **Regras de delegação, override, veto e escalonamento, incluindo quem pode alterar a política:** §6, §7, DRR02–DRR06; invariantes `delegation_mismatch`, `delegation_exceeds_delegator`, `rule_authority_mismatch`, `rule_outside_allocation`, `joint_without_escalation`, `policy_owner_out_of_reach`, `policy_layer_mismatch`, `exception_mismatch`, `parameter_not_declared`.
- **Pelo menos um exemplo de autoridade central e outro de autonomia local para cada arquétipo:** §12; um exemplo por arquétipo do #788 (leitura derivada pelo validador do #788), cada um com alocação `central` e alocação `local`, conferido por teste.
- **Relação com SOSE sem Governance StateChart genérico nem autoridade implícita:** §13; campos reservados `statechart_type`/`runtime_guard` e `derived_from`/`inferred_from`/`archetype`; `missing_authority_source` também para autonomia local; teste que resolve cada contrato citado, que executa a admissão para confirmar que ela recusa referências de política e que confere a ausência de runtime de governança em `src/sose`.
- **Escopo da issue:** distinção entre direito de decisão, accountability, execução, consulta e informação (§3); autoridade central, delegada, local e conjunta com escopo e vigência (§4); classes de decisão (§5); serviços compartilhados e centros de excelência como provedores (§8, `shared_service_as_central_authority`, `shared_service_owns_consumers`); política global, exceção local e parâmetro (§7); governança de grupo sem presumir que a holding executa (DRR07, `holding_executes_subsidiary_process`).
