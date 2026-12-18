# Crosswalk entre operating models, taxonomias de processos e referenciais setoriais (#786)

- **Status:** comparação conceitual (research / architecture comparison); **não** é PRD, TRD nem ADR, não é API de runtime e não adota nenhuma fonte como requisito SOSE.
- **Versão do crosswalk:** `1.0.0` (machine-readable: [`organization-framework-crosswalk.v1.json`](organization-framework-crosswalk.v1.json)).
- **Pinos:** [registro de frameworks](organization-reference-frameworks.md) `1.1.0` (#785); [modelo estrutural](organization-structure-model.md) `1.0.0` (#787); [dimensões de operating model](organization-operating-model.md) `1.0.0` (#788); modelo de direitos de decisão `1.0.0` (#789, na main pelo PR #863, snapshot de vocabulário de `claude/789-decision-rights` em `e4738ca6`); [matriz de domínios](canonical-domain-organization-matrix.md) v1.
- **Rastreamento:** #786 → #780 → #779. Depende de #784 ([auditoria de ativos](organization-assets-baseline-audit.md), lacunas L3 e L8) e #785. Relacionadas: #787, #788 (lacuna D02), #789 (lacuna DRG02), #782.
- **Verificação:** `tests/unit/sose/examples/test_organization_framework_crosswalk.py` contém o validador: o crosswalk valida sem violação, todo contraexemplo (mapeamento incorreto) produz exatamente a violação que declara, gates vêm do registro #785 pelo carregador do próprio registro, e os validadores do #787 e do #788 recusam conceitos externos como kind ou faceta. `tests/unit/sose/examples/test_organization_framework_crosswalk_docs.py` confere os pinos, resolve cada alvo nos modelos e no código, verifica colisão de ids e compara as tabelas deste documento com a JSON.
- **Impacto documental:** nenhum contrato, ADR ou runtime muda; os modelos #787, #788 e #789 e o registro #785 não são editados.

## 1. Escopo, proveniência e limites

O crosswalk compara **conceitos** de frameworks com propósitos diferentes sem fundi-los: MIT CISR classifica operating models por integração e padronização; APQC PCF é taxonomia de processos (transversal e setorial); SCOR, ISA-95/IEC 62264, eTOM e BIAN são referenciais setoriais com fronteiras e granularidades próprias; ISO 37000/37004 e ISO/DIS 37014 tratam governança; a documentação Dynamics 365 é só ilustrativa.

- **Fontes.** Só entradas do registro #785 são citadas, cada uma com o `claim_gate` e os estados de verificação que o registro declara (§2). Nenhuma URL foi acessada: toda relação se apoia em nome, escopo ou nível de abstração registrados, nunca no conteúdo da fonte (lacuna XG01).
- **Conceitos externos.** Cada conceito é um rótulo que aparece literalmente na entrada do registro (§5); não há códigos, hierarquias nem definições externas (`protected_content`).
- **Relações.** Cada relação liga um conceito a um alvo SOSE com tipo explícito, gate herdado, postura derivada do gate e justificativa (§7). Nenhuma relação promove um claim acima do registro.
- **Não é super-framework.** Não há hierarquia comum, código unificado nem tradução entre fontes; incompatibilidades ficam explícitas (§8). Referencial setorial nunca define estrutura organizacional (§3.3).
- **Fora de escopo:** editar os modelos #787/#788/#789 (o que o crosswalk resolve vira follow-up, §11) e qualquer mudança em `src/`.

## 2. Fontes citadas

Ressalva para todas as linhas: só **metadados** foram verificados na fonte primária (registro `1.1.0`, 2026-12-18), nunca o conteúdo; a coluna de verificação mostra o estado de cada campo.

| Fonte | Categoria | Gate | Postura derivada | Edição / data / URL | Papel no crosswalk |
| --- | --- | --- | --- | --- | --- |
| `mit_cisr_operating_models_2005` | `operating_model` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` | Classifica operating models pelos eixos integração × padronização; no crosswalk só ancora nomes de eixos e arquétipos. |
| `apqc_pcf_cross_industry_v8_0` | `process_taxonomy` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` | Taxonomia de processos transversal a indústrias; âncora com ressalva da relação fraca com o contrato de domínio, sem mapeamento elemento a elemento. |
| `apqc_pcf_industry_specific` | `process_taxonomy` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | `ausente` / `ausente` / `verificado_na_fonte_primaria` | Guarda-chuva de taxonomias setoriais sem setor nem edição: registrada só como não correspondência. |
| `ascm_scor_ds` | `industry_reference_architecture` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | `ausente` / `ausente` / `verificado_na_fonte_primaria` | Referencial funcional de supply chain; nomes de topo associados a domínios como candidatos bloqueados. |
| `isa_95_00_01_2025` | `industry_reference_architecture` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `verificado_na_fonte_primaria` / `declarado_na_issue` / `verificado_na_fonte_primaria` | Referencial setorial de manufatura (fronteira negócio × controle); âncora citável com ressalva do domínio `manufacturing`. |
| `iec_62264` | `industry_reference_architecture` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | `ausente` / `ausente` / `ausente` | Contraparte internacional da ISA-95 sem parte nem edição: registrada só como não correspondência. |
| `tmf_etom_gb921_v26_0` | `industry_reference_architecture` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | `declarado_na_issue` / `ausente` / `declarado_na_issue` | Referencial de processos de service providers; candidato bloqueado para o domínio `telecom`. |
| `bian_service_landscape_v14_0` | `industry_reference_architecture` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` | Referencial de service domains/capabilities de serviços financeiros; âncora citável com ressalva de `cards_payments` e `credit_loans`. |
| `iso_37000_2021` | `organizational_governance` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `declarado_na_issue` / `declarado_na_issue` / `declarado_na_issue` | Governança organizacional; ancora só os nomes autoridade e accountability (delegação #787 e papéis #789). |
| `iso_37004_2023` | `organizational_governance` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `declarado_na_issue` / `declarado_na_issue` / `ausente` | Maturidade de governança; sem alvo SOSE e explicitamente distinta de PC0–PC6. |
| `iso_dis_37014` | `organizational_governance` | `somente_como_draft` | `acompanhamento_de_draft` | `declarado_na_issue` / `ausente` / `ausente` | Draft sobre grupos controlados; só acompanhamento, nunca norma. |
| `ms_d365_org_hierarchies` | `legal_entity_hierarchy` | `somente_ilustrativo` | `ilustrativa` | `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` / `verificado_na_fonte_primaria` | Documentação de produto; só ilustra entidade legal × unidade operacional e hierarquias simultâneas. |

## 3. Vocabulário

### 3.1 Tipos de relação

A direção é sempre conceito externo → alvo SOSE. A coluna de classe traz a classificação pedida pela issue.

| Tipo | Classe (#786) | Rótulo | Definição |
| --- | --- | --- | --- |
| `equivalent` | `equivalencia_aproximada` | Equivalência aproximada | O conceito externo e o alvo SOSE ocupam o mesmo papel; aproximada sempre (nunca exata), e só quando o alvo SOSE cita a mesma entrada do registro como fonte. |
| `broader` | `cobertura_parcial` | Externo mais amplo | O conceito externo cobre mais do que o alvo SOSE; o alvo cobre parte dele. |
| `narrower` | `cobertura_parcial` | Externo mais restrito | O conceito externo cobre parte do alvo SOSE (por exemplo, um objeto de produto diante de um conceito independente de produto). |
| `related` | `complementaridade` | Complementar | Os conceitos tocam o mesmo tema por ângulos ou níveis diferentes; nenhum contém o outro. |
| `no_mapping` | `sem_correspondencia` | Sem correspondência | Nenhum alvo SOSE corresponde ao conceito externo; o conceito é listado com o motivo, não descartado. |

### 3.2 Postura por gate e papéis de âncora

A postura de uma relação e o papel de uma âncora são derivados do gate da fonte no registro; não são escolhidos.

| Gate (#785) | Postura da relação | Papel de âncora permitido |
| --- | --- | --- |
| `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | `primary` |
| `bloqueado_ate_verificacao` | `candidata_bloqueada` | `candidate_after_verification` |
| `somente_como_draft` | `acompanhamento_de_draft` | `watch_only` |
| `somente_ilustrativo` | `ilustrativa` | `illustrative_only` |

### 3.3 Relações fortes por categoria

`equivalent`, `broader` e `narrower` só ligam a categoria da fonte a estes grupos de alvos; fora deles a relação é `related` ou `no_mapping`. Por isso nenhum referencial setorial ou taxonomia de processos define kind ou relação do #787, e nenhum deles mede dimensão do #788.

| Categoria (#785) | Grupos de alvos |
| --- | --- |
| `operating_model` | `788:dimension`, `788:archetype` |
| `organizational_governance` | `789:role` |
| `process_taxonomy` | `matrix:domain` |
| `industry_reference_architecture` | `matrix:domain` |
| `legal_entity_hierarchy` | `787:kind`, `787:relation_type` |

### 3.4 Aspectos de cobertura

| Aspecto | Rótulo | Definição |
| --- | --- | --- |
| `processes` | Processos | Atividades ou fluxos de trabalho classificados ou descritos pela fonte. |
| `capabilities` | Capacidades | Capacidades ou service domains de negócio, independentes de quem os executa. |
| `units` | Unidades | Unidades organizacionais ou entidades (legais ou operacionais). |
| `functions` | Funções | Funções de negócio (finanças, compras, supply chain) como recorte da organização. |
| `relations` | Relações | Relações estruturais entre unidades ou entidades (controle, pertencimento, hierarquia). |
| `governance` | Governança | Autoridade, accountability, supervisão e maturidade de governança. |
| `operational_levels` | Níveis operacionais | Níveis ou fronteiras entre camadas de negócio e de operação/controle. |
| `operating_model_typology` | Tipologia de operating model | Classificação da organização por integração e padronização de processos. |

## 4. Cobertura por aspecto

`D` = a entrada do registro declara o aspecto (`reference_for`, `abstraction_level` ou `semantic_limits`); `E` = a entrada o exclui (`not_for` ou `semantic_limits`); `—` = o registro não diz, e nada é afirmado. A base de cada célula `D`/`E` está na JSON (`coverage`, formato `status@campo[índice]`).

| Fonte | `processes` | `capabilities` | `units` | `functions` | `relations` | `governance` | `operational_levels` | `operating_model_typology` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `mit_cisr_operating_models_2005` | E | — | E | — | — | E | — | D |
| `apqc_pcf_cross_industry_v8_0` | D | D | E | — | — | — | — | E |
| `apqc_pcf_industry_specific` | D | — | — | — | — | — | — | E |
| `ascm_scor_ds` | D | — | — | D | — | E | — | E |
| `isa_95_00_01_2025` | — | — | E | — | — | E | D | E |
| `iec_62264` | — | — | — | — | — | E | D | E |
| `tmf_etom_gb921_v26_0` | D | — | E | — | — | — | — | E |
| `bian_service_landscape_v14_0` | — | D | E | — | — | — | — | E |
| `iso_37000_2021` | E | — | — | — | E | D | — | E |
| `iso_37004_2023` | E | — | — | — | — | D | — | E |
| `iso_dis_37014` | — | — | — | — | — | D | — | — |
| `ms_d365_org_hierarchies` | — | — | D | — | D | — | — | — |

Leitura: só a documentação ilustrativa declara unidades e relações entre unidades, o que confirma a lacuna G03 do registro; tipologia de operating model só vem de MIT CISR; governança só das entradas ISO (normas e draft); níveis operacionais só da família ISA-95/IEC 62264.

## 5. Conceitos externos

| Conceito | Fonte | Rótulo registrado | Campo do registro |
| --- | --- | --- | --- |
| `cisr_process_integration` | `mit_cisr_operating_models_2005` | integração de processos | `reference_for` |
| `cisr_process_standardization` | `mit_cisr_operating_models_2005` | padronização de processos | `reference_for` |
| `cisr_unification` | `mit_cisr_operating_models_2005` | Unification | `reference_for` |
| `cisr_coordination` | `mit_cisr_operating_models_2005` | Coordination | `reference_for` |
| `cisr_replication` | `mit_cisr_operating_models_2005` | Replication | `reference_for` |
| `cisr_diversification` | `mit_cisr_operating_models_2005` | Diversification | `reference_for` |
| `pcf_cross_industry_taxonomy` | `apqc_pcf_cross_industry_v8_0` | taxonomia hierárquica de processos | `abstraction_level` |
| `pcf_industry_taxonomies` | `apqc_pcf_industry_specific` | taxonomias de processos específicas de setor | `abstraction_level` |
| `scor_orchestrate` | `ascm_scor_ds` | Orchestrate | `reference_for` |
| `scor_plan` | `ascm_scor_ds` | Plan | `reference_for` |
| `scor_order` | `ascm_scor_ds` | Order | `reference_for` |
| `scor_source` | `ascm_scor_ds` | Source | `reference_for` |
| `scor_transform` | `ascm_scor_ds` | Transform | `reference_for` |
| `scor_fulfill` | `ascm_scor_ds` | Fulfill | `reference_for` |
| `scor_return` | `ascm_scor_ds` | Return | `reference_for` |
| `isa95_enterprise_control_boundary` | `isa_95_00_01_2025` | fronteira entre sistemas de negócio e de controle/operações de manufatura | `reference_for` |
| `isa95_manufacturing_vocabulary` | `isa_95_00_01_2025` | vocabulário de operações de manufatura | `reference_for` |
| `iec62264_series` | `iec_62264` | contraparte internacional da série ISA-95 | `reference_for` |
| `etom_service_provider_processes` | `tmf_etom_gb921_v26_0` | processos de service providers | `reference_for` |
| `bian_service_domains` | `bian_service_landscape_v14_0` | service domains/capabilities de serviços financeiros | `abstraction_level` |
| `iso37000_authority` | `iso_37000_2021` | autoridade | `reference_for` |
| `iso37000_accountability` | `iso_37000_2021` | accountability | `reference_for` |
| `iso37000_oversight` | `iso_37000_2021` | supervisão | `reference_for` |
| `iso37004_governance_maturity` | `iso_37004_2023` | maturidade de governança | `abstraction_level` |
| `iso37014_controlled_groups` | `iso_dis_37014` | governança de grupos controlados | `abstraction_level` |
| `d365_legal_entities` | `ms_d365_org_hierarchies` | legal entities | `reference_for` |
| `d365_operating_units` | `ms_d365_org_hierarchies` | operating units | `reference_for` |
| `d365_multiple_hierarchies` | `ms_d365_org_hierarchies` | múltiplas hierarquias organizacionais simultâneas | `reference_for` |

## 6. Alvos SOSE

Alvos são ids já existentes nos modelos fixados, na matriz de domínios ou no código; o crosswalk não cria alvo.

| Alvo | Modelo | Grupo | Referência |
| --- | --- | --- | --- |
| `788:dimension:integration` | `788` | `dimension` | `integration` |
| `788:dimension:standardization` | `788` | `dimension` | `standardization` |
| `788:dimension:autonomy` | `788` | `dimension` | `autonomy` |
| `788:archetype:diversification` | `788` | `archetype` | `diversification` |
| `788:archetype:coordination` | `788` | `archetype` | `coordination` |
| `788:archetype:replication` | `788` | `archetype` | `replication` |
| `788:archetype:unification` | `788` | `archetype` | `unification` |
| `787:kind:legal_entity` | `787` | `kind` | `legal_entity` |
| `787:kind:organizational_group` | `787` | `kind` | `organizational_group` |
| `787:kind:business_unit` | `787` | `kind` | `business_unit` |
| `787:kind:operating_unit` | `787` | `kind` | `operating_unit` |
| `787:kind:department` | `787` | `kind` | `department` |
| `787:kind:shared_service_unit` | `787` | `kind` | `shared_service_unit` |
| `787:relation_type:legal_ownership` | `787` | `relation_type` | `legal_ownership` |
| `787:relation_type:control` | `787` | `relation_type` | `control` |
| `787:relation_type:operational_responsibility` | `787` | `relation_type` | `operational_responsibility` |
| `787:relation_type:organizational_membership` | `787` | `relation_type` | `organizational_membership` |
| `787:relation_type:delegation` | `787` | `relation_type` | `delegation` |
| `787:relation_type:shared_service_provision` | `787` | `relation_type` | `shared_service_provision` |
| `789:role:decision_right` | `789` | `role` | `decision_right` |
| `789:role:accountability` | `789` | `role` | `accountability` |
| `matrix:domain:airports` | `matrix` | `domain` | `airports` |
| `matrix:domain:aviation` | `matrix` | `domain` | `aviation` |
| `matrix:domain:cards_payments` | `matrix` | `domain` | `cards_payments` |
| `matrix:domain:construction` | `matrix` | `domain` | `construction` |
| `matrix:domain:credit_loans` | `matrix` | `domain` | `credit_loans` |
| `matrix:domain:energy_utilities` | `matrix` | `domain` | `energy_utilities` |
| `matrix:domain:field_service` | `matrix` | `domain` | `field_service` |
| `matrix:domain:hospitality` | `matrix` | `domain` | `hospitality` |
| `matrix:domain:hospitals` | `matrix` | `domain` | `hospitals` |
| `matrix:domain:insurance` | `matrix` | `domain` | `insurance` |
| `matrix:domain:itsm` | `matrix` | `domain` | `itsm` |
| `matrix:domain:logistics` | `matrix` | `domain` | `logistics` |
| `matrix:domain:manufacturing` | `matrix` | `domain` | `manufacturing` |
| `matrix:domain:mro` | `matrix` | `domain` | `mro` |
| `matrix:domain:order_to_cash` | `matrix` | `domain` | `order_to_cash` |
| `matrix:domain:p2p` | `matrix` | `domain` | `p2p` |
| `matrix:domain:record_to_report` | `matrix` | `domain` | `record_to_report` |
| `matrix:domain:subscription_saas` | `matrix` | `domain` | `subscription_saas` |
| `matrix:domain:telecom` | `matrix` | `domain` | `telecom` |
| `matrix:domain:transit` | `matrix` | `domain` | `transit` |
| `matrix:domain:warehouse_fulfillment` | `matrix` | `domain` | `warehouse_fulfillment` |
| `matrix:domain:warehouse_management` | `matrix` | `domain` | `warehouse_management` |
| `sose:contract:domain_definition` | `sose` | `contract` | `src/sose/domain/config.py::DomainDefinition` |
| `sose:contract:process_maturity` | `sose` | `contract` | `src/sose/examples/process_manifest.py::ProcessMaturity` |

## 7. Matriz crosswalk

| ID | Conceito | Tipo | Classe | Alvo | Gate | Postura | Justificativa |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XM01 | `cisr_process_integration` | `related` | `complementaridade` | `788:dimension:integration` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O nome do eixo é citado, mas a dimensão #788 o decompõe em facetas, escalas e polos autorais (H01–H05) e é lida por conjunto de unidades, escopo de processo e intervalo; o registro situa a fonte no nível estratégico de uma empresa. Sem fonte primária (G01) não há base para equivalência nem para cobertura parcial. |
| XM02 | `cisr_process_standardization` | `related` | `complementaridade` | `788:dimension:standardization` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O nome do eixo é citado, mas a dimensão #788 o decompõe em facetas, escalas e polos autorais (H01–H05) e é lida por conjunto de unidades, escopo de processo e intervalo; o registro situa a fonte no nível estratégico de uma empresa. Sem fonte primária (G01) não há base para equivalência nem para cobertura parcial. |
| XM03 | `cisr_diversification` | `equivalent` | `equivalencia_aproximada` | `788:archetype:diversification` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O arquétipo #788 é ponto de referência que usa só o nome citado desta fonte (campo `source` do #788): equivalência aproximada de nome e quadrante, não de definição. A combinação de polos é leitura SOSE (H03) e a unidade de leitura é a avaliação, não a empresa inteira. |
| XM04 | `cisr_coordination` | `equivalent` | `equivalencia_aproximada` | `788:archetype:coordination` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O arquétipo #788 é ponto de referência que usa só o nome citado desta fonte (campo `source` do #788): equivalência aproximada de nome e quadrante, não de definição. A combinação de polos é leitura SOSE (H03) e a unidade de leitura é a avaliação, não a empresa inteira. |
| XM05 | `cisr_replication` | `equivalent` | `equivalencia_aproximada` | `788:archetype:replication` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O arquétipo #788 é ponto de referência que usa só o nome citado desta fonte (campo `source` do #788): equivalência aproximada de nome e quadrante, não de definição. A combinação de polos é leitura SOSE (H03) e a unidade de leitura é a avaliação, não a empresa inteira. |
| XM06 | `cisr_unification` | `equivalent` | `equivalencia_aproximada` | `788:archetype:unification` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O arquétipo #788 é ponto de referência que usa só o nome citado desta fonte (campo `source` do #788): equivalência aproximada de nome e quadrante, não de definição. A combinação de polos é leitura SOSE (H03) e a unidade de leitura é a avaliação, não a empresa inteira. |
| XM07 | `pcf_cross_industry_taxonomy` | `related` | `complementaridade` | `sose:contract:domain_definition` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O registro indica a PCF para ancorar processos/capacidades dos domínios SOSE e avisa que classificar um processo não implica que um domínio o implemente. Reavaliada após o registro 1.1.0 (versão e data verificadas, G04 fechada): sustenta só a relação fraca com o contrato de domínio; o mapeamento elemento a elemento segue fora do crosswalk, porque os termos de uso dos códigos não foram lidos (G02). |
| XM08 | `pcf_industry_taxonomies` | `no_mapping` | `sem_correspondencia` | — | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Sem setor nem edição identificados não há conceito delimitado a mapear; o registro veda qualquer claim até a identificação (G05). |
| XM09 | `scor_orchestrate` | `no_mapping` | `sem_correspondencia` | — | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Nenhum alvo SOSE deste crosswalk corresponde a orquestração de supply chain; associar um domínio exigiria consultar o conteúdo SCOR (registro G06). |
| XM10 | `scor_plan` | `no_mapping` | `sem_correspondencia` | — | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Nenhum alvo SOSE deste crosswalk corresponde a planejamento de supply chain; associar um domínio exigiria consultar o conteúdo SCOR (registro G06). |
| XM11 | `scor_order` | `related` | `complementaridade` | `matrix:domain:order_to_cash` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Associação autoral SOSE pelo nome de topo: o domínio `order_to_cash` simula pedido a recebimento. O conteúdo SCOR não foi consultado e edição e data estão ausentes (registro G06): a relação não sustenta claim. |
| XM12 | `scor_source` | `related` | `complementaridade` | `matrix:domain:p2p` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Associação autoral SOSE pelo nome de topo: o domínio `p2p` simula aquisição a pagamento. O conteúdo SCOR não foi consultado e edição e data estão ausentes (registro G06): a relação não sustenta claim. |
| XM13 | `scor_transform` | `related` | `complementaridade` | `matrix:domain:manufacturing` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Associação autoral SOSE pelo nome de topo: o domínio `manufacturing` simula produção. O conteúdo SCOR não foi consultado e edição e data estão ausentes (registro G06): a relação não sustenta claim. |
| XM14 | `scor_fulfill` | `related` | `complementaridade` | `matrix:domain:warehouse_fulfillment` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Associação autoral SOSE pelo nome de topo: o domínio `warehouse_fulfillment` simula separação e expedição em armazém. O conteúdo SCOR não foi consultado e edição e data estão ausentes (registro G06): a relação não sustenta claim. |
| XM15 | `scor_fulfill` | `related` | `complementaridade` | `matrix:domain:logistics` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Associação autoral SOSE pelo nome de topo: o domínio `logistics` simula transporte e entrega. O conteúdo SCOR não foi consultado e edição e data estão ausentes (registro G06): a relação não sustenta claim. |
| XM16 | `scor_return` | `no_mapping` | `sem_correspondencia` | — | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Nenhum alvo SOSE deste crosswalk corresponde a devolução como processo próprio; associar um domínio exigiria consultar o conteúdo SCOR (registro G06). |
| XM17 | `isa95_enterprise_control_boundary` | `related` | `complementaridade` | `matrix:domain:manufacturing` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O registro indica a ISA-95 para a fronteira entre sistemas de negócio e de controle da manufatura; o domínio `manufacturing` simula operações e não modela essa fronteira de integração: a relação é complementar. |
| XM18 | `isa95_manufacturing_vocabulary` | `broader` | `cobertura_parcial` | `matrix:domain:manufacturing` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O registro indica o vocabulário de operações de manufatura para o domínio `manufacturing`; o vocabulário de uma norma setorial cobre mais do que um domínio simulado, que usa só parte dele. |
| XM19 | `iec62264_series` | `no_mapping` | `sem_correspondencia` | — | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Só a série foi registrada, sem parte nem edição; o registro veda claims até entrada própria (G07) e não assume equivalência de edição com a ISA-95 registrada. |
| XM20 | `etom_service_provider_processes` | `broader` | `cobertura_parcial` | `matrix:domain:telecom` | `bloqueado_ate_verificacao` | `candidata_bloqueada` | Referencial de processos de um setor inteiro × um domínio simulado: `telecom` cobre parte. Data ausente (registro G08): a relação não sustenta claim. |
| XM21 | `bian_service_domains` | `broader` | `cobertura_parcial` | `matrix:domain:cards_payments` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O registro indica a BIAN como candidata para `cards_payments` e avisa que service domain não é sinônimo de domínio SOSE, componente, processo nem unidade: o referencial cobre capabilities de um setor inteiro, das quais o domínio simulado toca uma parte. |
| XM22 | `bian_service_domains` | `broader` | `cobertura_parcial` | `matrix:domain:credit_loans` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O registro indica a BIAN como candidata para `credit_loans` e avisa que service domain não é sinônimo de domínio SOSE, componente, processo nem unidade: o referencial cobre capabilities de um setor inteiro, das quais o domínio simulado toca uma parte. |
| XM23 | `iso37000_authority` | `related` | `complementaridade` | `787:relation_type:delegation` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | A relação `delegation` do #787 transfere autoridade de escopo declarado por instrumento citado; a norma é citada só como vocabulário de autoridade e não define a delegação SOSE (M04). |
| XM24 | `iso37000_authority` | `related` | `complementaridade` | `789:role:decision_right` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O #789 usa o nome do conceito de topo autoridade para o papel `decision_right`; papéis, modos e classes de decisão são hipóteses SOSE (DRG02). |
| XM25 | `iso37000_accountability` | `related` | `complementaridade` | `789:role:accountability` | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | O #789 usa o nome do conceito de topo accountability para o papel homônimo; a definição do papel é autoral (DRG02). |
| XM26 | `iso37000_oversight` | `no_mapping` | `sem_correspondencia` | — | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | Nenhum alvo SOSE modela supervisão: o #789 deixa conselhos e órgãos de supervisão fora de escopo (DRG03). |
| XM27 | `iso37004_governance_maturity` | `no_mapping` | `sem_correspondencia` | — | `citavel_com_ressalva` | `sustenta_claim_com_ressalva` | SOSE não modela maturidade de governança, e o registro exclui explicitamente PC0–PC6 como alvo desta fonte. |
| XM28 | `iso37014_controlled_groups` | `related` | `complementaridade` | `787:kind:organizational_group` | `somente_como_draft` | `acompanhamento_de_draft` | Tema em normalização, só acompanhado; o `organizational_group` do #787 é autoral (M01) e não deriva do draft. |
| XM29 | `iso37014_controlled_groups` | `related` | `complementaridade` | `787:relation_type:control` | `somente_como_draft` | `acompanhamento_de_draft` | Controle dentro de grupos é tema do draft; a relação `control` do #787 só cita a fonte de autoridade declarada (M02) e não depende do draft. |
| XM30 | `d365_legal_entities` | `narrower` | `cobertura_parcial` | `787:kind:legal_entity` | `somente_ilustrativo` | `ilustrativa` | Objeto de configuração de um produto ERP, só ilustrativo; o kind `legal_entity` do #787 é autoral (M01), independente de produto e de escopo maior. |
| XM31 | `d365_operating_units` | `narrower` | `cobertura_parcial` | `787:kind:operating_unit` | `somente_ilustrativo` | `ilustrativa` | Objeto de configuração de um produto ERP, só ilustrativo; o kind `operating_unit` do #787 é autoral (M01), independente de produto e de escopo maior. |
| XM32 | `d365_multiple_hierarchies` | `related` | `complementaridade` | `787:relation_type:organizational_membership` | `somente_ilustrativo` | `ilustrativa` | Ilustra hierarquias simultâneas, que o #787 modela como visões de `organizational_membership`; não é fonte da definição de visão nem de pertencimento. |

### 7.1 Conceitos sem correspondência

Conceitos cuja única relação é `no_mapping`; ficam listados, não descartados.

| Conceito | Fonte | Relação |
| --- | --- | --- |
| `pcf_industry_taxonomies` | `apqc_pcf_industry_specific` | XM08 |
| `scor_orchestrate` | `ascm_scor_ds` | XM09 |
| `scor_plan` | `ascm_scor_ds` | XM10 |
| `scor_return` | `ascm_scor_ds` | XM16 |
| `iec62264_series` | `iec_62264` | XM19 |
| `iso37000_oversight` | `iso_37000_2021` | XM26 |
| `iso37004_governance_maturity` | `iso_37004_2023` | XM27 |

### 7.2 Alvos SOSE sem âncora externa

| Alvo | Motivo |
| --- | --- |
| `788:dimension:autonomy` | Nenhuma fonte do registro define autonomia local; o #788 a mantém sem âncora externa (`external_anchor` nulo). |
| `787:kind:business_unit` | Nenhuma fonte normativa de estrutura organizacional no registro (G03); kind autoral do #787 (M01). |
| `787:kind:department` | Nenhuma fonte normativa de estrutura organizacional no registro (G03); kind autoral do #787 (M01). |
| `787:kind:shared_service_unit` | Nenhuma fonte normativa de estrutura organizacional no registro (G03); kind autoral do #787 (M01). |
| `787:relation_type:legal_ownership` | Nenhuma fonte normativa de hierarquia de entidade jurídica no registro (G03); critérios jurídicos fora de escopo (M02). |
| `787:relation_type:operational_responsibility` | Nenhuma fonte do registro trata responsabilidade operacional entre unidades; relação autoral do #787. |
| `787:relation_type:shared_service_provision` | Nenhuma fonte do registro trata serviços compartilhados; relação autoral do #787. |
| `matrix:domain:airports` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:aviation` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:construction` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:energy_utilities` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:field_service` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:hospitality` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:hospitals` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:insurance` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:itsm` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:mro` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:record_to_report` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:subscription_saas` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:transit` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `matrix:domain:warehouse_management` | Nenhum referencial setorial do registro cobre este domínio (XA12). |
| `sose:contract:process_maturity` | PC0–PC6 é maturidade de evidência SOSE; a única fonte de maturidade do registro (ISO 37004) é de governança e exclui PC0–PC6. |

## 8. Incompatibilidades entre referenciais

| ID | Fontes | Incompatibilidade | Consequência |
| --- | --- | --- | --- |
| XI01 | `mit_cisr_operating_models_2005`, `apqc_pcf_cross_industry_v8_0` | Uma classifica operating models de empresas, a outra classifica processos independentemente de organização: um operating model não se converte em categorias de processo nem o contrário. | Nenhuma relação entre arquétipos #788 e categorias de processo ou domínios. |
| XI02 | `apqc_pcf_cross_industry_v8_0`, `ascm_scor_ds` | Taxonomia transversal a indústrias × referencial funcional de supply chain, com granularidades próprias; sobreposições de áreas de processo não são reconciliadas sem acesso às fontes (G01, G06). | Um domínio pode ter candidatas das duas fontes, sem fusão de códigos nem hierarquia comum. |
| XI03 | `isa_95_00_01_2025`, `iec_62264` | Mesma família segundo a issue, mas o registro não assume equivalência de edição nem de conteúdo. | Só a ISA-95 registrada ancora `manufacturing`; IEC 62264 aguarda entrada própria. |
| XI04 | `tmf_etom_gb921_v26_0`, `bian_service_landscape_v14_0` | Setores diferentes e unidades de descrição diferentes: o registro situa eTOM em processos e BIAN em service domains/capabilities. | Nenhum mapeamento entre as duas; cada uma só toca domínios do próprio setor. |
| XI05 | `ascm_scor_ds`, `isa_95_00_01_2025` | Supply chain entre parceiros × integração entre negócio e controle dentro da manufatura: fronteiras distintas. | As duas tocam `manufacturing` por aspectos diferentes (XM13, XM17), sem equivalência entre elas. |
| XI06 | `iso_37000_2021`, `mit_cisr_operating_models_2005` | Governança (autoridade, accountability) × tipologia de operating model; o registro diz que MIT CISR não define direitos de decisão. | Arquétipo não implica alocação de autoridade; o #789 mantém autoridade separada do arquétipo. |
| XI07 | `iso_37004_2023`, `iso_37000_2021` | Maturidade de governança e orientação de governança são registros distintos; nenhuma das duas mede maturidade de processo. | PC0–PC6 fica sem âncora externa (XA13). |
| XI08 | `ms_d365_org_hierarchies`, `iso_dis_37014` | Documentação de produto ilustrativa × draft de normalização: nenhuma das duas é fonte normativa de hierarquia de entidade jurídica (G03). | A estrutura legal do #787 permanece autoral (XA04). |

## 9. Mapeamentos incorretos rejeitados

### 9.1 Invariantes

| Código | Regra |
| --- | --- |
| `unknown_field` | Cada registro (conceito, relação, recomendação, âncora) só aceita os campos do seu tipo e traz todos os obrigatórios. |
| `protected_content` | Conteúdo protegido não entra no crosswalk: os campos `external_code`, `external_definition` e `external_hierarchy` são recusados em qualquer registro. |
| `duplicate_id` | Identificadores de conceitos, relações e recomendações são únicos. |
| `unknown_framework` | Todo conceito e toda âncora citam uma fonte do registro #785 citada neste crosswalk. |
| `concept_not_in_registry` | O rótulo do conceito aparece literalmente no campo declarado da entrada do registro (`title`, `abstraction_level`, `reference_for` ou `semantic_limits`): nada além da identificação curta registrada. |
| `unknown_concept` | Toda relação cita um conceito externo declarado. |
| `unknown_relation` | O tipo de relação pertence ao vocabulário fechado. |
| `unknown_target` | Alvos de relações (exceto `no_mapping`) e de recomendações pertencem ao vocabulário de alvos SOSE. |
| `no_mapping_with_target` | `no_mapping` não tem alvo. |
| `missing_rationale` | Toda relação traz justificativa não vazia. |
| `gate_mismatch` | O `claim_gate` da relação é exatamente o da fonte no registro: nenhum claim é promovido. |
| `standing_mismatch` | A postura da relação é a derivada do gate (`standing_by_gate`). |
| `category_target_mismatch` | `equivalent`, `broader` e `narrower` só ligam a categoria da fonte aos grupos de alvos compatíveis (`strong_relation_targets`); fora deles só `related` ou `no_mapping`. |
| `equivalence_without_shared_source` | `equivalent` exige que o alvo SOSE cite a mesma entrada do registro como fonte (`source` ou `external_anchor` no #788). |
| `unknown_mapping` | Relações de suporte de uma recomendação existem. |
| `anchor_role_gate_mismatch` | O papel da âncora é o permitido pelo gate da fonte (`anchor_roles`): só `citavel_com_ressalva` é `primary`. |
| `anchor_without_mapping` | Cada âncora tem relação de suporte (não `no_mapping`) da mesma fonte para um alvo da recomendação. |
| `status_mismatch` | O status da recomendação é o derivado dos papéis das âncoras. |

### 9.2 Contraexemplos

Cada contraexemplo viola exatamente um invariante; o validador o recusa com esse código e nenhum outro.

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `bian_service_domain_equals_sose_domain` | `equivalence_without_shared_source` | Trata service domain BIAN como equivalente ao domínio `cards_payments`; o domínio não cita a BIAN e o registro diz que não são sinônimos. |
| `d365_legal_entity_equals_787_kind` | `equivalence_without_shared_source` | Trata o objeto legal entity do produto como equivalente ao kind `legal_entity` do #787, que é autoral e não cita a documentação. |
| `etom_process_as_operating_unit` | `category_target_mismatch` | Usa um referencial setorial de processos para definir uma unidade organizacional do #787. |
| `pcf_as_standardization_measure` | `category_target_mismatch` | Usa a taxonomia de processos como medida da dimensão de padronização do #788. |
| `governance_maturity_as_pc_scale` | `category_target_mismatch` | Lê maturidade de governança (ISO 37004) como parte da escala PC0–PC6. |
| `scor_cited_above_its_gate` | `gate_mismatch` | Cita SCOR (gate `bloqueado_ate_verificacao`) como `citavel_com_ressalva`. |
| `draft_cited_as_standard` | `standing_mismatch` | Mantém o gate do draft ISO/DIS 37014 mas apresenta a relação como claim sustentado. |
| `scor_unregistered_element_name` | `concept_not_in_registry` | Introduz um nome de elemento SCOR que o registro não lista. |
| `framework_outside_registry` | `unknown_framework` | Cita uma fonte que não está no registro #785. |
| `bian_service_domain_as_new_kind` | `unknown_target` | Cria um kind `service_domain` no #787 para receber o conceito BIAN. |
| `no_mapping_with_target` | `no_mapping_with_target` | Declara `no_mapping` e ainda assim aponta um domínio. |
| `exact_match_relation` | `unknown_relation` | Usa um tipo de relação exata, fora do vocabulário (equivalência é sempre aproximada). |
| `mapping_without_rationale` | `missing_rationale` | Relação sem justificativa. |
| `pcf_element_code_copied` | `protected_content` | Copia o código de um elemento da PCF para o crosswalk. |
| `mapping_with_confidence_field` | `unknown_field` | Acrescenta um campo de confiança próprio, que poderia contradizer o registro. |
| `duplicate_mapping_id` | `duplicate_id` | Duas relações válidas com o mesmo identificador. |
| `mapping_unknown_concept` | `unknown_concept` | Relação com conceito externo não declarado. |
| `etom_as_primary_anchor` | `anchor_role_gate_mismatch` | Recomenda eTOM, ainda bloqueado, como âncora primária de `telecom`. |
| `anchor_without_supporting_mapping` | `anchor_without_mapping` | Recomenda BIAN para `telecom` sem relação da BIAN com esse domínio. |
| `unknown_supporting_mapping` | `unknown_mapping` | Recomendação apoiada em relação inexistente. |
| `status_not_derived_from_anchors` | `status_mismatch` | Declara a autonomia ancorada sem nenhuma âncora primária. |

## 10. Recomendações de ancoragem do metamodelo

Cada alvo SOSE está em exatamente uma recomendação. O status é derivado dos papéis das âncoras:

- **`ancorar_com_ressalva`:** Há âncora `primary`: a fonte sustenta o nome ou o escopo do alvo, com a ressalva de metadados não verificados.
- **`bloqueado_ate_verificacao`:** Sem âncora `primary`, com candidata bloqueada: nada é ancorado até a verificação da fonte.
- **`sem_ancora_externa`:** Sem âncora `primary` nem candidata: o alvo permanece definição autoral SOSE (acompanhamento ou ilustração não ancoram).

| ID | Dimensão do metamodelo | Alvos | Âncoras | Suporte | Status | Justificativa | Não ancorado |
| --- | --- | --- | --- | --- | --- | --- | --- |
| XA01 | Eixos integração e padronização (#788) | `788:dimension:integration`, `788:dimension:standardization` | `mit_cisr_operating_models_2005` (primary) | XM01, XM02 | `ancorar_com_ressalva` | Única fonte do registro que nomeia os dois eixos, citável com ressalva; ancora os nomes das dimensões. | Facetas, escalas, polos, observáveis e limiares: nenhuma fonte do registro os define, e permanecem hipóteses SOSE (resposta à lacuna D02 do #788). |
| XA02 | Arquétipos de referência (#788) | `788:archetype:diversification`, `788:archetype:coordination`, `788:archetype:replication`, `788:archetype:unification` | `mit_cisr_operating_models_2005` (primary) | XM03, XM04, XM05, XM06 | `ancorar_com_ressalva` | Os quatro nomes vêm da fonte, que o registro permite citar como hipótese de classificação de arquétipos. | A partição em polos e a regra de leitura (H03, H04) são SOSE; nenhum dos dez arquétipos propostos da matriz é ancorado por esta recomendação (#782). |
| XA03 | Autonomia local (#788) | `788:dimension:autonomy` | — | — | `sem_ancora_externa` | Nenhuma fonte do registro define autonomia; MIT CISR não trata direitos de decisão e ISO 37000 trata autoridade formal, que o #788 separa de autonomia observada. | Facetas e escala de autonomia inteiras. |
| XA04 | Estrutura legal, grupos e hierarquias (#787) | `787:kind:legal_entity`, `787:kind:organizational_group`, `787:kind:operating_unit`, `787:relation_type:legal_ownership`, `787:relation_type:control`, `787:relation_type:organizational_membership` | `iso_dis_37014` (watch_only), `ms_d365_org_hierarchies` (illustrative_only) | XM28, XM29, XM30, XM31, XM32 | `sem_ancora_externa` | O registro não tem fonte normativa de hierarquia de entidade jurídica (G03): o draft só é acompanhado e a documentação de produto só ilustra. | Todas as definições de kind, relação e visão do #787 continuam autorais (M01). |
| XA05 | Unidades internas e relações operacionais (#787) | `787:kind:business_unit`, `787:kind:department`, `787:kind:shared_service_unit`, `787:relation_type:operational_responsibility`, `787:relation_type:shared_service_provision` | — | — | `sem_ancora_externa` | Nenhuma fonte do registro trata unidades internas, responsabilidade operacional ou serviços compartilhados. | Os cinco alvos. |
| XA06 | Autoridade, delegação e accountability (#787 delegation, #789) | `787:relation_type:delegation`, `789:role:decision_right`, `789:role:accountability` | `iso_37000_2021` (primary) | XM23, XM24, XM25 | `ancorar_com_ressalva` | Norma de governança citável com ressalva cujo registro lista autoridade e accountability; ancora os nomes, como o #789 já faz. | Modos, classes de decisão, regras e camadas de política do #789; supervisão (XM26) não tem alvo. |
| XA07 | Âncora transversal de processos dos domínios | `sose:contract:domain_definition` | `apqc_pcf_cross_industry_v8_0` (primary) | XM07 | `ancorar_com_ressalva` | Única taxonomia transversal registrada; versão e data verificadas no registro 1.1.0 (G04 fechada), reavaliada sem promoção automática. | Nenhum domínio recebe categoria nem código PCF: termos de uso não lidos (G02); versões setoriais (XM08) não ancoram. |
| XA08 | Domínio `manufacturing` | `matrix:domain:manufacturing` | `isa_95_00_01_2025` (primary), `ascm_scor_ds` (candidate_after_verification) | XM13, XM17, XM18 | `ancorar_com_ressalva` | ISA-95 registrada com designação e ano é citável com ressalva para vocabulário e fronteira de manufatura; SCOR toca a produção só pelo nome de topo e está bloqueado. | IEC 62264 não ancora até entrada com parte e edição (XM19). |
| XA09 | Domínio `telecom` | `matrix:domain:telecom` | `tmf_etom_gb921_v26_0` (candidate_after_verification) | XM20 | `bloqueado_ate_verificacao` | eTOM é o referencial setorial registrado para service providers, mas sem data (G08). | Todo o domínio até a verificação. |
| XA10 | Domínios de serviços financeiros | `matrix:domain:cards_payments`, `matrix:domain:credit_loans` | `bian_service_landscape_v14_0` (primary) | XM21, XM22 | `ancorar_com_ressalva` | BIAN com versão e mês registrados é citável com ressalva e o registro já a indica para estes dois domínios. | Service domain BIAN não vira domínio, componente, processo nem unidade SOSE; `insurance` não é coberto (XA12). |
| XA11 | Domínios de supply chain | `matrix:domain:p2p`, `matrix:domain:order_to_cash`, `matrix:domain:warehouse_fulfillment`, `matrix:domain:logistics` | `ascm_scor_ds` (candidate_after_verification) | XM11, XM12, XM14, XM15 | `bloqueado_ate_verificacao` | SCOR é o referencial funcional registrado para supply chain, mas sem edição nem data (G06). | Os quatro domínios até a verificação; Orchestrate, Plan e Return não têm alvo. |
| XA12 | Domínios sem referencial setorial registrado | `matrix:domain:airports`, `matrix:domain:aviation`, `matrix:domain:construction`, `matrix:domain:energy_utilities`, `matrix:domain:field_service`, `matrix:domain:hospitality`, `matrix:domain:hospitals`, `matrix:domain:insurance`, `matrix:domain:itsm`, `matrix:domain:mro`, `matrix:domain:record_to_report`, `matrix:domain:subscription_saas`, `matrix:domain:transit`, `matrix:domain:warehouse_management` | — | — | `sem_ancora_externa` | O registro #785 não tem referencial setorial para estes domínios; nenhum outro referencial registrado é estendido a setores que não declara. | Os catorze domínios. |
| XA13 | Maturidade de processo PC0–PC6 | `sose:contract:process_maturity` | — | — | `sem_ancora_externa` | A única fonte de maturidade registrada (ISO 37004) é de governança e o registro a exclui de PC0–PC6 (XM27). | Toda a escala PC0–PC6, que é evidência SOSE. |

## 11. Lacunas e follow-ups

### 11.1 Lacunas

| ID | Depende de | Lacuna |
| --- | --- | --- |
| XG01 | — | Verificação na fonte primária só de metadados (registro 1.1.0, G01, G02): toda relação se apoia em nome, escopo ou nível de abstração declarados no registro, nunca no conteúdo da fonte. |
| XG02 | #785 | Não há mapeamento elemento a elemento (códigos, hierarquias, definições): reprodução a verificar (G02) e gates bloqueados de SCOR, eTOM e IEC 62264. |
| XG03 | #785 | Catorze domínios do catálogo não têm referencial setorial no registro (XA12); cobri-los exige novas entradas no #785. |
| XG04 | #789 | O #789 entrou na main pelo PR #863: os alvos `789:*` resolvem contra o snapshot de vocabulário fixado, e o teste confere que a JSON do #789 tem a mesma versão e o mesmo vocabulário. |
| XG05 | — | Não há fonte normativa para estrutura legal nem para unidades internas (registro G03, #787 M01): XA04 e XA05 ficam sem âncora. |
| XG06 | — | As âncoras primárias carregam a ressalva; ISO 37000 tem metadados `declarado_na_issue` (iso.org não foi lido) e a data da ISA-95 não foi verificada. |

### 11.2 Follow-ups (não aplicados nesta entrega)

| ID | Issue | Ação |
| --- | --- | --- |
| XF01 | #788 | Reescrever a lacuna D02 com o resultado do crosswalk: só os nomes dos eixos e dos quatro modelos têm âncora (XA01, XA02); facetas, escalas, polos, observáveis e autonomia não têm fonte no registro e permanecem hipóteses SOSE (XA03). O modelo #788 não é editado aqui. |
| XF02 | #789 | Quando o #789 entrar na main, atualizar a lacuna DRG02 com XA06 e conferir o pino `decision_rights_model`. |
| XF03 | #785 | Verificar fontes primárias para tirar SCOR, eTOM e IEC 62264 de `bloqueado_ate_verificacao` e registrar referenciais para os setores de XA12; depois reavaliar as relações candidatas, sem promoção automática. |
| XF04 | #782 | Ao catalogar arquétipos, citar as âncoras pelas recomendações (XA01, XA02) e nunca por código ou definição externa. |

## 12. Política de versão

- **`crosswalk_versioning`:** SemVer em `crosswalk_version`: MAJOR muda o esquema ou remove conceito, alvo, relação, tipo de relação ou invariante; MINOR adiciona conceito, alvo, relação, recomendação ou contraexemplo; PATCH corrige texto sem mudar semântica.
- **`pins`:** `registry`, `structure_model`, `operating_model` e `decision_rights_model` fixam versões; mudança de gate ou de verificação no registro exige revisar as relações da fonte na mesma entrega, e um MAJOR dos modelos fixados exige revisar os alvos.
- **`gates`:** Nenhuma relação tem gate ou postura acima do registro; quando uma fonte sai de `bloqueado_ate_verificacao`, as relações candidatas são reavaliadas, não promovidas automaticamente.
- **`counterexamples`:** Todo invariante tem pelo menos um contraexemplo que o viola sozinho; remover um invariante exige remover seus contraexemplos na mesma versão MAJOR.
- **`runtime`:** O crosswalk não altera contratos de runtime nem os modelos #787, #788 e #789; adotar uma âncora como requisito exige ADR própria.

## 13. Critérios de aceitação do #786

- **Matriz crosswalk com fonte/versionamento e justificativa de cada relação:** §2 (fonte, gate e verificação de cada entrada do registro `1.1.0`) e §7 (cada relação com gate, postura e justificativa).
- **Relações classificadas como equivalência aproximada, cobertura parcial, complementaridade ou sem correspondência:** §3.1 (tipos `equivalent`, `broader`/`narrower`, `related`, `no_mapping` e a classe da issue de cada um); conceitos sem correspondência em §7.1.
- **Exemplos de mapeamentos incorretos rejeitados:** §9 (contraexemplos executados pelo validador, um invariante cada).
- **Recomendações justificadas sobre quais fontes devem ancorar cada dimensão do metamodelo:** §10 (todo alvo SOSE em exatamente uma recomendação, com status derivado do gate).
- **Cobertura, não cobertura e incompatibilidades:** §4, §7.2 e §8.
