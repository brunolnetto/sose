# Dimensões de operating model: integração, padronização e autonomia (#788)

- **Status:** modelo de referência e vocabulário (research / operating-model semantics); **não** é PRD, TRD nem ADR, não é API de runtime, não amplia `OrganizationDefinition` e não produz score.
- **Versão do modelo:** `1.0.0` (machine-readable: [`organization-operating-model.v1.json`](organization-operating-model.v1.json)).
- **Modelo estrutural fixado:** [`organization-structure-model.v1.json`](organization-structure-model.v1.json) `1.0.0` (#787).
- **Rastreamento:** #788 → #781 → #779. Depende de #787 ([modelo estrutural](organization-structure-model.md)) e #786 (crosswalk entre frameworks, aberto; ver lacuna D02). Usa o [registro de frameworks](organization-reference-frameworks.md) (#785) e a [auditoria de ativos](organization-assets-baseline-audit.md) (#784, lacuna L2). Relacionadas: #789 (direitos de decisão), #783 (catálogo e reconciliação), #782 (arquétipos).
- **Verificação:** `tests/unit/sose/examples/test_organization_operating_model.py` contém o validador: a estrutura de cada exemplo é validada pelo validador do #787, todo exemplo valida sem violação e produz as leituras de arquétipo que declara, e todo contraexemplo produz exatamente a violação que declara. `tests/unit/sose/examples/test_organization_operating_model_docs.py` confere o vínculo com o #787 e com o registro #785, resolve cada contrato SOSE citado contra o código e compara as tabelas deste documento com a JSON.
- **Impacto documental:** nenhum contrato, ADR ou runtime muda; o modelo #787 não é editado.

## 1. Escopo, proveniência e limites

O modelo trata integração, padronização e autonomia como **propriedades** de conjuntos de unidades do modelo #787, avaliadas por faceta, escopo de processo, visão e intervalo de tempo, e não como classe da organização inteira. Os quatro arquétipos são pontos de referência para ler essas propriedades, não classes exaustivas nem obrigatórias.

- **Fonte externa.** A única fonte citada é `mit_cisr_operating_models_2005` do registro #785 (versão `1.1.0`), com `claim_gate` `citavel_com_ressalva` e edição, data e URL em estado `verificado_na_fonte_primaria` (conferidos em 2026-12-18 no registro do DSpace do MIT). Dela se usam só nomes dos eixos integração e padronização e nomes dos quatro operating models como arquétipos de referência, como o registro permite. Não se usa para: facetas, escalas, polos, observáveis ou limiares; autonomia; direitos de decisão.
- **Definições autorais.** Dimensões, facetas, escalas, polos, observáveis e regras têm `provenance: sose_hipotese` (§7.1): são hipóteses de modelagem SOSE, não citações, e não há limiar empírico calibrado (lacuna D03).
- **Sem score.** Escalas são ordinais e categóricas com interpretação por nível; não há soma, peso, média nem nível agregado por dimensão.
- **Fora de escopo:** direitos de decisão, accountability e autoridade de política (#789); vínculo a `OrganizationDefinition` reais e catálogo de arquétipos (#783, #782); integração com partes externas (lacuna D06).

## 2. Vínculo com o modelo estrutural #787

Unidades, contêineres e nós de referência são nós do #787; visões são as do #787; cada exemplo embute uma estrutura válida pelo validador do #787. Este modelo não define kind, relação nem visão.

- **Unidades avaliáveis** (`assessable_kinds`): `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation`. Organização, grupo, região, arranjos e parte externa não são comparados: são perímetros, agrupamentos ou externos.
- **Nós de referência de autonomia** (`autonomy_reference_kinds`): `organization`, `organizational_group`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`.
- **Visões:** cada avaliação usa uma visão do #787 (`legal`, `operational`, `functional`, `geographic`) e um contêiner nessa visão (R05).
- **Por que arquivo próprio, e não MINOR do #787.** As dimensões são avaliações sobre uma estrutura, com ciclo de versão próprio (hipóteses que mudam com o #786 e o #782), e não termos, relações ou visões novos. Um arquivo próprio mantém o #787 e seus testes intactos, e o pino `structure_model.model_version` torna explícita a versão do #787 usada (política na §12).

## 3. Dimensões e facetas

| Dimensão | Rótulo | Escala | Facetas | Definição | Não confundir com |
| --- | --- | --- | --- | --- | --- |
| `integration` | Integração de processos | `integration_scale` | `shared_data`, `causal_dependency`, `decision_coordination`, `end_to_end_flow` | Grau em que a execução de um processo em uma unidade do escopo depende de dados, resultados ou decisões de outra unidade do mesmo escopo, ou opera sobre o mesmo registro, fluxo ou decisão. | Frequência de comunicação, existência de relatórios ou troca de informação sem dependência de execução; ownership, controle ou delegação (#787). |
| `standardization` | Padronização de processos | `standardization_scale` | `process`, `data`, `policy`, `technology`, `controls` | Grau em que a execução nas unidades do escopo segue observavelmente um mesmo padrão de processo, dado, política, tecnologia ou controle. | Template, política escrita, glossário ou plataforma comuns sem evidência de que a execução os segue. |
| `autonomy` | Autonomia local | `autonomy_scale` | `execution`, `decision`, `configuration` | Grau em que uma unidade define por si como executa, decide ou configura um processo, relativo a um nó de referência declarado (`relative_to`). Cada faceta é avaliada separadamente e nunca é derivada de integração, padronização ou arquétipo. | Direito de decisão formal, accountability ou autoridade de política (#789); baixa padronização ou baixa integração. |

### 3.1 Facetas

| Faceta | Dimensão | Rótulo | Definição | Não conta como evidência |
| --- | --- | --- | --- | --- |
| `shared_data` | `integration` | Compartilhamento de dados | As unidades usam o mesmo dado de referência ou transacional para executar o processo do escopo. | Relatório enviado depois da execução; cópia local sem dependência. |
| `causal_dependency` | `integration` | Dependência causal | A execução numa unidade consome um resultado produzido por outra (handoff) e não prossegue sem ele. | Ordem cronológica sem consumo de resultado; aviso informativo. |
| `decision_coordination` | `integration` | Coordenação de decisões | Uma decisão de uma unidade condiciona, por regra explícita, a decisão de outra, ou uma única decisão cobre o escopo. | Reuniões ou mensagens frequentes sem regra que condicione decisões. Quem detém o direito de decidir é do #789. |
| `end_to_end_flow` | `integration` | Fluxo end-to-end | Um mesmo caso de negócio atravessa as unidades como um único fluxo rastreável. | Fluxos locais independentes que tratam o mesmo tipo de caso. |
| `process` | `standardization` | Processo | Sequência de atividades e regras de execução. | Fluxograma ou template publicado sem verificação de execução. |
| `data` | `standardization` | Dados | Definição, formato e semântica dos registros usados no processo. | Glossário declarado sem conferência dos registros. |
| `policy` | `standardization` | Políticas | Regras de negócio e critérios aplicados nas decisões do processo. | Política escrita ou referência de configuração sem evidência de aplicação. |
| `technology` | `standardization` | Tecnologia | Plataforma, aplicação e configuração usadas para executar o processo. | Mesmo produto adquirido com configurações divergentes. |
| `controls` | `standardization` | Controles internos | Verificações, aprovações e trilhas de auditoria aplicadas ao processo (não é a relação `control` do #787). | Matriz de controles publicada sem teste de operação. |
| `execution` | `autonomy` | Autonomia de execução | A unidade escolhe sequência, ritmo e recursos com que executa o processo do escopo. | Escolha de quem decide o que fazer (é `decision`) ou de como o processo é definido (é `configuration`). |
| `decision` | `autonomy` | Autonomia de decisão | A unidade toma as decisões de negócio do escopo (o quê, quanto, para quem) sem aprovação do nó de referência. | Direito formal de decisão, delegação ou veto: registrados pelo #789, não aqui. |
| `configuration` | `autonomy` | Autonomia de configuração | A unidade altera parâmetros ou a própria definição do processo, regra ou sistema que executa. | Escolher o ritmo de execução de um processo cuja definição ela não pode alterar (é `execution`). |

## 4. Escalas categóricas

O nível de posto 0 é a leitura conservadora e não exige observável; todo nível acima exige pelo menos um observável que o alcance (§5).

### 4.1 `integration_scale`

| Nível | Posto | Interpretação |
| --- | --- | --- |
| `none` | 0 | Nenhuma unidade do escopo usa dado, resultado ou decisão de outra para executar o processo. |
| `informational` | 1 | Informação circula entre as unidades (relatórios, mensagens, reuniões), mas a execução de cada uma prossegue sem ela. |
| `dependent` | 2 | A execução ou decisão de pelo menos uma unidade consome dado, resultado ou decisão de outra; há acoplamento declarado e observável. |
| `unified` | 3 | As unidades operam sobre o mesmo registro, fluxo ou decisão para o escopo, sem cópias locais reconciliadas. |

### 4.2 `standardization_scale`

| Nível | Posto | Interpretação |
| --- | --- | --- |
| `none` | 0 | Cada unidade define seu próprio padrão para a faceta. |
| `nominal` | 1 | Existe artefato comum (template, política escrita, glossário, plataforma adquirida), sem evidência de que a execução o segue. |
| `effective_with_variants` | 2 | A execução observada segue um padrão comum, com variantes locais declaradas e nomeadas. |
| `uniform` | 3 | A execução observada segue um padrão comum sem variantes locais. |

### 4.3 `autonomy_scale`

| Nível | Posto | Interpretação |
| --- | --- | --- |
| `prescribed` | 0 | A unidade executa, decide ou configura apenas o que o nó de referência define. |
| `bounded` | 1 | A unidade escolhe dentro de limites definidos pelo nó de referência. |
| `self_directed` | 2 | A unidade define por si, sem limites do nó de referência no escopo. |

## 5. Observáveis e proxies

Cada observável se aplica a facetas declaradas e sustenta no máximo o nível `max_level`. Os limites impedem que comunicação frequente vire integração e que template comum vire padronização efetiva.

| Observável | Facetas | Nível máximo | Proxy | Limite | Contrato SOSE |
| --- | --- | --- | --- | --- | --- |
| `reporting_exchange` | `shared_data`, `decision_coordination` | `informational` | Relação `information_exchange` do #787 ou envio periódico de relatórios entre as unidades. | Não mostra que a execução do destino depende da informação. | — |
| `communication_frequency` | `decision_coordination` | `informational` | Frequência de reuniões, mensagens ou chamadas entre as unidades. | Comunicação frequente não é integração: nenhuma frequência sustenta nível acima de `informational`. | — |
| `replicated_record_reconciliation` | `shared_data` | `dependent` | Cópias locais de um registro sincronizadas ou reconciliadas periodicamente, das quais a execução depende. | Há duas versões do registro; não é registro único. | — |
| `shared_master_record` | `shared_data` | `unified` | As unidades leem e escrevem o mesmo registro de referência (clientes, itens, fornecedores) sem cópia local reconciliada. | Mostra dado compartilhado, não fluxo nem decisão compartilhados. | — |
| `declared_flow_dependency` | `causal_dependency`, `end_to_end_flow` | `dependent` | A execução numa unidade consome um resultado de outra; em SOSE, uma `BoundaryBinding` entre componentes vinculados (binding #787) a unidades distintas. | Handoff entre fluxos locais; não mostra fluxo único nem registro compartilhado. | `src/sose/composition/organization.py::BoundaryBinding` |
| `end_to_end_trace` | `end_to_end_flow` | `unified` | Um mesmo caso de negócio é rastreável de ponta a ponta através das unidades sem recaptura; em SOSE, o mesmo `correlation_id` nos eventos dos componentes vinculados. | Evidência de fluxo, nunca de estrutura: `correlation_id` não cria nó, relação nem binding (MD-12 do #787). | `src/sose/core/events.py::DomainEvent.correlation_id` |
| `joint_planning_rule` | `decision_coordination` | `dependent` | Regra explícita pela qual a decisão de uma unidade condiciona a de outra (por exemplo, alocação de capacidade em ciclo conjunto). | Não diz quem detém o direito de decisão (#789). | — |
| `single_scope_decision` | `decision_coordination` | `unified` | Uma única decisão registrada cobre o escopo de todas as unidades. | Não diz quem detém o direito de decisão (#789). | — |
| `common_template` | `process`, `policy`, `controls` | `nominal` | Template, procedimento, política ou matriz de controles comum publicada para as unidades. | Template comum não é padronização efetiva: nenhum artefato publicado sustenta nível acima de `nominal`. | — |
| `shared_data_definition` | `data` | `nominal` | Glossário ou esquema de dados comum declarado. | Não mostra que os registros das unidades o seguem. | — |
| `same_platform` | `technology` | `nominal` | Mesmo produto ou plataforma adquirido ou implantado nas unidades. | Mesma plataforma com configurações divergentes não é padronização. | — |
| `policy_config_reference` | `policy` | `nominal` | Em SOSE, componentes vinculados às unidades citam a mesma `OperationalConfigReference` de política (mesmo `reference_id` e `reference_version`). | O próprio contrato declara que a referência não atesta que a política está instalada ou válida. | `src/sose/composition/organization.py::OperationalConfigReference` |
| `same_process_definition` | `process` | `uniform` | Em SOSE, componentes vinculados às unidades executam o mesmo `domain` com o mesmo `process_version`. | Vale para a execução simulada SOSE, onde o runtime executa a definição; numa organização real exige `conformance_observation`. | `src/sose/composition/organization.py::ProcessComponent.process_version` |
| `conformance_observation` | `process`, `data`, `policy`, `technology`, `controls` | `uniform` | Verificação registrada de que a execução nas unidades segue o padrão (amostra, auditoria, comparação de traces), com as variantes encontradas. | Vale para o período e o escopo verificados. | — |
| `execution_within_envelope` | `execution` | `bounded` | A unidade escolhe sequência e ritmo dentro de envelope (prazo, janela, nível de serviço) definido pelo nó de referência. | Não mostra escolha fora do envelope. | — |
| `local_execution_choice` | `execution` | `self_directed` | A unidade escolhe sequência, ritmo e recursos sem envelope do nó de referência. | Não diz nada sobre decisão nem configuração. | — |
| `decision_within_limits` | `decision` | `bounded` | Decisões do escopo tomadas na unidade dentro de limites (alçada, faixa de preço, orçamento) do nó de referência. | Não é registro de direito de decisão formal (#789). | — |
| `local_decision_record` | `decision` | `self_directed` | Decisões do escopo tomadas e registradas na unidade sem aprovação nem limite do nó de referência. | Não é registro de direito de decisão formal (#789). | — |
| `local_parameter_change` | `configuration` | `bounded` | A unidade altera parâmetros previstos de um padrão comum (limites, calendários, listas de valores). | Não mostra alteração da definição do processo. | — |
| `local_definition_change` | `configuration` | `self_directed` | A unidade altera a própria definição de processo, regra ou sistema que executa. | Não mostra que a alteração foi aplicada (é `conformance_observation` da padronização). | — |

## 6. Arquétipos de referência e leitura

Os polos são hipótese SOSE (H03), usada só para ler arquétipos; os níveis continuam sendo a informação primária.

| Dimensão | Polo baixo | Polo alto |
| --- | --- | --- |
| `integration` | `none`, `informational` | `dependent`, `unified` |
| `standardization` | `none`, `nominal` | `effective_with_variants`, `uniform` |

Nomes citados de `mit_cisr_operating_models_2005` (metadados não verificados na fonte primária); a combinação de polos de cada nome é leitura SOSE, não definição da fonte.

| Arquétipo | Nome | Integração | Padronização |
| --- | --- | --- | --- |
| `diversification` | Diversification | `low` | `low` |
| `coordination` | Coordination | `high` | `low` |
| `replication` | Replication | `low` | `high` |
| `unification` | Unification | `high` | `high` |

Leituras de uma avaliação (derivadas pelo validador, nunca gravadas no registro):

- **`archetype`:** Todas as facetas avaliadas de integração caem num mesmo polo e todas as de padronização caem num mesmo polo: a leitura é o arquétipo dessa combinação.
- **`hybrid`:** Pelo menos uma das duas dimensões tem facetas em polos diferentes: o escopo não é forçado a um arquétipo.
- **`undetermined`:** Uma das duas dimensões não tem faceta avaliada: não há leitura de arquétipo.

## 7. Hipóteses e regras de composição

### 7.1 Hipóteses SOSE

| ID | Hipótese |
| --- | --- |
| H01 | As facetas de integração (dados, dependência causal, coordenação de decisões, fluxo end-to-end), de padronização (processo, dados, política, tecnologia, controle) e de autonomia (execução, decisão, configuração) são decomposição autoral SOSE; nenhuma fonte do registro #785 as define. |
| H02 | As escalas são ordinais e categóricas: cada nível tem interpretação; níveis não são somados, ponderados nem convertidos em score, e não há nível agregado por dimensão. |
| H03 | A partição de cada escala em polo baixo e polo alto, usada só para a leitura de arquétipo, é hipótese SOSE não calibrada; a fonte citada só fornece os nomes dos eixos e dos quatro modelos. |
| H04 | A leitura de arquétipo exige concordância de polo entre as facetas avaliadas de cada dimensão; discordância é `hybrid`, nunca média. |
| H05 | O nível máximo que cada observável sustenta (`max_level`) é hipótese SOSE; comunicação e artefatos publicados nunca sustentam nível acima de `informational`/`nominal`. |
| H06 | Autonomia é registrada por unidade, faceta e nó de referência, independente de integração, padronização e arquétipo; o mesmo arquétipo admite autonomias diferentes. |

### 7.2 Regras para híbridos, matrizes e tempo

| ID | Tema | Regra |
| --- | --- | --- |
| R01 | unidade de leitura | Toda leitura é de uma avaliação (unidades × visão × contêiner × escopo de processo × intervalo). Não existe leitura da organização inteira: a organização é a coleção de avaliações, sem agregação. |
| R02 | híbridos por processo | As mesmas unidades podem ter avaliações com escopos de processo diferentes e leituras diferentes; facetas em polos diferentes dentro de uma avaliação dão `hybrid`. |
| R03 | organizações matriciais | Cada avaliação declara a visão #787 em que as unidades são agrupadas e o contêiner comum nessa visão; a mesma unidade pode entrar em avaliações de visões diferentes (operacional e funcional) com leituras diferentes, sem visão privilegiada. Autonomia declara o nó de referência, e uma unidade pode ter autonomias diferentes relativas a contêineres de visões diferentes. |
| R04 | mudança no tempo | Mudanças são novas avaliações com intervalos semiabertos sucessivos `[valid_from, valid_to)`; avaliações com a mesma chave não se sobrepõem. Um período de transição com facetas em polos diferentes é `hybrid`, não erro. |
| R05 | pertencimento ao escopo | Em cada instante do intervalo da avaliação, toda unidade avaliada pertence (direta ou transitivamente) ao contêiner na visão declarada, segundo as relações `organizational_membership` vigentes do #787. |
| R06 | autonomia separada | Autonomia nunca é campo de avaliação nem é derivada de arquétipo, integração ou padronização; direitos de decisão e autoridade de política ficam para o #789. |

## 8. Registros tipados e invariantes

### 8.1 Registros

| Registro | Campos obrigatórios | Campos opcionais |
| --- | --- | --- |
| `assessment` | `id`, `units`, `view`, `container`, `process_scope`, `valid_from`, `valid_to`, `integration`, `standardization` | — |
| `facet_value` | `level`, `evidence` | `variants` |
| `evidence` | `observable`, `note` | — |
| `autonomy` | `id`, `unit`, `relative_to`, `facet`, `level`, `process_scope`, `valid_from`, `valid_to`, `evidence` | — |
| `component_domain` | `binding`, `domain` | — |

`integration` e `standardization` de uma avaliação mapeiam faceta → `facet_value`; faceta omitida não foi avaliada. Campos reservados produzem um código próprio em vez de `unknown_field`:

| Campo reservado | Código |
| --- | --- |
| `archetype` | `archetype_asserted` |
| `derived_from` | `derived_value` |
| `autonomy` | `autonomy_not_separate` |
| `decision_right` | `decision_right_out_of_scope` |
| `accountability` | `decision_right_out_of_scope` |
| `policy_authority` | `decision_right_out_of_scope` |
| `authority_source` | `decision_right_out_of_scope` |

### 8.2 Invariantes

Cada código é produzido pelo validador de `tests/unit/sose/examples/test_organization_operating_model.py` e tem pelo menos um contraexemplo na §9.

| Código | Invariante |
| --- | --- |
| `unknown_field` | Cada registro (avaliação, valor de faceta, evidência, autonomia, domínio de componente) só aceita os campos do seu tipo e traz todos os obrigatórios; `variants` só existe em facetas de padronização. |
| `archetype_asserted` | Arquétipo é leitura derivada das facetas, nunca campo declarado: `archetype` em qualquer registro é recusado. |
| `derived_value` | Níveis são avaliados com evidência, nunca derivados: `derived_from` em qualquer registro é recusado (inclusive autonomia derivada de arquétipo). |
| `autonomy_not_separate` | Autonomia é registro próprio: uma avaliação de integração/padronização com campo `autonomy` é recusada. |
| `decision_right_out_of_scope` | Direito de decisão, accountability, autoridade de política e fonte de autoridade são do #789: os campos `decision_right`, `accountability`, `policy_authority` e `authority_source` são recusados. |
| `duplicate_id` | Identificadores de avaliação e de autonomia são únicos no exemplo. |
| `invalid_structure` | A estrutura do exemplo (nós, relações, bindings) é válida pelo validador do modelo #787: as dimensões se ligam a uma estrutura #787 sem redefini-la. |
| `unknown_node` | Unidades, contêiner, unidade e nó de referência citados existem na estrutura #787 do exemplo. |
| `kind_not_allowed` | Unidades avaliadas e unidades de autonomia têm kind em `assessable_kinds`; nós de referência de autonomia têm kind em `autonomy_reference_kinds`. |
| `too_few_units` | Integração e padronização são entre unidades: uma avaliação tem pelo menos duas unidades distintas. |
| `unknown_vocabulary` | Visão, faceta, nível e observável pertencem ao vocabulário fechado (visões do #787; facetas, escalas e observáveis deste modelo). |
| `scope_not_in_view` | Em cada instante do intervalo, toda unidade avaliada pertence ao contêiner na visão declarada (R05). |
| `invalid_interval` | Toda avaliação e toda autonomia têm `valid_from` ISO e `valid_to` nulo ou posterior. |
| `overlapping_record` | Avaliações com as mesmas unidades, visão e escopo de processo, e autonomias com a mesma unidade, nó de referência, faceta e escopo, não se sobrepõem no tempo. |
| `missing_process_scope` | Todo registro declara um escopo de processo não vazio: nenhuma leitura vale implicitamente para a organização inteira (R01). |
| `empty_assessment` | Uma avaliação avalia pelo menos uma faceta de integração ou de padronização. |
| `level_without_observable` | Todo nível acima do mínimo da escala cita pelo menos um observável cujo `max_level` o alcança; comunicação frequente e template comum não sustentam integração nem padronização efetiva. |
| `observable_facet_mismatch` | Cada observável citado se aplica à faceta em que é citado. |
| `variant_mismatch` | `effective_with_variants` exige variantes locais nomeadas; os demais níveis de padronização não têm variantes. |
| `autonomy_self_reference` | Uma unidade não tem autonomia relativa a si mesma. |
| `unknown_domain` | Todo domínio de componente cita um binding da estrutura e um domínio da matriz canônica × domínios × organizações. |

## 9. Exemplos e contraexemplos

Todos sintéticos. As estruturas #787, avaliações e autonomias completas estão na JSON; contraexemplos com `structure_from` reutilizam a estrutura do exemplo citado.

| Exemplo | Avaliações | Autonomias | Leituras | Descrição |
| --- | --- | --- | --- | --- |
| `same_domains_four_quadrants` | 4 | 0 | `a_div` → `diversification`, `a_rep` → `replication`, `a_coo` → `coordination`, `a_uni` → `unification` | Quatro organizações com a mesma coleção de domínios SOSE (order_to_cash e warehouse_fulfillment em duas regiões) e leituras diferentes: o arquétipo depende de como as unidades integram e padronizam, não dos domínios. |
| `hybrid_by_process_scope` | 4 | 2 | `h_purchase` → `unification`, `h_sales` → `diversification`, `h_service` → `hybrid`, `h_logistics` → `undetermined` | As mesmas duas unidades integram e padronizam compras, operam vendas separadamente e têm pós-venda com facetas discordantes. |
| `matrix_views` | 2 | 2 | `m_operational` → `coordination`, `m_functional` → `unification` | Organização matricial: operações agrupadas na visão operacional sob a unidade de negócio e áreas financeiras agrupadas na visão funcional sob a função corporativa, com leituras e autonomias diferentes por visão. |
| `transition_over_time` | 3 | 2 | `t_before` → `diversification`, `t_transition` → `hybrid`, `t_after` → `replication` | Duas unidades passam de processos próprios a um processo comum: antes, transição e depois são avaliações sucessivas, e a autonomia de configuração muda à parte. |
| `same_archetype_different_autonomy` | 2 | 6 | `f_franchisees` → `replication`, `f_owned` → `replication` | Franqueados e lojas próprias seguem o mesmo padrão de loja (mesma leitura), mas franqueados têm mais autonomia de execução, decisão e configuração. |

- **`same_domains_four_quadrants`** demonstra: A mesma coleção de domínios pode ocupar quadrantes diferentes. Template comum e mesma plataforma não são padronização efetiva.
- **`hybrid_by_process_scope`** demonstra: Variação por processo: a organização não tem um único quadrante. Comunicação frequente não é integração. Facetas discordantes dão `hybrid`; dimensão não avaliada dá `undetermined`.
- **`matrix_views`** demonstra: Regras para organizações matriciais: leitura relativa à visão e ao contêiner. Autonomia relativa a nós de referência de visões diferentes.
- **`transition_over_time`** demonstra: Mudança ao longo do tempo por avaliações sucessivas sem sobreposição. Período de transição é `hybrid`.
- **`same_archetype_different_autonomy`** demonstra: Autonomia representada separadamente, não inferida do quadrante. Rede de franquia sem hierarquia societária (#787).

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `assessment_with_organization_id` | `unknown_field` | Avaliação carrega `organization_id` como se a leitura fosse atributo da `OrganizationDefinition`. |
| `integration_facet_with_variants` | `unknown_field` | Faceta de integração com `variants`: variantes locais só existem na padronização. |
| `archetype_declared_on_assessment` | `archetype_asserted` | Avaliação declara o arquétipo em vez de deixá-lo ser lido das facetas. |
| `autonomy_derived_from_archetype` | `derived_value` | Autonomia de decisão derivada mecanicamente do quadrante (`replication` ⇒ baixa autonomia). |
| `autonomy_inside_assessment` | `autonomy_not_separate` | Avaliação de integração/padronização embute a autonomia das unidades. |
| `autonomy_with_decision_right` | `decision_right_out_of_scope` | Registro de autonomia atribui um direito de decisão formal, que é do #789. |
| `duplicate_assessment_id` | `duplicate_id` | Duas avaliações de escopos diferentes com o mesmo id. |
| `structure_violates_787` | `invalid_structure` | A estrutura dá identidade legal a uma unidade operacional, violando o modelo #787; as dimensões não podem se apoiar nela. |
| `assessment_unknown_unit` | `unknown_node` | Avaliação cita uma unidade que não existe na estrutura. |
| `assessment_on_organization_node` | `kind_not_allowed` | Avaliação trata dois perímetros `organization` como unidades comparadas. |
| `autonomy_relative_to_arrangement` | `kind_not_allowed` | Autonomia de um franqueado relativa a um arranjo (`franchise_network`), que não é nó de referência. |
| `single_unit_assessment` | `too_few_units` | Integração e padronização avaliadas para uma unidade só. |
| `frequent_meetings_as_facet` | `unknown_vocabulary` | Avaliação inventa a faceta `frequent_meetings` fora do vocabulário fechado. |
| `matrix_unit_outside_functional_view` | `scope_not_in_view` | Operações avaliadas sob a função financeira na visão funcional, onde não são membros. |
| `assessment_before_membership` | `scope_not_in_view` | Avaliação começa antes de as unidades pertencerem à organização na visão operacional. |
| `assessment_inverted_interval` | `invalid_interval` | Avaliação termina antes de começar. |
| `overlapping_transition` | `overlapping_record` | Avaliação posterior começa antes do fim da transição para o mesmo escopo. |
| `overlapping_autonomy` | `overlapping_record` | Duas autonomias de configuração sobrepostas para a mesma unidade, referência e escopo. |
| `organization_wide_assessment` | `missing_process_scope` | Avaliação sem escopo de processo, lida como quadrante da organização inteira. |
| `assessment_without_facets` | `empty_assessment` | Avaliação sem nenhuma faceta avaliada. |
| `communication_counted_as_integration` | `level_without_observable` | Reuniões frequentes usadas como prova de coordenação `dependent`. |
| `template_counted_as_standardization` | `level_without_observable` | Template comum publicado usado como prova de processo `uniform`. |
| `autonomy_without_evidence` | `level_without_observable` | Autonomia de execução `self_directed` sem observável. |
| `decision_observable_for_shared_data` | `observable_facet_mismatch` | Decisão única citada como prova de compartilhamento de dados. |
| `uniform_with_variants` | `variant_mismatch` | Processo declarado `uniform` com variantes locais. |
| `autonomy_relative_to_itself` | `autonomy_self_reference` | Unidade com autonomia relativa a si mesma. |
| `component_domain_not_in_matrix` | `unknown_domain` | Binding de componente associado a um domínio inexistente na matriz canônica. |

## 10. Mapeamento SOSE (sem mudança de runtime)

- Observáveis com contrato SOSE (§5) são formas de **observar** uma faceta numa composição SOSE através dos bindings #787 (nó → `organization_id`, `component_id`, `owner_id`): `BoundaryBinding` entre componentes de unidades distintas evidencia dependência causal; o mesmo `domain` e `process_version` em `ProcessComponent` evidencia processo padronizado na execução simulada; a mesma `OperationalConfigReference` de política só sustenta `nominal`, porque o contrato declara que a referência não atesta instalação; `correlation_id` contínuo evidencia fluxo end-to-end e nunca estrutura.
- O exemplo `same_domains_four_quadrants` associa cada binding a um domínio da [matriz canônica × domínios × organizações](canonical-domain-organization-matrix.md) (`component_domains`): a mesma coleção de domínios aparece nas quatro organizações, e o arquétipo muda com integração e padronização, não com os domínios.
- Nada disso é calculado pelo runtime: `OrganizationDefinition`, admissão, `DomainCatalog` e `ProcessManifest` não mudam, e nenhuma leitura é persistida.

## 11. Lacunas e dependências

| ID | Depende de | Lacuna |
| --- | --- | --- |
| D01 | — | O único uso externo é o nome dos eixos e dos quatro modelos de `mit_cisr_operating_models_2005`, `citavel_com_ressalva` com metadados `verificado_na_fonte_primaria` desde o registro #785 `1.1.0`; o conteúdo da fonte (CC BY-NC 4.0) não é reproduzido. |
| D02 | #786 | O crosswalk entre frameworks e a recomendação de quais fontes ancoram cada dimensão são do #786 (aberto); facetas, escalas, polos e observáveis permanecem hipóteses SOSE até lá. |
| D03 | — | Polos, níveis máximos de observáveis e a regra de concordância (H03–H05) não foram calibrados com dados de nenhuma organização; não há limiar empírico. |
| D04 | #789 | Direitos de decisão, accountability, delegação detalhada e autoridade de política ficam para o #789; aqui autonomia de decisão só registra o grau observado. |
| D05 | #783 | Os exemplos usam estruturas e bindings sintéticos; vincular avaliações a `OrganizationDefinition` reais e catalogar arquétipos é do #783 (e #782). |
| D06 | — | Integração e padronização com partes externas (cadeia de suprimento) estão fora do escopo: só nós internos do #787 são avaliáveis. |

## 12. Política de versão

- **`model_versioning`:** SemVer em `model_version`: MAJOR muda esquema ou remove dimensão, faceta, nível, observável ou invariante; MINOR adiciona faceta, observável, invariante ou exemplo; PATCH corrige texto sem mudar semântica.
- **`structure_model`:** `structure_model.model_version` fixa a versão do modelo #787 usada; um MAJOR do #787 exige revisar este modelo na mesma entrega; MINOR/PATCH do #787 só atualizam o pino.
- **`sources`:** Cada fonte citada repete `registry_version`, `claim_gate` e estados de verificação do registro #785; mudança no registro exige atualizar a citação, e um `claim_gate` bloqueado retira a fonte de `external_anchor`.
- **`counterexamples`:** Todo invariante tem pelo menos um contraexemplo que o viola sozinho; remover um invariante exige remover seus contraexemplos na mesma versão MAJOR.
- **`runtime`:** Este modelo não altera contratos de runtime SOSE; transformar dimensões em campos de `OrganizationDefinition` ou em admissão exige ADR própria.

## 13. Critérios de aceitação do #788

- **Definições testáveis para integração e padronização, com observáveis/proxies e limites:** §3–§5; invariantes `level_without_observable`, `observable_facet_mismatch`, `variant_mismatch`; contraexemplos `communication_counted_as_integration` e `template_counted_as_standardization`.
- **Autonomia representada separadamente, não inferida do quadrante:** dimensão `autonomy` com registro próprio e três facetas (execução, decisão, configuração), R06, H06; invariantes `autonomy_not_separate`, `derived_value`, `archetype_asserted`; exemplo `same_archetype_different_autonomy`.
- **Regras explícitas para híbridos/matriciais e mudanças no tempo:** R01–R05; exemplos `hybrid_by_process_scope`, `matrix_views` e `transition_over_time`; invariantes `scope_not_in_view`, `overlapping_record`, `missing_process_scope`.
- **Demonstração de que a mesma coleção de domínios pode ocupar quadrantes diferentes:** exemplo `same_domains_four_quadrants` e o teste que confere a mesma coleção de domínios com quatro leituras distintas.
