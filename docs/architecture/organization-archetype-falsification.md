# Cenários comparativos de falsificação dos arquétipos (#795)

- **Status:** cenários de validação (research / validation); **não** são PRD, TRD nem ADR, não são API de runtime, não geram `OrganizationDefinition`, não são admissão, não editam a matriz canônica, não medem desempenho e não fazem afirmação científica OD-5a/OD-5b.
- **Versão dos cenários:** `1.0.0` (machine-readable: [`organization-archetype-falsification.v1.json`](organization-archetype-falsification.v1.json)).
- **Documentos fixados:** `organization-structure-model.v1.json` `1.0.0`, `organization-operating-model.v1.json` `1.0.0`, `organization-decision-rights-model.v1.json` `1.0.0`, `canonical-domain-organization-matrix.v1.json` `1`, `organization-anchor-archetypes.v1.json` `1.0.0`, `organization-archetype-models.v1.json` `1.0.0`.
- **Rastreamento:** #795 → #782 → #779. Depende de #787 ([estrutura](organization-structure-model.md)), #788 ([dimensões](organization-operating-model.md)), #789 ([direitos de decisão](organization-decision-rights-model.md)), #790 ([arquétipos âncora](organization-anchor-archetypes.md)) e #791–#794 ([modelos de referência](organization-archetype-models.md)). Relacionadas: #783/#797 (catálogo e matriz).
- **Verificação:** `tests/unit/sose/examples/test_organization_archetype_falsification.py` valida cada configuração e caso com os validadores do #787, #788 e #789 através do validador do #791–#794, deriva as observações estruturais com os leitores desses modelos, aplica o controle de cada cenário e os cinco falsificadores mínimos, compara tudo com as expectativas declaradas e aplica um contraexemplo por invariante. `tests/unit/sose/examples/test_organization_archetype_falsification_docs.py` renderiza cada tabela deste documento a partir da JSON.

## 1. Pergunta e protocolo

Os quatro arquétipos são diferenças organizacionais reais no modelo ou só nomes, setores e topologias de processo? Cada cenário responde com um experimento controlado: a mesma coleção de domínios SOSE, as mesmas unidades e o mesmo escopo de processo são configurados como Unification, Coordination, Replication e Diversification, e só as propriedades organizacionais mudam.

- **P1.** Cada cenário fixa as unidades avaliadas, seus nós, os vínculos de componente, os domínios SOSE e o escopo de processo; as quatro configurações os repetem sem mudança (`uncontrolled_variation`).
- **P2.** Só variam as propriedades organizacionais listadas em `varied_properties`: relações de autoridade, contrato e informação, nós de grupo, avaliações, autonomia, direitos de decisão, provedores, dependências e afirmações de autoridade.
- **P3.** As observações esperadas de cada configuração, o veredito de cada caso e as diferenças de cada par da matriz são declarados nesta JSON antes da avaliação; o leitor nunca lê `expected` nem `differs_in`, e o teste só compara.
- **P4.** Toda observação é derivada dos registros pelos leitores do #787, #788, #789 e #791–#794; nenhuma é escrita como rótulo.
- **P5.** Um caso só recebe arquétipo quando nenhum critério de inconclusividade ou hibridez se aplica; senão o veredito é `hybrid` ou `inconclusive` com o critério.

## 2. Cenários e controle

As colunas marcadas como constantes são idênticas nas quatro configurações de cada cenário (`uncontrolled_variation`). As duas coleções de domínios não se sobrepõem, de modo que o mesmo arquétipo aparece sobre domínios diferentes e arquétipos diferentes sobre os mesmos domínios.

| Cenário | Descrição | Domínios SOSE (constantes) | Unidades (constantes) | Escopo de processo (constante) |
| --- | --- | --- | --- | --- |
| `s1_pedidos` | Atendimento de pedidos em duas regionais | `order_to_cash`, `warehouse_fulfillment` | `reg_n`, `reg_s` | atendimento de pedidos (order_to_cash + warehouse_fulfillment) |
| `s2_manufatura` | Produção e suprimento em duas plantas | `manufacturing`, `p2p`, `warehouse_management` | `pl_a`, `pl_b` | produção e suprimento (manufacturing + p2p + warehouse_management) |

Só variam:

