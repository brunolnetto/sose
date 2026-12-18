# Catálogo de referência organizacional (#796)

- **Status:** catálogo de referência (schema / tooling / architecture governance); **não** é PRD, TRD nem ADR, não é API de runtime, não gera `OrganizationDefinition`, não é admissão e não altera DomainCatalog, ProcessManifest nem runtime.
- **Versão do catálogo:** `1.1.0` (esquema `1`, ciclo de vida `draft`; machine-readable: [`organization-reference-catalog.v1.json`](organization-reference-catalog.v1.json)).
- **Fingerprint canônico:** `sha256:525ba0d6cdc616a4df4bd3132b21b2bd22ea90507b21e76f9142d3163adb8ba2`.
- **Rastreamento:** #796 → #783 → #779. Depende de #786–#794: [crosswalk](organization-framework-crosswalk.md) (#786), [modelo estrutural](organization-structure-model.md) (#787), [operating model](organization-operating-model.md) (#788), [direitos de decisão](organization-decision-rights-model.md) (#789), [arquétipos âncora](organization-anchor-archetypes.md) (#790) e [modelos de referência](organization-archetype-models.md) (#791–#794). Usa o [registro de frameworks](organization-reference-frameworks.md) (#785) e a [matriz](canonical-domain-organization-matrix.md). Relacionadas: #795 (falsificação), #797 (reconciliação da matriz e da documentação).
- **Verificação:** `tests/unit/sose/examples/test_organization_reference_catalog.py` contém o validador e o leitor: esquema fechado, ids estáveis e únicos, referências resolvidas nos documentos fixados (pelo `locator` de cada fonte) e em `caminho::símbolo`, endpoints tipados conferidos contra o documento citado (o quadrante é re-derivado pelo leitor do #788 sobre a avaliação principal do modelo #791–#794), versões conferidas com os arquivos, o registro #785 e o histórico, proveniência e compatibilidade de status (gates recalculados pela regra do #785), e nenhum `proposed_archetype` admitido; o catálogo valida sem violação e cada contraexemplo produz exatamente o código que declara. O mesmo módulo calcula a serialização canônica e o fingerprint. `tests/unit/sose/examples/test_organization_reference_catalog_docs.py` renderiza cada tabela e lista deste documento a partir da JSON.
- **Impacto documental:** nenhum documento #785–#794, matriz, contrato ou ADR é editado; o catálogo só os indexa e qualifica.

## 1. Objetivo e fronteira

O catálogo representa, num único arquivo versionado, as **fontes** (externas e documentos SOSE), os **conceitos** (termos dos modelos #787–#789 e domínios SOSE), os **arquétipos** (os quatro modelos âncora), as **relações tipadas** entre eles e as **claims de evidência**. Ele não define nada de novo: cada conceito aponta para o termo do documento que o define, cada arquétipo para a ficha #790 e o modelo #791–#794, e cada relação ou claim para suas fontes — ou é marcada explicitamente como assunção, proposta ou desconhecida, com justificativa.

É um read-model de referência: não é autoridade executável. Nenhum status de arquétipo implica `OrganizationDefinition` admitida; admissão continua exclusiva do runtime de composição ([ADR-0008](decisions/adr-0008-organization-composition-admission.md)), fora deste catálogo.

## 2. Esquema fechado

Todo registro tem exatamente os campos abaixo, todos obrigatórios (listas vazias e `null` são explícitos). Campo fora do esquema é `unknown_field`; campo ausente é `missing_field`; valor de tipo errado é `invalid_value`; id fora do padrão `schema.id_pattern` é `invalid_id`.

| Registro | Coleção | Campo | Tipo |
| --- | --- | --- | --- |
| `source` | `sources` | `id` | `id` |
| `source` | `sources` | `kind` | `enum:source_kinds` |
| `source` | `sources` | `title` | `text` |
| `source` | `sources` | `publisher` | `text` |
| `source` | `sources` | `version` | `version` |
| `source` | `sources` | `version_key` | `nullable_text` |
| `source` | `sources` | `date` | `nullable_text` |
| `source` | `sources` | `locator` | `nullable_text` |
| `source` | `sources` | `use_constraints` | `text` |
| `source` | `sources` | `registry_entry` | `nullable_ref` |
| `source` | `sources` | `recorded_on` | `date` |
| `source` | `sources` | `verification` | `enum:verification_states` |
| `source` | `sources` | `since` | `version` |
| `concept` | `concepts` | `id` | `id` |
| `concept` | `concepts` | `label` | `text` |
| `concept` | `concepts` | `kind` | `enum:concept_kinds` |
| `concept` | `concepts` | `term` | `ref` |
| `concept` | `concepts` | `defined_in` | `id` |
| `concept` | `concepts` | `since` | `version` |
| `archetype` | `archetypes` | `id` | `id` |
| `archetype` | `archetypes` | `label` | `text` |
| `archetype` | `archetypes` | `quadrant` | `ref` |
| `archetype` | `archetypes` | `anchor` | `ref` |
| `archetype` | `archetypes` | `reference_model` | `ref` |
| `archetype` | `archetypes` | `status` | `enum:archetype_statuses` |
| `archetype` | `archetypes` | `admission` | `enum:admission_states` |
| `archetype` | `archetypes` | `organization_definition` | `nullable_text` |
| `archetype` | `archetypes` | `candidate_organization` | `nullable_ref` |
| `archetype` | `archetypes` | `candidate_status` | `text` |
| `archetype` | `archetypes` | `since` | `version` |
| `relation` | `relations` | `id` | `id` |
| `relation` | `relations` | `type` | `enum:relation_types` |
| `relation` | `relations` | `subject` | `ref` |
| `relation` | `relations` | `object` | `ref` |
| `relation` | `relations` | `evidence_status` | `enum:evidence_statuses` |
| `relation` | `relations` | `sources` | `id_set` |
| `relation` | `relations` | `rationale` | `nullable_text` |
| `relation` | `relations` | `since` | `version` |
| `claim` | `claims` | `id` | `id` |
| `claim` | `claims` | `subject` | `ref` |
| `claim` | `claims` | `statement` | `text` |
| `claim` | `claims` | `evidence_status` | `enum:evidence_statuses` |
| `claim` | `claims` | `confidence` | `enum:confidence_levels` |
| `claim` | `claims` | `scope` | `text` |
| `claim` | `claims` | `caveats` | `text_set` |
| `claim` | `claims` | `sources` | `id_set` |
| `claim` | `claims` | `evidence` | `text_set` |
| `claim` | `claims` | `derived_from` | `ref_set` |
| `claim` | `claims` | `rationale` | `nullable_text` |
| `claim` | `claims` | `since` | `version` |
| `gap` | `gaps` | `id` | `id` |
| `gap` | `gaps` | `gap` | `text` |
| `gap` | `gaps` | `subject` | `nullable_ref` |
| `gap` | `gaps` | `since` | `version` |

| Tipo | Regra |
| --- | --- |
| `id` | Identificador estável no padrão `id_pattern`; nunca reutilizado (ver `lifecycle.retired_ids`). |
| `text` | Texto não vazio. |
| `nullable_text` | Texto não vazio ou `null`. |
| `version` | Versão não vazia; `null` ou vazio é `missing_version`. |
| `date` | Data ISO `AAAA-MM-DD`. |
| `ref` | Referência tipada `prefixo:grupo:termo`. |
| `nullable_ref` | Referência tipada ou `null`. |
| `id_set` | Conjunto (ordem irrelevante) de ids de fontes do catálogo. |
| `ref_set` | Conjunto (ordem irrelevante) de referências tipadas. |
| `text_set` | Conjunto (ordem irrelevante) de textos não vazios. |
| `enum:<vocabulário>` | Id de um termo de `vocabularies.<vocabulário>`. |

### 2.1 Gramática de referências

Referências têm a forma `prefixo:grupo:termo`. O prefixo `catalog` aponta para registros do próprio catálogo; os demais resolvem no documento SOSE fixado pela fonte indicada, lido pelo seu `locator`.

| Prefixo | Documento (fonte) | Grupos |
| --- | --- | --- |
| `catalog` | — | `source`, `concept`, `archetype`, `relation`, `claim`, `gap` |
| `785` | `sose_reference_frameworks` | `source` |
| `786` | `sose_framework_crosswalk` | `concept`, `mapping` |
| `787` | `sose_structure_model` | `kind`, `relation_type` |
| `788` | `sose_operating_model` | `dimension`, `archetype` |
| `789` | `sose_decision_rights_model` | `role`, `mode`, `provider_role` |
| `790` | `sose_anchor_archetypes` | `anchor` |
| `models` | `sose_archetype_models` | `model` |
| `matrix` | `sose_domain_matrix` | `domain`, `organization` |

### 2.2 Vocabulários

- **`source_kinds`:** `external_framework` — Fonte externa registrada no #785, citada por `registry_entry`; metadados espelham o registro.; `sose_document` — Documento versionado do repositório SOSE; `version_key` nomeia o campo de versão do arquivo em `locator`.
- **`verification_states`:** `declarado_na_issue` — Metadado declarado na issue #785, não conferido na fonte primária.; `verificado_na_fonte_primaria` — Metadado conferido na fonte primária.; `ausente` — Metadado ausente; registrado como lacuna.; `fixado_por_versao` — Documento SOSE fixado pela versão declarada.
- **`concept_kinds`:** `operating_model_dimension` — Dimensão de operating model (#788).; `operating_model_archetype` — Quadrante de operating model (#788), leitura de referência.; `organizational_unit_kind` — Tipo de unidade organizacional ou identidade (#787).; `structural_relation` — Tipo de relação estrutural tipada (#787).; `decision_mode` — Modo de autoridade de decisão (#789).; `decision_role` — Papel de decisão (#789).; `shared_service_role` — Papel de provedor de serviço compartilhado (#789).; `sose_domain` — Domínio SOSE registrado na matriz e no catálogo executável.
- **`archetype_statuses`:** `proposed_archetype` — Modelo de referência proposto (#790/#791–#794); não é OrganizationDefinition, admissão nem runtime.
- **`admission_states`:** `not_admitted` — Nenhuma OrganizationDefinition admitida corresponde ao registro.; `admitted` — Existe OrganizationDefinition admitida; nunca derivável de um status de arquétipo do catálogo.
- **`catalog_statuses`:** `draft` — Catálogo em construção; IDs já são estáveis.; `active` — Catálogo publicado para leitura por outras entregas.; `deprecated` — Substituído; mantido para proveniência.
- **`confidence_levels`** (sequência, da mais fraca à mais forte): `baixa`, `media`, `alta`

| Tipo | Sujeito | Objeto | Definição |
| --- | --- | --- | --- |
| `classified_as` | `archetype` | `concept:operating_model_archetype` | O arquétipo é lido no quadrante; o leitor do #788 deriva o mesmo quadrante da avaliação principal do modelo de referência. |
| `uses_domain` | `archetype` | `concept:sose_domain` | Mapeamento capacidade × domínio SOSE: o modelo de referência tem capacidade nesse domínio. |
| `decision_allocation` | `archetype` | `concept:decision_mode` | Direito de decisão/autonomia: o modelo de referência aloca decisões nesse modo. |
| `shared_service` | `archetype` | `concept:shared_service_role` | Serviço compartilhado: o modelo de referência declara um provedor nesse papel (serviço compartilhado ou centro de excelência). |
| `distinct_from` | `archetype` | `archetype` | O modelo de referência declara distinção por polo em relação ao outro arquétipo. |
| `framework_mapping` | `concept` | `786:mapping` | Mapeamento do crosswalk #786 cujo alvo é o termo do conceito. |

## 3. Status de evidência e proveniência

Cada relação e claim declara um status. O status determina a proveniência exigida (sem ela: `missing_provenance`) e o que é compatível (caso contrário: `incompatible_status`).

| Status | Rótulo | Aplica-se a | Exige | Proíbe | Tipos de fonte | Confiança máxima | Regra |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `external_reference` | Referência externa normativa/de referência | `claim`, `relation` | `sources` | `evidence`, `derived_from` | `external_framework` | `media` | Toda fonte tem gate `citavel_com_ressalva` no #785 (recalculado pela regra do registro) e, enquanto a fonte não for verificada na primária, a claim carrega a ressalva do crosswalk; em relação de crosswalk, o mapeamento sustenta claim e sua fonte está entre as fontes. |
| `sose_executable` | Evidência executável SOSE | `claim` | `sources`, `evidence` | `derived_from` | `sose_document` | `alta` | Cita `caminho::símbolo` existentes com pelo menos um teste e declara o escopo em que vale. |
| `observed` | Observado em documento SOSE | `claim`, `relation` | `sources` | `evidence`, `derived_from` | `sose_document` | `alta` | Registrado num documento SOSE versionado; não é comportamento executável. |
| `inferable` | Inferível | `claim` | `derived_from` | `evidence` | `sose_document` | `alta` | Deriva só de claims `external_reference`, `sose_executable`, `observed` ou `inferable`, sem ciclo, e não excede a menor confiança delas. |
| `assumed` | Assunção SOSE | `claim`, `relation` | `rationale` | `evidence`, `derived_from` | `external_framework`, `sose_document` | `media` | Decisão autoral explícita com justificativa; fontes só contextualizam. |
| `proposed` | Proposta / hipótese | `claim`, `relation` | `rationale` | `evidence`, `derived_from` | `external_framework`, `sose_document` | `media` | Hipótese pendente de falsificação ou verificação, com justificativa. |
| `unknown` | Desconhecido | `claim` | `rationale` | `sources`, `evidence`, `derived_from` | — | `baixa` | Lacuna explícita: nada a citar, confiança baixa e justificativa do porquê. |

## 4. Fontes

Fontes externas espelham o registro #785 (título, publicador, edição, data, URL, restrições de uso, data do snapshot e verificação) e só entram com edição declarada; as demais ficam na lacuna `gap_missing_edition`. Documentos SOSE são fixados pela versão lida do próprio arquivo (`version_key`).

| Fonte | Tipo | Título | Publicador | Versão | Data | Localizador | Entrada #785 | Verificação |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `mit_cisr_operating_models_2005` | `external_framework` | Forget Strategy: Focus IT on Your Operating Model | MIT CISR | `publicação de 2005 (sem número de versão)` | `2005-12-09` | https://cisr.mit.edu/publication/2005_12_3C_OperatingModels | `785:source:mit_cisr_operating_models_2005` | `verificado_na_fonte_primaria` |
| `apqc_pcf_cross_industry_v8_0` | `external_framework` | Process Classification Framework (PCF), Cross-Industry | APQC | `v8.0` | `2026-02-27` | https://www.apqc.org/process-frameworks | `785:source:apqc_pcf_cross_industry_v8_0` | `verificado_na_fonte_primaria` |
| `isa_95_00_01_2025` | `external_framework` | ANSI/ISA-95.00.01-2025 (IEC 62264-1 Mod), Enterprise-Control System Integration − Part 1: Models and Terminology | ISA (aprovação ANSI indicada pelo prefixo da designação) | `ANSI/ISA-95.00.01-2025` | `2025` | https://www.isa.org/standards-and-publications/isa-standards/isa-95-standard | `785:source:isa_95_00_01_2025` | `verificado_na_fonte_primaria` |
| `tmf_etom_gb921_v26_0` | `external_framework` | Business Process Framework (eTOM), GB921 Suite | TM Forum | `v26.0` | — | https://www.tmforum.org/resources/collection/gb921-business-process-framework-etom-suite-v26-0/ | `785:source:tmf_etom_gb921_v26_0` | `declarado_na_issue` |
| `bian_service_landscape_v14_0` | `external_framework` | BIAN Service Landscape | BIAN | `v14.0` | `2026-02` | https://bian.org/deliverables/service-landscape/ | `785:source:bian_service_landscape_v14_0` | `verificado_na_fonte_primaria` |
| `iso_37000_2021` | `external_framework` | ISO 37000:2021 (orientação de governança de organizações; título oficial a verificar) | ISO | `ISO 37000:2021` | `2021` | https://www.iso.org/standard/65036.html | `785:source:iso_37000_2021` | `declarado_na_issue` |
| `iso_37004_2023` | `external_framework` | ISO 37004:2023 (modelo de maturidade de governança; título oficial a verificar) | ISO | `ISO 37004:2023` | `2023` | — | `785:source:iso_37004_2023` | `declarado_na_issue` |
| `iso_dis_37014` | `external_framework` | ISO/DIS 37014 (grupos controlados de entidades organizacionais; título oficial a verificar) | ISO | `DIS (Draft International Standard), em desenvolvimento` | — | — | `785:source:iso_dis_37014` | `declarado_na_issue` |
| `ms_d365_org_hierarchies` | `external_framework` | Plan your organizational hierarchy (Dynamics 365 Finance & Operations, Microsoft Learn) | Microsoft | `documentação online contínua, sem número de versão` | `2026-09-01` | https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/plan-organizational-hierarchy | `785:source:ms_d365_org_hierarchies` | `verificado_na_fonte_primaria` |
| `sose_reference_frameworks` | `sose_document` | Registro de frameworks externos de referência (#785) | SOSE | `1.1.0` | — | docs/architecture/organization-reference-frameworks.v1.json | — | `fixado_por_versao` |
| `sose_framework_crosswalk` | `sose_document` | Crosswalk de frameworks organizacionais (#786) | SOSE | `1.0.0` | — | docs/architecture/organization-framework-crosswalk.v1.json | — | `fixado_por_versao` |
| `sose_structure_model` | `sose_document` | Modelo estrutural de unidades e relações organizacionais (#787) | SOSE | `1.0.0` | — | docs/architecture/organization-structure-model.v1.json | — | `fixado_por_versao` |
| `sose_operating_model` | `sose_document` | Dimensões de operating model (#788) | SOSE | `1.0.0` | — | docs/architecture/organization-operating-model.v1.json | — | `fixado_por_versao` |
| `sose_decision_rights_model` | `sose_document` | Modelo de direitos de decisão (#789) | SOSE | `1.0.0` | — | docs/architecture/organization-decision-rights-model.v1.json | — | `fixado_por_versao` |
| `sose_anchor_archetypes` | `sose_document` | Seleção de arquétipos âncora (#790) | SOSE | `1.0.0` | — | docs/architecture/organization-anchor-archetypes.v1.json | — | `fixado_por_versao` |
| `sose_archetype_models` | `sose_document` | Modelos de referência dos arquétipos âncora (#791–#794) | SOSE | `1.0.0` | — | docs/architecture/organization-archetype-models.v1.json | — | `fixado_por_versao` |
| `sose_archetype_falsification` | `sose_document` | Cenários comparativos de falsificação dos arquétipos | SOSE | `1.0.0` | — | docs/architecture/organization-archetype-falsification.v1.json | — | `fixado_por_versao` |
| `sose_domain_matrix` | `sose_document` | Matriz canônicos × domínios × organizações | SOSE | `1` | — | docs/architecture/canonical-domain-organization-matrix.v1.json | — | `fixado_por_versao` |

## 5. Conceitos

| Conceito | Rótulo | Tipo | Termo | Definido em |
| --- | --- | --- | --- | --- |
| `dim_integration` | Integração de processos | `operating_model_dimension` | `788:dimension:integration` | `sose_operating_model` |
| `dim_standardization` | Padronização de processos | `operating_model_dimension` | `788:dimension:standardization` | `sose_operating_model` |
| `dim_autonomy` | Autonomia local | `operating_model_dimension` | `788:dimension:autonomy` | `sose_operating_model` |
| `quadrant_unification` | Quadrante Unification | `operating_model_archetype` | `788:archetype:unification` | `sose_operating_model` |
| `quadrant_coordination` | Quadrante Coordination | `operating_model_archetype` | `788:archetype:coordination` | `sose_operating_model` |
| `quadrant_replication` | Quadrante Replication | `operating_model_archetype` | `788:archetype:replication` | `sose_operating_model` |
| `quadrant_diversification` | Quadrante Diversification | `operating_model_archetype` | `788:archetype:diversification` | `sose_operating_model` |
| `unit_legal_entity` | Entidade legal | `organizational_unit_kind` | `787:kind:legal_entity` | `sose_structure_model` |
| `unit_organizational_group` | Grupo organizacional | `organizational_unit_kind` | `787:kind:organizational_group` | `sose_structure_model` |
| `unit_operating_unit` | Unidade operacional | `organizational_unit_kind` | `787:kind:operating_unit` | `sose_structure_model` |
| `unit_shared_service_unit` | Unidade de serviço compartilhado | `organizational_unit_kind` | `787:kind:shared_service_unit` | `sose_structure_model` |
| `structure_control` | Controle | `structural_relation` | `787:relation_type:control` | `sose_structure_model` |
| `structure_delegation` | Delegação | `structural_relation` | `787:relation_type:delegation` | `sose_structure_model` |
| `structure_shared_service_provision` | Provisão de serviço compartilhado | `structural_relation` | `787:relation_type:shared_service_provision` | `sose_structure_model` |
| `mode_central` | Autoridade central | `decision_mode` | `789:mode:central` | `sose_decision_rights_model` |
| `mode_delegated` | Autoridade delegada | `decision_mode` | `789:mode:delegated` | `sose_decision_rights_model` |
| `mode_local` | Autoridade local | `decision_mode` | `789:mode:local` | `sose_decision_rights_model` |
| `mode_joint` | Autoridade conjunta | `decision_mode` | `789:mode:joint` | `sose_decision_rights_model` |
| `role_decision_right` | Direito de decisão | `decision_role` | `789:role:decision_right` | `sose_decision_rights_model` |
| `role_accountability` | Accountability | `decision_role` | `789:role:accountability` | `sose_decision_rights_model` |
| `provider_shared_service` | Serviço compartilhado (provedor) | `shared_service_role` | `789:provider_role:shared_service` | `sose_decision_rights_model` |
| `provider_center_of_excellence` | Centro de excelência (provedor) | `shared_service_role` | `789:provider_role:center_of_excellence` | `sose_decision_rights_model` |
| `domain_order_to_cash` | Domínio order_to_cash | `sose_domain` | `matrix:domain:order_to_cash` | `sose_domain_matrix` |
| `domain_warehouse_fulfillment` | Domínio warehouse_fulfillment | `sose_domain` | `matrix:domain:warehouse_fulfillment` | `sose_domain_matrix` |
| `domain_warehouse_management` | Domínio warehouse_management | `sose_domain` | `matrix:domain:warehouse_management` | `sose_domain_matrix` |
| `domain_logistics` | Domínio logistics | `sose_domain` | `matrix:domain:logistics` | `sose_domain_matrix` |
| `domain_cards_payments` | Domínio cards_payments | `sose_domain` | `matrix:domain:cards_payments` | `sose_domain_matrix` |
| `domain_p2p` | Domínio p2p | `sose_domain` | `matrix:domain:p2p` | `sose_domain_matrix` |
| `domain_record_to_report` | Domínio record_to_report | `sose_domain` | `matrix:domain:record_to_report` | `sose_domain_matrix` |
| `domain_manufacturing` | Domínio manufacturing | `sose_domain` | `matrix:domain:manufacturing` | `sose_domain_matrix` |
| `domain_hospitality` | Domínio hospitality | `sose_domain` | `matrix:domain:hospitality` | `sose_domain_matrix` |
| `domain_insurance` | Domínio insurance | `sose_domain` | `matrix:domain:insurance` | `sose_domain_matrix` |

## 6. Arquétipos

Os quatro arquétipos são `proposed_archetype`, `not_admitted` e sem `OrganizationDefinition`. O caso candidato espelha o modelo #791–#794 (`mirror_mismatch` se divergir) e, na matriz, é template com componentes `unbound_template`: sem owner, não há definição admissível.

| Arquétipo | Rótulo | Quadrante | Âncora | Modelo de referência | Status | Admissão | OrganizationDefinition | Caso candidato |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `archetype_unification` | Organização integrada (Unification) | `catalog:concept:quadrant_unification` | `790:anchor:anchor_unification` | `models:model:model_unification` | `proposed_archetype` | `not_admitted` | — | `matrix:organization:trading_company` (`candidato_parcial`) |
| `archetype_coordination` | Grupo federado (Coordination) | `catalog:concept:quadrant_coordination` | `790:anchor:anchor_coordination` | `models:model:model_coordination` | `proposed_archetype` | `not_admitted` | — | `matrix:organization:industrial_manufacturer` (`condicional`) |
| `archetype_replication` | Rede replicada (Replication) | `catalog:concept:quadrant_replication` | `790:anchor:anchor_replication` | `models:model:model_replication` | `proposed_archetype` | `not_admitted` | — | `matrix:organization:hospitality_operator` (`condicional`) |
| `archetype_diversification` | Holding diversificada (Diversification) | `catalog:concept:quadrant_diversification` | `790:anchor:anchor_diversification` | `models:model:model_diversification` | `proposed_archetype` | `not_admitted` | — | — (`condicional`) |

## 7. Relações tipadas

| Relação | Tipo | Sujeito | Objeto | Status | Fontes | Justificativa |
| --- | --- | --- | --- | --- | --- | --- |
| `unification_quadrant` | `classified_as` | `catalog:archetype:archetype_unification` | `catalog:concept:quadrant_unification` | `assumed` | `sose_operating_model`, `sose_archetype_models` | A leitura de quadrante é a hipótese H03 do #788 aplicada à avaliação principal do modelo de referência; o nome vem da fonte, a combinação de polos é leitura SOSE. |
| `unification_uses_order_to_cash` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_order_to_cash` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_cards_payments` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_cards_payments` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_warehouse_fulfillment` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_warehouse_fulfillment` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_warehouse_management` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_warehouse_management` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_logistics` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_logistics` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_p2p` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_p2p` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_uses_record_to_report` | `uses_domain` | `catalog:archetype:archetype_unification` | `catalog:concept:domain_record_to_report` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `unification_decides_central` | `decision_allocation` | `catalog:archetype:archetype_unification` | `catalog:concept:mode_central` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `unification_decides_delegated` | `decision_allocation` | `catalog:archetype:archetype_unification` | `catalog:concept:mode_delegated` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `unification_decides_local` | `decision_allocation` | `catalog:archetype:archetype_unification` | `catalog:concept:mode_local` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `unification_provider_shared_service` | `shared_service` | `catalog:archetype:archetype_unification` | `catalog:concept:provider_shared_service` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Provedor do modelo de referência: executa para as consumidoras sem ser dono nem controlador (#789). |
| `unification_distinct_coordination` | `distinct_from` | `catalog:archetype:archetype_unification` | `catalog:archetype:archetype_coordination` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `unification_distinct_replication` | `distinct_from` | `catalog:archetype:archetype_unification` | `catalog:archetype:archetype_replication` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `coordination_quadrant` | `classified_as` | `catalog:archetype:archetype_coordination` | `catalog:concept:quadrant_coordination` | `assumed` | `sose_operating_model`, `sose_archetype_models` | A leitura de quadrante é a hipótese H03 do #788 aplicada à avaliação principal do modelo de referência; o nome vem da fonte, a combinação de polos é leitura SOSE. |
| `coordination_uses_manufacturing` | `uses_domain` | `catalog:archetype:archetype_coordination` | `catalog:concept:domain_manufacturing` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `coordination_uses_p2p` | `uses_domain` | `catalog:archetype:archetype_coordination` | `catalog:concept:domain_p2p` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `coordination_uses_warehouse_management` | `uses_domain` | `catalog:archetype:archetype_coordination` | `catalog:concept:domain_warehouse_management` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `coordination_uses_order_to_cash` | `uses_domain` | `catalog:archetype:archetype_coordination` | `catalog:concept:domain_order_to_cash` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `coordination_uses_logistics` | `uses_domain` | `catalog:archetype:archetype_coordination` | `catalog:concept:domain_logistics` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `coordination_decides_central` | `decision_allocation` | `catalog:archetype:archetype_coordination` | `catalog:concept:mode_central` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `coordination_decides_joint` | `decision_allocation` | `catalog:archetype:archetype_coordination` | `catalog:concept:mode_joint` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `coordination_decides_local` | `decision_allocation` | `catalog:archetype:archetype_coordination` | `catalog:concept:mode_local` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `coordination_provider_shared_service` | `shared_service` | `catalog:archetype:archetype_coordination` | `catalog:concept:provider_shared_service` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Provedor do modelo de referência: executa para as consumidoras sem ser dono nem controlador (#789). |
| `coordination_distinct_unification` | `distinct_from` | `catalog:archetype:archetype_coordination` | `catalog:archetype:archetype_unification` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `coordination_distinct_diversification` | `distinct_from` | `catalog:archetype:archetype_coordination` | `catalog:archetype:archetype_diversification` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `replication_quadrant` | `classified_as` | `catalog:archetype:archetype_replication` | `catalog:concept:quadrant_replication` | `assumed` | `sose_operating_model`, `sose_archetype_models` | A leitura de quadrante é a hipótese H03 do #788 aplicada à avaliação principal do modelo de referência; o nome vem da fonte, a combinação de polos é leitura SOSE. |
| `replication_uses_hospitality` | `uses_domain` | `catalog:archetype:archetype_replication` | `catalog:concept:domain_hospitality` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `replication_uses_warehouse_management` | `uses_domain` | `catalog:archetype:archetype_replication` | `catalog:concept:domain_warehouse_management` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `replication_uses_p2p` | `uses_domain` | `catalog:archetype:archetype_replication` | `catalog:concept:domain_p2p` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `replication_uses_cards_payments` | `uses_domain` | `catalog:archetype:archetype_replication` | `catalog:concept:domain_cards_payments` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `replication_decides_central` | `decision_allocation` | `catalog:archetype:archetype_replication` | `catalog:concept:mode_central` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `replication_decides_local` | `decision_allocation` | `catalog:archetype:archetype_replication` | `catalog:concept:mode_local` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `replication_provider_center_of_excellence` | `shared_service` | `catalog:archetype:archetype_replication` | `catalog:concept:provider_center_of_excellence` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Provedor do modelo de referência: executa para as consumidoras sem ser dono nem controlador (#789). |
| `replication_provider_shared_service` | `shared_service` | `catalog:archetype:archetype_replication` | `catalog:concept:provider_shared_service` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Provedor do modelo de referência: executa para as consumidoras sem ser dono nem controlador (#789). |
| `replication_distinct_unification` | `distinct_from` | `catalog:archetype:archetype_replication` | `catalog:archetype:archetype_unification` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `replication_distinct_diversification` | `distinct_from` | `catalog:archetype:archetype_replication` | `catalog:archetype:archetype_diversification` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `diversification_quadrant` | `classified_as` | `catalog:archetype:archetype_diversification` | `catalog:concept:quadrant_diversification` | `assumed` | `sose_operating_model`, `sose_archetype_models` | A leitura de quadrante é a hipótese H03 do #788 aplicada à avaliação principal do modelo de referência; o nome vem da fonte, a combinação de polos é leitura SOSE. |
| `diversification_uses_insurance` | `uses_domain` | `catalog:archetype:archetype_diversification` | `catalog:concept:domain_insurance` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `diversification_uses_manufacturing` | `uses_domain` | `catalog:archetype:archetype_diversification` | `catalog:concept:domain_manufacturing` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `diversification_uses_order_to_cash` | `uses_domain` | `catalog:archetype:archetype_diversification` | `catalog:concept:domain_order_to_cash` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `diversification_uses_record_to_report` | `uses_domain` | `catalog:archetype:archetype_diversification` | `catalog:concept:domain_record_to_report` | `assumed` | `sose_archetype_models` | Mapeamento capacidade × domínio SOSE declarado no modelo de referência; o status de cada capacidade (demonstrated/modeled/desired) fica no modelo, não nesta relação. |
| `diversification_decides_central` | `decision_allocation` | `catalog:archetype:archetype_diversification` | `catalog:concept:mode_central` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `diversification_decides_local` | `decision_allocation` | `catalog:archetype:archetype_diversification` | `catalog:concept:mode_local` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Alocação de direito de decisão do modelo de referência sintético, validada pelo #789; não descreve uma organização real. |
| `diversification_provider_shared_service` | `shared_service` | `catalog:archetype:archetype_diversification` | `catalog:concept:provider_shared_service` | `assumed` | `sose_archetype_models`, `sose_decision_rights_model` | Provedor do modelo de referência: executa para as consumidoras sem ser dono nem controlador (#789). |
| `diversification_distinct_coordination` | `distinct_from` | `catalog:archetype:archetype_diversification` | `catalog:archetype:archetype_coordination` | `assumed` | `sose_archetype_models`, `sose_anchor_archetypes` | Distinção por polo declarada no modelo de referência e re-derivada pelo leitor do #788. |
| `integration_cisr` | `framework_mapping` | `catalog:concept:dim_integration` | `786:mapping:XM01` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `standardization_cisr` | `framework_mapping` | `catalog:concept:dim_standardization` | `786:mapping:XM02` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `diversification_cisr` | `framework_mapping` | `catalog:concept:quadrant_diversification` | `786:mapping:XM03` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `coordination_cisr` | `framework_mapping` | `catalog:concept:quadrant_coordination` | `786:mapping:XM04` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `replication_cisr` | `framework_mapping` | `catalog:concept:quadrant_replication` | `786:mapping:XM05` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `unification_cisr` | `framework_mapping` | `catalog:concept:quadrant_unification` | `786:mapping:XM06` | `external_reference` | `mit_cisr_operating_models_2005` | — |
| `order_to_cash_scor` | `framework_mapping` | `catalog:concept:domain_order_to_cash` | `786:mapping:XM11` | `proposed` | — | SCOR DS não tem edição nem data declaradas no registro #785 e fica fora deste catálogo (lacuna); o mapeamento do crosswalk é candidata bloqueada até a verificação. |
| `manufacturing_isa95` | `framework_mapping` | `catalog:concept:domain_manufacturing` | `786:mapping:XM18` | `external_reference` | `isa_95_00_01_2025` | — |
| `cards_payments_bian` | `framework_mapping` | `catalog:concept:domain_cards_payments` | `786:mapping:XM21` | `external_reference` | `bian_service_landscape_v14_0` | — |
| `decision_right_iso37000` | `framework_mapping` | `catalog:concept:role_decision_right` | `786:mapping:XM24` | `external_reference` | `iso_37000_2021` | — |
| `accountability_iso37000` | `framework_mapping` | `catalog:concept:role_accountability` | `786:mapping:XM25` | `external_reference` | `iso_37000_2021` | — |
| `organizational_group_iso37014` | `framework_mapping` | `catalog:concept:unit_organizational_group` | `786:mapping:XM28` | `proposed` | `iso_dis_37014` | ISO/DIS 37014 é draft: só acompanhamento (`acompanhamento_de_draft`), nunca citado como norma. |
| `legal_entity_d365` | `framework_mapping` | `catalog:concept:unit_legal_entity` | `786:mapping:XM30` | `assumed` | `ms_d365_org_hierarchies` | Documentação de implementação: só ilustra a distinção entre entidade legal e unidade; não sustenta claim normativo. |

## 8. Claims de evidência

| Claim | Sujeito | Afirmação | Status | Confiança | Escopo | Ressalvas | Proveniência |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `claim_cisr_axes` | `catalog:concept:dim_integration` | Integração de processos e padronização de processos são os dois eixos nomeados pela tipologia de operating models do MIT CISR. | `external_reference` | `media` | Nomes dos eixos; não as facetas, escalas, polos nem limiares do #788. | metadados não verificados na fonte primária | fontes: `mit_cisr_operating_models_2005` |
| `claim_cisr_quadrants` | `catalog:source:mit_cisr_operating_models_2005` | A fonte nomeia quatro operating models: Unification, Coordination, Replication e Diversification. | `external_reference` | `media` | Nomes dos quatro modelos; a combinação de polos de cada quadrante é leitura SOSE (H03). | metadados não verificados na fonte primária | fontes: `mit_cisr_operating_models_2005` |
| `claim_isa95_manufacturing` | `catalog:relation:manufacturing_isa95` | O vocabulário de manufatura do ISA-95 é mais amplo que o domínio SOSE manufacturing. | `external_reference` | `media` | Relação de cobertura entre vocabulários; não importa a hierarquia nem os modelos da norma. | metadados não verificados na fonte primária | fontes: `isa_95_00_01_2025` |
| `claim_bian_cards_payments` | `catalog:relation:cards_payments_bian` | O BIAN Service Landscape cobre mais do que o domínio SOSE cards_payments. | `external_reference` | `media` | Cobertura parcial; nenhum service domain do BIAN é copiado. | metadados não verificados na fonte primária | fontes: `bian_service_landscape_v14_0` |
| `claim_iso37000_authority` | `catalog:relation:decision_right_iso37000` | A noção de autoridade da ISO 37000 se relaciona ao papel decision_right do #789. | `external_reference` | `media` | Relação conceitual de governança; o modelo #789 permanece autoral. | metadados não verificados na fonte primária | fontes: `iso_37000_2021` |
| `claim_trading_flow` | `catalog:archetype:archetype_unification` | O pedido O2C compõe-se com fulfillment, estoque do WM e logística num único fluxo correlacionado. | `sose_executable` | `alta` | entre componentes de domínio | Integração entre componentes de domínio de um único owner, não entre unidades #787. | fontes: `sose_archetype_models`, `sose_domain_matrix`<br>evidência: `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_composes_domains_with_warehouse_owned_stock`, `tests/integration/sose/composition/test_trading_company_customer_path.py::test_customer_demand_path_preserves_boundary_and_domain_causality`, `src/sose/composition/trading_company_customer.py::run_customer_demand_path` |
| `claim_consolidation` | `catalog:archetype:archetype_diversification` | A consolidação é projeção somente-leitura sobre lançamentos e soma cada componente uma vez, com proveniência; não cria estado operacional agregado. | `sose_executable` | `alta` | entre componentes de um owner SOSE; não entre subsidiárias #787 | Consolidação somente leitura; não demonstra controle societário entre subsidiárias. | fontes: `sose_archetype_models`<br>evidência: `tests/unit/sose/accounting/test_accounting_financial_report.py::test_consolidation_is_read_only_and_deterministic`, `tests/unit/sose/accounting/test_accounting_financial_report.py::test_owner_adds_each_component_once_and_keeps_provenance`, `src/sose/accounting/consolidate.py::consolidate` |
| `claim_matrix_not_admission` | `catalog:source:sose_domain_matrix` | A matriz declara que templates de organização não são admissão nem OrganizationDefinition assinada (`governance.not_an_admission`). | `observed` | `alta` | Governança da matriz na versão fixada. | — | fontes: `sose_domain_matrix` |
| `claim_matrix_templates_inconclusive` | `catalog:source:sose_domain_matrix` | Na revisão `1.1.0` (`matrix_version`), a matriz reclassifica suas dez organizações como templates de composição de domínios com leitura `inconclusive` pelo critério `single_unit` do #795: nenhum componente está vinculado a unidade #787. | `observed` | `alta` | Organizações da matriz na revisão `1.1.0`. | Reclassificação documental: não cria OrganizationDefinition nem altera as disposições do #790. | fontes: `sose_domain_matrix`, `sose_archetype_falsification` |
| `claim_archetypes_not_executable` | `catalog:archetype:archetype_coordination` | Os arquétipos âncora são templates de referência não executáveis: não geram OrganizationDefinition nem admissão. | `observed` | `alta` | Governança da seleção #790 e dos modelos #791–#794. | — | fontes: `sose_anchor_archetypes`, `sose_archetype_models` |
| `claim_unification_coupled` | `catalog:archetype:archetype_unification` | No modelo de referência Unification, a falha de uma unidade alcança outra unidade pelas dependências declaradas. | `observed` | `alta` | modelo de referência sintético; não é evidência empírica sobre organizações reais | — | fontes: `sose_archetype_models` |
| `claim_replication_uncoupled` | `catalog:archetype:archetype_replication` | No modelo de referência Replication, nenhuma unidade está no raio de falha de outra. | `observed` | `alta` | modelo de referência sintético; não é evidência empírica sobre organizações reais | — | fontes: `sose_archetype_models` |
| `claim_integration_splits_coupling` | `catalog:concept:dim_integration` | Nos modelos de referência, o polo de integração separa unidades acopladas (Unification) de unidades desacopladas (Replication). | `inferable` | `media` | modelo de referência sintético; não é evidência empírica sobre organizações reais | Inferência sobre dois modelos sintéticos; não generaliza para organizações reais. | deriva de: `catalog:claim:claim_unification_coupled`, `catalog:claim:claim_replication_uncoupled` |
| `claim_facets_authorial` | `catalog:concept:dim_integration` | As facetas de integração, padronização e autonomia são decomposição autoral SOSE. | `assumed` | `media` | Hipótese H01 do #788. | — | fontes: `sose_operating_model`<br>justificativa: Nenhuma fonte do registro #785 define as facetas; o #788 as declara como hipótese SOSE. |
| `claim_coordination_candidate` | `catalog:archetype:archetype_coordination` | Um grupo industrial com supply chain integrado e execução local heterogênea é candidato condicional a Coordination. | `proposed` | `baixa` | Caso candidato do modelo #792. | — | fontes: `sose_archetype_models`<br>justificativa: Só se as plantas dependerem de cadastro, planejamento ou fluxo comuns com processos próprios; nenhuma empresa real é tomada como réplica fiel. |
| `claim_scor_order` | `catalog:relation:order_to_cash_scor` | O processo Order do SCOR se relaciona ao domínio SOSE order_to_cash. | `proposed` | `baixa` | Candidata bloqueada até verificação da fonte. | — | justificativa: SCOR DS está fora do catálogo por falta de edição declarada (lacuna gap_missing_edition). |
| `claim_cisr_terms_of_use` | `catalog:source:mit_cisr_operating_models_2005` | Os termos de acesso e licença da publicação MIT CISR 2005 não são conhecidos. | `unknown` | `baixa` | Metadados de acesso da fonte. | — | justificativa: O registro #785 declara o acesso como "a verificar"; nenhuma URL foi acessada. |

## 9. Códigos de rejeição

O validador aplica primeiro o esquema (`unknown_field`, `missing_field`, `invalid_value`, `invalid_id`, `missing_version`) e a unicidade de ids, e só então as regras semânticas, de modo que cada contraexemplo produz exatamente um código.

| Código | Regra |
| --- | --- |
| `unknown_field` | Esquema fechado: nenhum campo fora do declarado em `schema.records` (nem chave de topo fora das do catálogo). |
| `missing_field` | Todo campo declarado está presente (listas vazias e `null` são explícitos). |
| `invalid_value` | Cada valor tem o tipo do campo; enums só aceitam termos do vocabulário; `version_key`/`registry_entry` seguem o tipo da fonte. |
| `invalid_id` | Ids seguem `schema.id_pattern`. |
| `duplicate_id` | Ids são únicos em todo o catálogo e ids aposentados nunca são reutilizados. |
| `unresolved_ref` | Toda referência resolve: prefixo e grupo da gramática, termo existente no documento fixado, `caminho::símbolo` existente. |
| `type_mismatch` | Endpoints tipados concordam: tipo de conceito × grupo do termo e documento que o define, sujeito/objeto de cada tipo de relação, e o que a relação afirma existe no documento citado. |
| `missing_version` | Versão do catálogo, de cada fonte e o `since` de cada registro são declarados. |
| `version_mismatch` | Versões concordam: documento SOSE × arquivo, fonte externa × edição do #785, histórico × `catalog_version`, `since` ∈ histórico. |
| `unsupported_schema` | `schema_version` é lido por este validador e listado em `lifecycle.reader_schema_versions`. |
| `mirror_mismatch` | Campos espelhados (metadados do #785, caso candidato do modelo #791–#794) são iguais à origem. |
| `missing_provenance` | Claim ou relação traz a proveniência que seu status exige (fontes, evidência, derivação ou justificativa). |
| `incompatible_status` | Status de evidência compatível com o registro: aplica-se ao tipo, campos proibidos vazios, tipos de fonte, gate e ressalva, confiança máxima, derivação. |
| `proposed_as_admitted` | Um `proposed_archetype` nunca é admitido nem aponta OrganizationDefinition; admissão não se deriva do catálogo. |

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `smuggled_organization_definitions` | `unknown_field` | Uma lista de OrganizationDefinition é anexada ao topo do catálogo. |
| `unknown_claim_field` | `unknown_field` | Uma claim ganha um campo `admitted` fora do esquema. |
| `claim_without_scope` | `missing_field` | A claim perde o campo `scope`. |
| `status_outside_vocabulary` | `invalid_value` | Uma relação usa um status de evidência fora do vocabulário. |
| `sose_document_without_version_key` | `invalid_value` | Um documento SOSE perde `version_key`, de que depende a verificação de versão. |
| `unstable_id` | `invalid_id` | Um conceito recebe id com maiúscula e espaço. |
| `duplicate_record_id` | `duplicate_id` | Uma lacuna reutiliza o id de uma claim. |
| `retired_id_reused` | `duplicate_id` | Um id aposentado volta a ser usado. |
| `broken_catalog_reference` | `unresolved_ref` | Uma claim inferível deriva de uma claim inexistente. |
| `broken_upstream_term` | `unresolved_ref` | Um conceito aponta para um tipo de unidade que o #787 não define. |
| `unknown_evidence_symbol` | `unresolved_ref` | Uma evidência executável cita um símbolo inexistente. |
| `relation_object_wrong_kind` | `type_mismatch` | Uma relação `uses_domain` aponta para um modo de decisão. |
| `concept_kind_wrong_group` | `type_mismatch` | Um conceito de domínio aponta para uma dimensão do #788. |
| `domain_not_in_reference_model` | `type_mismatch` | Replication passa a usar um domínio sem capacidade no seu modelo de referência. |
| `quadrant_not_read` | `type_mismatch` | O arquétipo Replication é classificado em Unification, que o leitor do #788 não deriva. |
| `mapping_for_other_term` | `type_mismatch` | O conceito de integração é mapeado para o mapeamento do crosswalk da padronização. |
| `catalog_without_version` | `missing_version` | O catálogo perde `catalog_version`. |
| `source_without_version` | `missing_version` | Uma fonte externa perde a versão. |
| `record_without_since` | `missing_version` | Um arquétipo perde `since`. |
| `stale_document_version` | `version_mismatch` | O documento do #788 é declarado numa versão diferente da do arquivo. |
| `edition_differs_from_registry` | `version_mismatch` | A edição de uma fonte externa difere da edição do #785. |
| `history_behind_catalog` | `version_mismatch` | `catalog_version` sobe sem entrada no histórico. |
| `unreadable_schema` | `unsupported_schema` | O catálogo declara um `schema_version` que o validador não lê. |
| `title_differs_from_registry` | `mirror_mismatch` | O título de uma fonte externa diverge do #785. |
| `candidate_promoted` | `mirror_mismatch` | O caso candidato do Unification aparece promovido em relação ao modelo #791. |
| `external_claim_without_source` | `missing_provenance` | Uma claim de referência externa perde todas as fontes. |
| `assumption_without_rationale` | `missing_provenance` | Uma relação assumida perde a justificativa que a marca como assunção. |
| `executable_without_evidence` | `missing_provenance` | Uma claim executável perde a evidência. |
| `blocked_source_as_reference` | `incompatible_status` | Uma claim externa cita uma fonte com gate `bloqueado_ate_verificacao`. |
| `draft_mapping_as_reference` | `incompatible_status` | O mapeamento do draft ISO/DIS 37014 é promovido a referência externa. |
| `external_without_caveat` | `incompatible_status` | Uma claim externa de fonte não verificada perde a ressalva. |
| `hypothesis_with_high_confidence` | `incompatible_status` | Uma proposta declara confiança alta. |
| `inference_from_assumption` | `incompatible_status` | Uma claim inferível deriva de uma assunção. |
| `executable_without_test` | `incompatible_status` | Uma claim executável cita só código de produção. |
| `unknown_with_source` | `incompatible_status` | Uma claim desconhecida cita fonte. |
| `history_entry_without_date` | `invalid_value` | Uma entrada do histórico de versões perde a data. |
| `catalog_version_not_semver` | `invalid_value` | `catalog_version` deixa de ser SemVer. |
| `claim_about_upstream_term` | `type_mismatch` | Uma claim tem como sujeito um termo do #788 em vez de um registro do catálogo. |
| `concept_defined_by_external_source` | `type_mismatch` | Um conceito SOSE é declarado como definido pela fonte externa. |
| `inferable_relation` | `incompatible_status` | Uma relação usa o status `inferable`, que só se aplica a claims. |
| `self_derived_inference` | `incompatible_status` | Uma claim inferível deriva de si mesma. |
| `inference_stronger_than_premises` | `incompatible_status` | Uma claim inferível é mais confiante que a premissa mais fraca. |
| `executable_cites_external_source` | `incompatible_status` | Uma claim executável usa uma fonte externa como proveniência. |
| `mapping_without_its_framework` | `incompatible_status` | Uma relação de crosswalk externa cita fonte que não é a do mapeamento. |
| `lifecycle_with_extra_key` | `unknown_field` | O ciclo de vida ganha uma chave fora do esquema. |
| `catalog_without_claims` | `missing_field` | O catálogo perde a coleção de claims. |
| `empty_history` | `missing_version` | O histórico de versões fica vazio. |
| `duplicate_history_version` | `version_mismatch` | O histórico repete a versão corrente. |
| `pinned_document_removed` | `unresolved_ref` | A fonte do modelo estrutural (#787) é removida, e os termos que ela fixa deixam de resolver. |
| `moved_document` | `unresolved_ref` | O documento do #789 aponta para um caminho inexistente. |
| `unknown_reference_prefix` | `unresolved_ref` | Uma relação aponta para um prefixo fora da gramática. |
| `archetype_anchor_missing` | `unresolved_ref` | Um arquétipo cita uma ficha âncora que o #790 não seleciona. |
| `archetype_anchor_is_a_model` | `type_mismatch` | O campo `anchor` de um arquétipo aponta para um modelo de referência. |
| `archetype_model_is_an_anchor` | `type_mismatch` | O campo `reference_model` de um arquétipo aponta para uma ficha âncora. |
| `registry_entry_broken` | `unresolved_ref` | Uma fonte externa cita uma entrada inexistente do #785. |
| `record_from_future_version` | `version_mismatch` | Uma relação declara ter entrado numa versão ausente do histórico. |
| `decision_mode_not_allocated` | `type_mismatch` | Diversification passa a decidir em modo conjunto, que seu modelo não aloca. |
| `provider_not_declared` | `type_mismatch` | Unification passa a ter um centro de excelência que seu modelo não declara. |
| `distinction_not_declared` | `type_mismatch` | Diversification declara distinção de Replication, que seu modelo não registra. |
| `archetype_on_wrong_card` | `type_mismatch` | O arquétipo Replication aponta para a ficha âncora de Unification. |
| `proposed_archetype_admitted` | `proposed_as_admitted` | Um arquétipo proposto é marcado como admitido. |
| `proposed_archetype_bound_to_definition` | `proposed_as_admitted` | Um arquétipo proposto aponta para uma OrganizationDefinition existente. |

## 10. Serialização canônica e fingerprint

- **Excluídos do digest:** `fingerprint` e `counterexamples`.
- **Sequências (ordem preservada):** `lifecycle.history`, `vocabularies.confidence_levels`.
- **Conjuntos:** toda outra lista é ordenada pela serialização canônica de seus elementos.
- **Bytes:** JSON UTF-8 com chaves ordenadas, separadores `,` e `:` sem espaço e `ensure_ascii` desligado; o digest é SHA-256.

Reordenar conjuntos (registros de uma coleção, fontes ou evidências de uma claim, chaves de um objeto) não muda o digest, embora mude um digest ingênuo de `json.dumps(..., sort_keys=True)`; qualquer mudança semântica (confiança, objeto de relação, ordem de uma sequência, nova versão no histórico) muda o digest. O valor registrado acima é conferido pelo teste.

## 11. Ciclo de vida, versões e compatibilidade

| Versão | Data | Mudança |
| --- | --- | --- |
| `1.0.0` | 2026-12-06 | Primeira versão: esquema fechado, fontes, conceitos, arquétipos, relações, claims, lacunas e fingerprint canônico. |
| `1.1.0` | 2026-12-06 | #797: fonte fixada dos cenários de falsificação (#795), claim observada da reclassificação das organizações da matriz e lacuna de reconciliação reescrita com o que resta. |

- **`catalog_versioning`:** SemVer em `catalog_version`, com uma entrada em `lifecycle.history` por versão: MAJOR muda o esquema, remove ou aposenta id; MINOR adiciona registro ou termo de vocabulário; PATCH corrige texto sem mudar semântica.
- **`stable_ids`:** Ids nunca são renomeados nem reutilizados: um registro removido tem o id movido para `lifecycle.retired_ids` (MAJOR); `since` registra a versão em que entrou.
- **`fingerprint`:** Toda mudança semântica muda o fingerprint canônico; o valor registrado é atualizado na mesma entrega e a reordenação de conjuntos não o altera.
- **`sources`:** Fonte externa entra só com edição declarada no #785 e espelha seus metadados; nova edição é nova fonte com id próprio.
- **`promotion`:** Promover claim ou relação a status mais forte exige a proveniência do novo status; nenhum arquétipo é promovido a OrganizationDefinition por este catálogo.

## 12. Lacunas

| ID | Sujeito | Lacuna |
| --- | --- | --- |
| `gap_missing_edition` | — | Fontes do registro #785 sem edição declarada ficam fora do catálogo até a lacuna ser fechada: `apqc_pcf_industry_specific`, `ascm_scor_ds`, `iec_62264`. |
| `gap_primary_sources` | `catalog:source:mit_cisr_operating_models_2005` | Nenhuma fonte externa foi verificada na fonte primária; toda claim `external_reference` carrega a ressalva de metadados não verificados. |
| `gap_matrix_reconciliation` | `catalog:source:sose_domain_matrix` | Reconciliada pelo #797 (matriz `matrix_version` `1.1.0`, lacunas MG01–MG07): seis organizações da matriz seguem sem âncora, doze domínios sem arquétipo de referência e `financial_services_group` é instância condicional no #790 sem caso candidato no #794. |
| `gap_no_runtime_projection` | — | O catálogo não tem projeção para DomainCatalog, ProcessManifest, OrganizationDefinition nem runtime; qualquer projeção exige ADR própria. |
