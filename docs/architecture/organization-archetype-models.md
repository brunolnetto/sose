# Modelos de referência dos arquétipos organizacionais (#791–#794)

- **Status:** modelos de referência (reference modeling); **não** são PRD, TRD nem ADR, não são API de runtime, não geram `OrganizationDefinition`, não são admissão e não editam a matriz canônica (#783/#797).
- **Versão dos modelos:** `1.0.0` (machine-readable: [`organization-archetype-models.v1.json`](organization-archetype-models.v1.json)).
- **Documentos fixados:** `organization-structure-model.v1.json` `1.0.0`, `organization-operating-model.v1.json` `1.0.0`, `organization-decision-rights-model.v1.json` `1.0.0`, `organization-framework-crosswalk.v1.json` `1.0.0`, `canonical-domain-organization-matrix.v1.json` `1`, `organization-anchor-archetypes.v1.json` `1.0.0`.
- **Rastreamento:** #791–#794 → #782 → #779. Depende de #786, #787, #788, #789 e #790 ([arquétipos âncora](organization-anchor-archetypes.md)). Relacionadas: #795 ([cenários comparativos de falsificação](organization-archetype-falsification.md)), #783/#797 (catálogo e matriz).
- **Verificação:** `tests/unit/sose/examples/test_organization_archetype_models.py` valida cada modelo com os validadores do #787, #788 e #789, resolve toda referência, confere o modelo com a ficha âncora do #790 (quadrante e polos definidores), confere domínios, evidências `caminho::símbolo`, acoplamento entre unidades, raios de impacto, decisões, contratos e distinções, e aplica um contraexemplo por invariante. `tests/unit/sose/examples/test_organization_archetype_models_docs.py` renderiza cada tabela e diagrama destes documentos a partir da JSON.

## 1. Modelos

Um modelo por quadrante MIT CISR, cada um sobre a ficha âncora correspondente do #790. As fichas definem o quadrante por facetas e polos; os modelos dão a estrutura operacional concreta (unidades, relações, owners, decisões, fronteiras, contratos, cenários de falha) e são conferidos contra elas.

| Issue | Modelo | Quadrante | Âncora | Caso candidato | Documento |
| --- | --- | --- | --- | --- | --- |
| #791 | `model_unification` | `unification` | `anchor_unification` | `candidato_parcial` | [organization-archetype-unification.md](organization-archetype-unification.md) |
| #792 | `model_coordination` | `coordination` | `anchor_coordination` | `condicional` | [organization-archetype-coordination.md](organization-archetype-coordination.md) |
| #793 | `model_replication` | `replication` | `anchor_replication` | `condicional` | [organization-archetype-replication.md](organization-archetype-replication.md) |
| #794 | `model_diversification` | `diversification` | `anchor_diversification` | `condicional` | [organization-archetype-diversification.md](organization-archetype-diversification.md) |

## 2. Status de evidência

| Status | Regra |
| --- | --- |
| `demonstrated` | Comportamento executável observado: cita `caminho::símbolo` existente com pelo menos um teste e declara o escopo em que vale (nunca maior que o do teste). |
| `modeled` | Existe só neste modelo de referência sintético, validado pelos validadores do #787/#788/#789; nenhuma evidência de runtime. |
| `desired` | Propriedade que uma organização SOSE real precisaria ter; sem evidência, com o documento que registra o bloqueio. |

| Modelo | `demonstrated` | `modeled` | `desired` |
| --- | --- | --- | --- |
| `model_unification` | 6 | 6 | 3 |
| `model_coordination` | 2 | 8 | 1 |
| `model_replication` | 2 | 6 | 1 |
| `model_diversification` | 1 | 5 | 1 |

Nenhum item `demonstrated` vale entre unidades #787: cada um declara o escopo do teste que o sustenta (componentes de domínio de um owner, organizações SOSE autônomas ou instâncias de fixture). O Trading Company continua `candidato_parcial` (#790).

## 3. Dependências operacionais e propagação de falha

| Tipo de dependência | Regra |
| --- | --- |
| `shared_record` | O dependente lê/escreve um registro mantido pelo provedor. |
| `end_to_end_flow` | O dependente só conclui seu caso com o resultado do provedor. |
| `shared_service` | O provedor executa parte do processo do dependente por relação de serviço compartilhado. |
| `joint_decision` | A decisão do dependente exige acordo com o provedor (alocação conjunta). |

O raio de impacto de uma origem é o fecho dos seus dependentes. A integração alta (Unification, Coordination) aparece como propagação de falha de uma unidade avaliada a outra; a integração baixa (Replication, Diversification) não tem essa propagação — falhas de modo comum de um provedor compartilhado (plataforma, tesouraria) atingem várias unidades sem que uma unidade dependa da outra.

## 4. Invariantes e contraexemplos

Cada código é produzido pelo validador. Contraexemplos aplicam mutações (`set`, `remove`, `append`) a uma cópia dos modelos e violam exatamente um invariante.

| Código | Invariante |
| --- | --- |
| `duplicate_id` | Ids de modelos são únicos e há exatamente um modelo por issue (#791–#794); ids de perfil, fronteiras, dependências, capacidades, decisões, contratos, ausências de integração, cenários e distinções são únicos no modelo. |
| `unresolved_ref` | Toda referência `<modelo>:<grupo>:<id>` resolve: termos do #787, #788, #789 e da matriz pela gramática do #790, itens da seleção do #790 (`790:`) e registros do próprio modelo (`local:`); todo campo de nó cita um nó da estrutura. |
| `invalid_reference_model` | Estrutura, avaliação, autonomia, domínios de componente e direitos de decisão do modelo validam sem violação pelos validadores do #787, #788 e #789. |
| `anchor_mismatch` | A âncora do modelo é a ficha do #790 do quadrante da issue, e o quadrante declarado é o da ficha. |
| `anchor_pole_mismatch` | O leitor do #788 deriva o quadrante da ficha a partir da avaliação principal, e cada faceta definidora da ficha é observada no polo da ficha. |
| `unknown_domain` | Todo domínio citado (capacidades e componentes vinculados) existe na matriz canônica e no catálogo executável `builtin_catalog`. |
| `capability_owner_mismatch` | O owner de cada capacidade é um nó vinculado a um componente do domínio da capacidade. |
| `evidence_status_mismatch` | Status é `demonstrated`, `modeled` ou `desired`; `demonstrated` declara escopo e não tem bloqueio; `modeled` e `desired` não citam evidência; só `desired` (e sempre) cita bloqueio. |
| `unresolved_evidence` | Toda evidência `caminho::símbolo` de um item `demonstrated` aponta para um arquivo que define o símbolo; todo bloqueio aponta para um documento existente. |
| `demonstrated_without_test` | Todo item `demonstrated` cita pelo menos um teste executável. |
| `trading_company_overclaim` | O caso Trading Company mantém o veredito do #790; nenhum item demonstrado cita propriedade apenas desejada (TW); item demonstrado com evidência dos fluxos do Trading Company cita o item TD correspondente e tem exatamente o seu escopo. |
| `dependency_basis_mismatch` | Cada dependência operacional tem base coerente com o tipo: serviço compartilhado cita a relação `shared_service_provision` do provedor ao dependente; decisão conjunta cita alocação `joint` com as duas partes; registro e fluxo comuns citam a avaliação principal com a faceta no polo alto e o dependente entre as unidades. |
| `coupling_pole_mismatch` | Há propagação de falha de uma unidade avaliada a outra se e somente se o quadrante tem integração alta; unidades declaradas sem integração não propagam falha entre si. |
| `blast_radius_mismatch` | O raio de impacto de cada cenário é o fecho dos dependentes da origem pelas dependências declaradas. |
| `restructuring_mismatch` | Numa reestruturação, os registros alterados são exatamente os que citam nós removidos e nós remanescentes, e nenhum deles é decisão, política ou regra de uma unidade declarada não afetada. |
| `decision_mode_mismatch` | A categoria de cada exemplo de decisão é compatível com o modo da alocação (uniforme e grupo: central; delegada: delegated; local e subsidiária: local; coordenada: joint ou central). |
| `contract_basis_mismatch` | As partes de cada contrato são as pontas da relação que o sustenta ou participantes da alocação, política ou provedor citado. |
| `distinction_mismatch` | Cada distinção cita uma faceta de integração ou padronização cujo polo difere entre os dois quadrantes, com os polos que o #788 atribui a cada um. |
| `nominal_autonomy` | Quando a issue exige autonomia real, cada unidade avaliada tem autonomia `self_directed` em decisão ou execução e uma alocação local própria sem política-mãe. |
| `acceptance_gap` | O campo `requires` repete os critérios da issue, e o modelo os cobre: categorias de decisão, tipos de cenário, temas de contrato, vizinhos distinguidos, exemplos de ausência de integração e de incompatibilidade quando exigidos. |
| `boundary_overlap` | Cada nó aparece em no máximo uma fronteira do diagrama. |
| `sector_as_definition` | Nenhum modelo declara setor ou indústria, e o caso candidato é sempre condicional. |

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `broken_local_reference` | `unresolved_ref` | A capacidade UC6 cita uma alocação que o modelo não declara. |
| `broken_model_reference` | `unresolved_ref` | O perfil UP2 cita o modo `centralized`, que o #789 não define. |
| `invalid_control_mode` | `invalid_reference_model` | Controle societário com modo `majority`, fora do vocabulário do #787. |
| `anchor_for_other_quadrant` | `anchor_mismatch` | O modelo de Unification aponta para a ficha de Replication. |
| `unification_process_nominal` | `anchor_pole_mismatch` | Unification com processo só publicado (polo baixo): o #788 lê híbrido, contra a ficha. |
| `replication_with_shared_master_record` | `anchor_pole_mismatch` | Replication com cadastro único (dados no polo alto), contra o polo baixo da ficha. |
| `domain_outside_catalog` | `unknown_domain` | Capacidade no domínio `retail`, que não existe na matriz nem no catálogo. |
| `owner_without_component` | `capability_owner_mismatch` | Compras atribuídas ao varejo, que não tem componente P2P vinculado. |
| `modeled_with_evidence` | `evidence_status_mismatch` | Capacidade só modelada cita um teste como evidência. |
| `false_demonstrated_missing_test` | `unresolved_evidence` | Recurso físico compartilhado dado como demonstrado por um teste que não existe. |
| `demonstrated_by_code_only` | `demonstrated_without_test` | Consolidação dada como demonstrada só pelo código, sem teste. |
| `trading_desired_as_demonstrated` | `trading_company_overclaim` | Captura de pedido demonstrada também alega TW1 (mesmo processo em duas unidades), que é só desejado. |
| `trading_scope_widened` | `trading_company_overclaim` | A separação do Trading Company é dada como demonstrada entre unidades #787. |
| `trading_company_promoted` | `trading_company_overclaim` | O Trading Company é aceito como prova da organização inteira. |
| `flow_dependency_on_service_relation` | `dependency_basis_mismatch` | Dependência de fluxo apoiada numa relação de serviço compartilhado. |
| `coupled_units_declared_independent` | `coupling_pole_mismatch` | As plantas acopladas pelo fluxo Norte → Sul são declaradas sem integração. |
| `blast_radius_understated` | `blast_radius_mismatch` | A queda dos serviços compartilhados é declarada como afetando só o varejo. |
| `restructuring_hides_contract` | `restructuring_mismatch` | A venda do varejo omite o contrato intragrupo que precisa mudar. |
| `local_decision_as_uniform` | `decision_mode_mismatch` | Escala de turnos local apresentada como decisão uniforme. |
| `report_contract_wrong_parties` | `contract_basis_mismatch` | Contrato de relatório cita o hotel próprio sobre a relação do franqueado. |
| `distinction_with_card_pole_inverted` | `distinction_mismatch` | Unification declarada com dados no polo baixo frente a Replication. |
| `bounded_autonomy_only` | `nominal_autonomy` | A Planta Norte só decide e executa dentro de limites: autonomia nominal. |
| `policy_conflict_scenario_missing` | `acceptance_gap` | O modelo de Unification omite o cenário de conflito de política exigido pelo #791. |
| `required_contract_topics_weakened` | `acceptance_gap` | O #793 passa a exigir só o contrato de marca. |
| `node_in_two_boundaries` | `boundary_overlap` | A companhia aparece também na fronteira das partes externas. |
| `sector_declared` | `sector_as_definition` | O modelo de Replication declara o setor hoteleiro como definição. |
| `duplicate_decision_id` | `duplicate_id` | Dois exemplos de decisão com o mesmo id. |

## 5. Lacunas

| ID | Lacuna |
| --- | --- |
| MG01 | Nenhum modelo é executável: as unidades #787 não estão vinculadas a componentes em runtime (todos `unbound_template` na matriz); toda propriedade entre unidades é `modeled` ou `desired`. |
| MG02 | As evidências `demonstrated` valem só no escopo declarado (componentes de domínio de um owner, organizações SOSE autônomas, instâncias de fixture), nunca entre unidades #787. |
| MG03 | Nenhuma fonte primária foi consultada (sem rede): a única âncora externa continua XA02 do crosswalk, com metadados não verificados. |
| MG04 | Cenários comparativos com a mesma coleção de domínios em quadrantes diferentes ficam para o #795; a reconciliação da matriz para o #783/#797. |
| MG05 | O raio de impacto considera só dependências operacionais declaradas; propagação por pessoas, mercado ou reputação está fora do modelo. |

## 6. Política de versão

- **`models_versioning`:** SemVer em `models_version`: MAJOR troca o quadrante de um modelo ou remove invariante; MINOR adiciona registro, cenário, contrato ou capacidade; PATCH corrige texto.
- **`pins`:** Cada pino repete a versão do documento citado; mudança MAJOR de #787, #788, #789, do crosswalk ou da seleção #790 exige revisar estes modelos na mesma entrega.
- **`evidence`:** Promover um item a `demonstrated` exige teste executável e escopo não maior que o do teste; o Trading Company só sobe com o #790.
- **`runtime`:** Estes modelos não alteram contratos de runtime; transformá-los em `OrganizationDefinition` ou admissão exige ADR própria.

## Referências externas

Sem acesso à rede nesta entrega; nenhuma fonte primária foi consultada, e as referências abaixo são **bibliográficas e não verificadas**.

- **`mit_cisr_operating_models_2005`** (registro #785, via `XA02` do crosswalk #786): MIT CISR, *Forget Strategy: Focus IT on Your Operating Model*, 2005. Usada só pelo nome do quadrante e pelos eixos integração × padronização. **Metadados não verificados na fonte primária.**
- **Ross, J. W.; Weill, P.; Robertson, D. C.** *Enterprise Architecture as Strategy: Creating a Foundation for Business Execution*. Boston: Harvard Business School Press, 2006. Contexto bibliográfico dos quatro operating models; **não verificada e não registrada no #785** (lacuna AG02 do #790). Nenhum registro, polo, decisão ou cenário deste modelo depende dela.