| Propriedade que varia | Registros | Referências |
| --- | --- | --- |
| `integration` | `reference.operating_model.assessments[*].integration`<br>`dependencies` | `788:dimension:integration` |
| `standardization` | `reference.operating_model.assessments[*].standardization`<br>`reference.policies` | `788:dimension:standardization` |
| `autonomy` | `reference.operating_model.autonomy` | `788:dimension:autonomy` |
| `decision_rights` | `reference.allocations`<br>`reference.rules`<br>`reference.providers` | `789:decision_class:product_process_standards`, `789:decision_class:capacity_allocation` |
| `ownership` | `reference.structure.relations (legal_ownership, control, organizational_membership)`<br>`reference.structure.nodes (fora das unidades)`<br>`claims` | `787:relation_type:legal_ownership`, `787:relation_type:control` |
| `contract_scope` | `reference.structure.relations (contract, shared_service_provision, information_exchange)` | `787:relation_type:contract` |

## 3. Observações estruturais

Toda observação é derivada dos registros pelo leitor; nenhuma é rótulo. A assinatura estrutural de uma configuração (usada pelo F1) é o conjunto de todas as observações; a leitura do #788 sozinha nunca basta, porque cada par também tem de diferir fora dos polos avaliados.

| Observação | Grupo | Derivação |
| --- | --- | --- |
| `integration_pole` | `integration` | Polo do #788 das facetas de integração avaliadas na avaliação principal (`high`, `low`, `mixed` ou `undetermined`). |
| `unit_coupling` | `integration` | Alguma unidade avaliada está no raio de impacto (fecho dos dependentes, `blast_radius` do #791–#794) de outra unidade avaliada. |
| `integration_mechanisms` | `integration` | Tipos de dependência declarados por unidades avaliadas, exceto `shared_service` (provedor comum não é integração entre unidades). |
| `standardization_pole` | `standardization` | Polo do #788 das facetas de padronização avaliadas na avaliação principal. |
| `standards_authority` | `standardization` | Modos (#789) das alocações `product_process_standards` que afetam as unidades: quem define o padrão. |
| `operational_decision_authority` | `authority` | Modos (#789) das alocações `capacity_allocation` que afetam as unidades: quem decide a operação entre unidades. |
| `authority_basis` | `authority` | Tipos de relação de autoridade (#787 `organizational_membership`, `control`, `legal_ownership`, `delegation`) que tocam as unidades ou seus ancestrais (#789). |
| `shared_execution` | `responsibility` | Tipos dos nós fora das unidades e de seus ancestrais que executam (#789 `executes`) ou respondem operacionalmente (`operational_responsibility`) pelo processo das unidades. |
| `contract_scope` | `responsibility` | Tipos de contrato (#787) entre nós que são unidades ou seus ancestrais. |

Uma faceta de integração no polo alto só é aceita com dependência declarada entre unidades avaliadas do tipo que a sustenta (a dependência é sustentada pelo provedor ser outra unidade avaliada ou por pelo menos duas unidades dependerem do mesmo provedor):

| Faceta de integração no polo alto | Dependências que a sustentam |
| --- | --- |
| `shared_data` | `shared_record` |
| `end_to_end_flow` | `end_to_end_flow` |
| `causal_dependency` | `end_to_end_flow` |
| `decision_coordination` | `joint_decision` |

## 4. Expectativas declaradas antes da avaliação

### Atendimento de pedidos em duas regionais (`s1_pedidos`)

| Configuração | Arquétipo | Âncora #790 | Avaliação principal | Organização |
| --- | --- | --- | --- | --- |
| `s1_unification` | `unification` | `anchor_unification` | `a_s1_uni` | Companhia única: registro mestre e fluxo de ponta a ponta comuns, processo e controles uniformes decididos centralmente, centro de serviços executa compras e faturamento. |
| `s1_coordination` | `coordination` | `anchor_coordination` | `a_s1_coo` | Companhia federada: registro comum mantido por uma unidade, fluxo entre unidades e plano de capacidade conjunto; cada unidade decide seu processo e tecnologia. |
| `s1_replication` | `replication` | `anchor_replication` | `a_s1_rep` | Rede replicada: mesmo processo, tecnologia e controles decididos pela rede; cada unidade mantém seus registros e decide sua capacidade, sem dependência entre unidades. |
| `s1_diversification` | `diversification` | `anchor_diversification` | `a_s1_div` | Holding com subsidiárias controladas: só relatório financeiro e comitê; cada negócio decide processo e capacidade; a holding decide capital, não executa. |

| Observação esperada | `unification` | `coordination` | `replication` | `diversification` |
| --- | --- | --- | --- | --- |
| `integration_pole` | `high` | `high` | `low` | `low` |
| `unit_coupling` | `true` | `true` | `false` | `false` |
| `integration_mechanisms` | `end_to_end_flow`, `shared_record` | `end_to_end_flow`, `joint_decision`, `shared_record` | — | — |
| `standardization_pole` | `high` | `low` | `high` | `low` |
| `standards_authority` | `central` | `local` | `central` | `local` |
| `operational_decision_authority` | `central` | `joint` | `local` | `local` |
| `authority_basis` | `organizational_membership` | `organizational_membership` | `organizational_membership` | `control`, `legal_ownership`, `organizational_membership` |
| `shared_execution` | `shared_service_unit` | — | — | — |
| `contract_scope` | — | — | — | `supply` |
| veredito | `unification` | `coordination` | `replication` | `diversification` |

### Produção e suprimento em duas plantas (`s2_manufatura`)

| Configuração | Arquétipo | Âncora #790 | Avaliação principal | Organização |
| --- | --- | --- | --- | --- |
| `s2_unification` | `unification` | `anchor_unification` | `a_s2_uni` | Companhia única: registro mestre e fluxo de ponta a ponta comuns, processo e controles uniformes decididos centralmente, centro de serviços executa compras e faturamento. |
| `s2_coordination` | `coordination` | `anchor_coordination` | `a_s2_coo` | Companhia federada: registro comum mantido por uma unidade, fluxo entre unidades e plano de capacidade conjunto; cada unidade decide seu processo e tecnologia. |
| `s2_replication` | `replication` | `anchor_replication` | `a_s2_rep` | Rede replicada: mesmo processo, tecnologia e controles decididos pela rede; cada unidade mantém seus registros e decide sua capacidade, sem dependência entre unidades. |
| `s2_diversification` | `diversification` | `anchor_diversification` | `a_s2_div` | Holding com subsidiárias controladas: só relatório financeiro e comitê; cada negócio decide processo e capacidade; a holding decide capital, não executa. |

| Observação esperada | `unification` | `coordination` | `replication` | `diversification` |
| --- | --- | --- | --- | --- |
| `integration_pole` | `high` | `high` | `low` | `low` |
| `unit_coupling` | `true` | `true` | `false` | `false` |
| `integration_mechanisms` | `end_to_end_flow`, `shared_record` | `end_to_end_flow`, `joint_decision`, `shared_record` | — | — |
| `standardization_pole` | `high` | `low` | `high` | `low` |
| `standards_authority` | `central` | `local` | `central` | `local` |
| `operational_decision_authority` | `central` | `joint` | `local` | `local` |
| `authority_basis` | `organizational_membership` | `organizational_membership` | `organizational_membership` | `control`, `legal_ownership`, `organizational_membership` |
| `shared_execution` | `shared_service_unit` | — | — | — |
| `contract_scope` | — | — | — | `supply` |
| veredito | `unification` | `coordination` | `replication` | `diversification` |

As expectativas dos dois cenários são as mesmas por arquétipo: a assinatura acompanha a organização, não a coleção de domínios.

## 5. Matriz de discriminação

Para cada par de arquétipos, as observações que diferem são declaradas antes e conferidas em cada cenário (igualdade exata). Quando os polos de integração diferem, o acoplamento entre unidades e os mecanismos também diferem; quando os de padronização diferem, quem define o padrão também difere.

| ID | Par | Polos que diferem | Observações que diferem | Leitura |
| --- | --- | --- | --- | --- |
| DM1 | `unification` × `coordination` | `standardization` | `integration_mechanisms`, `operational_decision_authority`, `shared_execution`, `standardization_pole`, `standards_authority` | Mesmo polo de integração com mecanismos diferentes (decisão conjunta em Coordination); quem define o padrão separa os dois. |
| DM2 | `unification` × `replication` | `integration` | `integration_mechanisms`, `integration_pole`, `operational_decision_authority`, `shared_execution`, `unit_coupling` | Mesmo padrão central; só Unification tem registro e fluxo comuns, acoplamento entre unidades e execução compartilhada. |
| DM3 | `unification` × `diversification` | `both` | `authority_basis`, `contract_scope`, `integration_mechanisms`, `integration_pole`, `operational_decision_authority`, `shared_execution`, `standardization_pole`, `standards_authority`, `unit_coupling` | Polos opostos nas duas dimensões: todos os grupos de observação diferem. |
| DM4 | `coordination` × `replication` | `both` | `integration_mechanisms`, `integration_pole`, `operational_decision_authority`, `standardization_pole`, `standards_authority`, `unit_coupling` | Polos opostos: acoplamento e decisão conjunta de um lado, padrão central sem acoplamento do outro. |
| DM5 | `coordination` × `diversification` | `integration` | `authority_basis`, `contract_scope`, `integration_mechanisms`, `integration_pole`, `operational_decision_authority`, `unit_coupling` | Mesma autonomia de padrão; só Coordination tem registro, fluxo e decisão conjunta entre unidades. |
| DM6 | `replication` × `diversification` | `standardization` | `authority_basis`, `contract_scope`, `standardization_pole`, `standards_authority` | Nenhuma das duas acopla unidades; o padrão central separa Replication, o controle societário com contrato de fornecimento marca esta Diversification. |

## 6. Falsificadores mínimos

Cada falsificador do #795 é um código do validador, um teste próprio e pelo menos um contraexemplo que o viola sozinho.

| ID | Código | Falsificador mínimo (#795) | Verificação | Contraexemplos |
| --- | --- | --- | --- | --- |
| F1 | `indistinct_pair` | Se dois arquétipos geram a mesma estrutura de autoridade, integração, padronização e responsabilidades, a distinção entre eles não foi modelada. | Em cada cenário, as quatro configurações cobrem os quatro arquétipos e suas assinaturas estruturais (todas as observações, sem a leitura) diferem duas a duas. | `cx_f1_same_structure`, `cx_f1_collapsed_quadrant` |
| F2 | `sector_as_definition` | Se a classificação depende somente do setor ou da lista de domínios, o modelo falhou. | Campos de setor/indústria são proibidos; a mesma coleção de domínios lê os quatro arquétipos; trocar a coleção de domínios não muda observação nem veredito; só a lista de domínios é `inconclusive`. | `cx_f2_sector_label` |
| F3 | `sharing_as_control` | Se compartilhar mensagem/dado é interpretado como controle ou ownership, o modelo falhou. | Nenhuma afirmação de autoridade tem como base troca de informação, serviço compartilhado, contrato, afiliação ou dependência; acrescentar compartilhamento não muda as observações de autoridade. | `cx_f3_data_as_control`, `cx_f3_message_as_ownership` |
| F4 | `undeclared_integration_mechanism` | Se replicar processos implica integração entre unidades sem declarar o mecanismo, o modelo falhou. | Toda faceta de integração no polo alto de uma configuração tem dependência declarada entre unidades do tipo que a sustenta; num caso, a falta torna o veredito `inconclusive`. | `cx_f4_replication_implies_integration`, `cx_f4_one_sided_record` |
| F5 | `holding_executes_subsidiary` | Se a holding executa automaticamente o processo de toda subsidiária, a separação entre controle e operação falhou. | Quem controla uma entidade não executa (#789 `executes`), não responde operacionalmente e não é provedor de registro ou fluxo para nós sob a entidade controlada. | `cx_f5_holding_runs_unit`, `cx_f5_holding_executes_decision` |

Afirmações de autoridade (`claims`) só aceitam bases de autoridade; troca de informação, serviço compartilhado, contrato, afiliação e dependência são bases de compartilhamento e produzem `sharing_as_control`:

| Afirmação | Base aceita | Regra |
| --- | --- | --- |
| `hierarchy` | `organizational_membership` | A base é a relação de pertencimento de `over` para `holder`. |
| `control` | `control` | A base é a relação de controle de `holder` para `over`. |
| `ownership` | `legal_ownership` | A base é a relação de ownership legal de `holder` para `over`. |
| `decision` | `allocation` | A base é uma alocação #789 em que `holder` é titular e `over` é afetado. |

## 7. Vereditos e critérios de resultado inconclusivo

Nenhuma organização é forçada a um quadrante. Os critérios são aplicados na ordem; o primeiro que se aplica decide o veredito. Num cenário, uma integração sem mecanismo é falha do modelo (F4); num caso, torna o veredito `inconclusive`.

| Veredito | Regra |
| --- | --- |
| `archetype` | Um dos quatro arquétipos do #788: leitura da avaliação principal, sem critério aplicável. |
| `hybrid` | Polos mistos ou leitura dependente da visão: a organização não tem quadrante único e não é forçada a um. |
| `inconclusive` | Faltam unidades, avaliação, uma dimensão ou o mecanismo que sustenta a integração: nenhuma leitura é afirmada. |

| Ordem | Critério | Veredito | Quando | Referências |
| --- | --- | --- | --- | --- |
| 1 | `single_unit` | `inconclusive` | Menos de duas unidades internas avaliáveis vinculadas a componentes; integração e padronização são entre unidades. | `790:uncovered:UC1`, `790:uncovered:UC2` |
| 2 | `no_assessment` | `inconclusive` | Há unidades e domínios, mas nenhuma avaliação de integração e padronização: setor e lista de domínios não classificam. | `790:uncovered:UC4` |
| 3 | `view_dependent` | `hybrid` | Avaliações das mesmas unidades e escopo em visões diferentes leem arquétipos diferentes; nenhuma visão é privilegiada. | `790:hybrid:HY2` |
| 4 | `undetermined_dimension` | `inconclusive` | Uma dimensão sem faceta avaliada: o leitor do #788 devolve `undetermined`. | `790:hybrid:HY5` |
| 5 | `mixed_poles` | `hybrid` | Facetas da mesma dimensão em polos diferentes: o leitor do #788 devolve `hybrid`. | `790:hybrid:HY1` |
| 6 | `uncorroborated_integration` | `inconclusive` | Faceta de integração no polo alto sem dependência declarada entre unidades do tipo que a sustenta (`integration_mechanisms`). | `790:anchor:anchor_replication` |

## 8. Casos negativos, híbridos e não classificáveis

Os casos negativos parecem um arquétipo por um traço superficial (plataforma, reuniões, forma jurídica, contrato) e são lidos em outro; os híbridos e não classificáveis exercitam cada critério.

| Caso | Tipo | Descrição | Parece | Veredito esperado | Critério | Por quê | Referências |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `n1_nominal_lookalike` | `negative` | Mesmo ERP, templates e glossário sem execução comum | `unification` | `diversification` | — | Parece Unification (mesma plataforma, template e glossário comuns, relatórios), mas nenhum artefato publicado prova padronização efetiva nem integração: lê Diversification. | `788:observable:same_platform`, `788:observable:common_template` |
| `n2_meetings_lookalike` | `negative` | Reuniões frequentes com processo replicado | `coordination` | `replication` | — | Parece Coordination (reuniões semanais e troca de relatórios), mas comunicação não é integração e o processo é o mesmo: lê Replication. | `788:observable:communication_frequency`, `790:boundary:CX2` |
| `n3_legal_group_lookalike` | `negative` | Grupo societário com operação integrada e uniforme | `diversification` | `unification` | — | Parece Diversification (holding com subsidiárias controladas), mas as unidades usam o mesmo registro, o mesmo fluxo e o mesmo processo: forma jurídica não decide o quadrante; lê Unification. | `787:relation_type:control`, `790:boundary:DX1` |
| `n4_franchise_lookalike` | `negative` | Contrato de franquia com manual de marca só publicado | `replication` | `diversification` | — | Parece Replication (contrato de franquia), mas o manual é só publicado e a execução não é conferida: contrato não é padronização; lê Diversification. | `787:relation_type:contract`, `790:boundary:RX2` |
| `h1_process_common_technology_divergent` | `hybrid` | Processo comum com tecnologia divergente | — | `hybrid` | `mixed_poles` | Integração alta com mecanismos declarados, processo uniforme e tecnologia própria de cada unidade: polos mistos na padronização; o caso não é forçado a Unification nem a Coordination. | `790:falsifier:CF2`, `790:hybrid:HY1` |
| `h2_view_dependent` | `hybrid` | Leitura que depende da visão (matricial) | — | `hybrid` | `view_dependent` | As mesmas unidades e escopo leem Unification na visão operacional e Coordination na visão funcional; nenhuma visão é privilegiada, então o resultado é híbrido. | `790:hybrid:HY2`, `788:example:matrix_views` |
| `x1_single_unit` | `unclassifiable` | Organização de uma unidade | — | `inconclusive` | `single_unit` | Integração e padronização são relações entre unidades; com uma unidade avaliável não há quadrante. | `790:uncovered:UC1`, `790:uncovered:UC2` |
| `x2_domain_list_only` | `unclassifiable` | Só a lista de domínios | — | `inconclusive` | `no_assessment` | Duas unidades vinculadas aos mesmos domínios, sem avaliação de integração ou padronização: a lista de domínios não classifica. | `790:uncovered:UC4` |
| `x3_standardization_unassessed` | `unclassifiable` | Padronização não avaliada | — | `inconclusive` | `undetermined_dimension` | Integração alta com mecanismos declarados e nenhuma faceta de padronização avaliada: a leitura é `undetermined`, não Unification nem Coordination. | `790:hybrid:HY5` |
| `x4_integration_without_mechanism` | `unclassifiable` | Integração afirmada sem mecanismo | — | `inconclusive` | `uncorroborated_integration` | O processo é replicado e o modelador afirma registro reconciliado entre as unidades, mas não declara dependência: integração sem mecanismo não sustenta o polo alto. | `790:anchor:anchor_replication` |

## 9. Invariantes e contraexemplos

Contraexemplos aplicam mutações (`set`, `remove`, `append` e `copy`) a uma cópia dos cenários e violam exatamente um invariante.

| Código | Invariante |
| --- | --- |
| `duplicate_id` | Ids de cenários, configurações, casos, linhas da matriz, falsificadores e critérios são únicos; ids de dependências, afirmações e ausências de integração são únicos em cada configuração ou caso. |
| `invalid_reference_model` | Estrutura, avaliações, autonomia, domínios e direitos de decisão de toda configuração e caso validam pelos validadores do #787, #788 e #789 (via o validador do #791–#794). |
| `unresolved_ref` | Toda referência resolve pela gramática do #791–#794 (`787:`, `788:`, `789:`, `matrix:`, `790:`, `local:`) e todo nó citado em dependência, afirmação ou ausência de integração existe. |
| `dependency_basis_mismatch` | Cada dependência tem a base que seu tipo exige (validador do #791–#794). |
| `claim_basis_mismatch` | Uma afirmação de autoridade com base de autoridade usa o tipo de base do seu `kind` e liga exatamente `holder` e `over`. |
| `uncontrolled_variation` | As quatro configurações de um cenário repetem as unidades, seus nós, os vínculos, os domínios (a coleção do cenário) e o escopo de processo da avaliação principal. |
| `indistinct_pair` | F1: cada cenário cobre os quatro arquétipos e as assinaturas estruturais diferem duas a duas. |
| `sector_as_definition` | F2: nenhum cenário, configuração ou caso declara setor ou indústria. |
| `sharing_as_control` | F3: nenhuma afirmação de controle, ownership, hierarquia ou decisão tem base de compartilhamento. |
| `undeclared_integration_mechanism` | F4: toda faceta de integração no polo alto de uma configuração tem mecanismo declarado entre unidades. |
| `holding_executes_subsidiary` | F5: quem controla uma entidade não executa nem responde pela operação dos nós sob ela. |

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `cx_duplicate_case` | `duplicate_id` | Dois casos com o mesmo id. |
| `cx_invalid_relation_date` | `invalid_reference_model` | Relação com data inválida num caso: o validador do #787 rejeita a estrutura. |
| `cx_unresolved_basis` | `unresolved_ref` | Dependência com base que não existe. |
| `cx_dependency_basis` | `dependency_basis_mismatch` | Registro compartilhado com base numa relação de pertencimento em vez da avaliação. |
| `cx_claim_wrong_target` | `claim_basis_mismatch` | Afirmação de controle sobre a subsidiária A apoiada no controle da subsidiária B. |
| `cx_domain_drift` | `uncontrolled_variation` | Uma configuração troca o domínio de um componente: o cenário deixa de ser controlado. |
| `cx_duplicate_dependency` | `duplicate_id` | Duas dependências com o mesmo id num caso. |
| `cx_unresolved_criterion_ref` | `unresolved_ref` | Critério de inconclusividade cita um caso não coberto do #790 que não existe. |
| `cx_unresolved_claim` | `unresolved_ref` | Afirmação de autoridade com base inexistente. |
| `cx_claim_wrong_kind` | `claim_basis_mismatch` | Afirmação de hierarquia apoiada numa relação de controle. |
| `cx_claim_not_holder` | `claim_basis_mismatch` | Afirmação de decisão atribuída a quem não é titular da alocação. |
| `cx_unit_relabelled` | `uncontrolled_variation` | Uma configuração renomeia uma unidade: o nó da unidade deixa de ser constante. |
| `cx_f1_same_structure` | `indistinct_pair` | F1: a configuração Coordination recebe a estrutura, as dependências e as afirmações da Unification e só mantém o rótulo: dois arquétipos com a mesma estrutura. |
| `cx_f1_collapsed_quadrant` | `indistinct_pair` | F1: a configuração Coordination é substituída por uma cópia da Unification: o cenário perde um quadrante. |
| `cx_f2_sector_label` | `sector_as_definition` | F2: a configuração declara o setor como definição. |
| `cx_f3_data_as_control` | `sharing_as_control` | F3: a unidade que mantém o cadastro comum passa a ser declarada controladora da outra, com base no registro compartilhado. |
| `cx_f3_message_as_ownership` | `sharing_as_control` | F3: o relatório enviado à holding é lido como ownership da unidade. |
| `cx_f4_replication_implies_integration` | `undeclared_integration_mechanism` | F4: na Replication, o registro passa a ser declarado reconciliado entre unidades só porque o processo é o mesmo, sem dependência declarada. |
| `cx_f4_one_sided_record` | `undeclared_integration_mechanism` | F4: na Replication, o registro reconciliado é sustentado só por uma dependência de uma unidade com a rede: nenhum mecanismo liga as unidades entre si. |
| `cx_f5_holding_runs_unit` | `holding_executes_subsidiary` | F5: a holding passa a responder pela operação da unidade da subsidiária. |
| `cx_f5_holding_executes_decision` | `holding_executes_subsidiary` | F5: a holding passa a executar a decisão de capital no lugar das subsidiárias, com serviço declarado para a subsidiária (aceito pelo #789, rejeitado pelo F5). |

## 10. Lacunas

| ID | Lacuna |
| --- | --- |
| FG01 | Os cenários são sintéticos e validados só pelos validadores de referência: nenhuma configuração é executável e nenhum comportamento entre unidades #787 é `demonstrated`. |
| FG02 | A assinatura estrutural observa decisões de padrão (`product_process_standards`) e de capacidade (`capacity_allocation`); outras classes do #789 não entram na discriminação. |
| FG03 | Autonomia varia entre as configurações mas não discrimina arquétipos (#790 HY4); diferenças de autonomia dentro de um quadrante não são testadas aqui. |
| FG04 | Diferenças de `authority_basis` e `contract_scope` entre Replication e Diversification são escolhas destes cenários (holding com subsidiárias), não propriedade do quadrante; uma Diversification de entidade única só se separaria pela padronização. |
| FG05 | Transições no tempo (#790 HY3), ecossistemas, joint ventures e organizações terceirizadas (#790 UC2–UC4) só entram como critérios citados, sem cenário próprio. |

## 11. Política de atualização

- **`scenarios_versioning`:** SemVer em `scenarios_version`: MAJOR muda observação esperada, veredito, linha da matriz ou remove falsificador; MINOR adiciona cenário, caso, critério ou observação; PATCH corrige texto.
- **`expectations`:** Observações esperadas, `differs_in` e vereditos só mudam com nova versão MAJOR e justificativa; nunca para fazer o teste passar.
- **`pins`:** Cada pino repete a versão do documento citado; mudança MAJOR de #787, #788, #789, #790 ou #791–#794 exige revisar estes cenários na mesma entrega.
- **`runtime`:** Estes cenários não alteram runtime nem a matriz canônica; transformá-los em `OrganizationDefinition` ou admissão exige ADR própria.
