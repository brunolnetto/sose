# Auditoria dos ativos de organização, domínio e composição (#784)

- **Status:** inventário factual (auditoria); **não** é PRD, TRD nem ADR e não altera nenhuma decisão aceita.
- **Base auditada:** `origin/main` em `69359a47` (2026-12-06).
- **Rastreamento:** #784 → #780 → #779. Sub-épicos consumidores: #781 (semântica/metamodelo), #782 (arquétipos), #783 (catálogo e reconciliação).
- **Verificação:** `tests/unit/sose/examples/test_organization_assets_audit.py` confere que cada caminho e símbolo citado existe, que a matriz Markdown e a JSON concordam e que todo domínio e contrato citado nas tabelas §4.2/§4.3 existe no catálogo, nos manifests ou nos registros de fronteira da matriz. As tabelas §4.2 e §4.3 são **retratos na base `69359a47`**: o trabalho do #496 (#715–#718) pode mudá-las legitimamente, por isso não são comparadas com o código em teste. `scripts/organization_assets_audit_tables.py` imprime os valores atuais para comparação.
- **Impacto documental:** nenhum (auditoria; nenhuma decisão de produto, contrato técnico ou arquitetura muda).

Esta auditoria não reescreve documentos existentes, não reabre issues, não promove maturidade PC e não admite arquétipos. Um item fechado como `not_planned` aparece como **histórico**, nunca como entrega.

## 1. Classes de evidência

| Código | Classe | Critério usado nesta auditoria |
| --- | --- | --- |
| `EXE` | executável observado | Código em `src/` exercido por teste em `tests/` nesta base |
| `CTR` | contrato estático | Tipo/esquema/validador estrutural ou artefato versionado conferido por teste, sem execução de negócio |
| `NOR` | documentação normativa | Documento que prescreve regras ou decisões (roadmap, ADR aceito, contrato) |
| `HIP` | hipótese/template | Proposta explicitamente não certificada (padrões canônicos por domínio, arquétipos) |
| `HIS` | histórico | Registro de estado passado, programa encerrado ou documento cujo status não corresponde mais ao código |
| `LAC` | lacuna | Conceito ou evidência ausente no repositório |

## 2. Inventário

| ID | Ativo | Evidência | Classe | Observação |
| --- | --- | --- | --- | --- |
| A01 | Cinco canônicos de concorrência | `src/sose/examples/catalog.py::builtin_catalog`; `src/sose/examples/canonical/producer_consumer.py`; `src/sose/examples/canonical/sleeping_barber.py`; `src/sose/examples/canonical/dining_philosophers.py`; `src/sose/examples/canonical/readers_writers.py`; `src/sose/examples/canonical/job_shop.py` | `EXE` | Registrados com `kind="canonical"`. São mecanismos de concorrência, não organizações. |
| A02 | 22 domínios de negócio + `tutorial_job` | `src/sose/domain/config.py::DomainCatalog`; `src/sose/domain/config.py::DomainDefinition`; `src/sose/examples/catalog.py::builtin_catalog` | `EXE` | 28 registros no catálogo: 5 canônicos, 22 domínios auditáveis e `tutorial_job` (excluído da auditoria de processos). |
| A03 | Modelo PC0–PC6 e auditoria de processos | `src/sose/examples/process_manifest.py::ProcessMaturity`; `src/sose/examples/process_manifest.py::ProcessManifest`; `src/sose/examples/process_manifest.py::builtin_process_manifests`; `src/sose/examples/process_manifest.py::audit_builtin_processes`; `src/sose/examples/process_manifest.py::PROCESS_AUDIT_EXCLUDED_DOMAINS` | `EXE` | 9 de 22 com `assessment_complete=True`: `warehouse_fulfillment` em PC6, 8 em PC5; 13 em PC0 como limite inferior. Manifest é chaveado por **domínio**, não por processo/versão. |
| A04 | Tipos de StateChart registrados para admissão | `src/sose/domain/config.py::DomainDefinition`; `src/sose/examples/warehouse_fulfillment/definition.py`; `src/sose/examples/warehouse_management/definition.py` | `EXE` | Só Warehouse Fulfillment e Warehouse Management declaram `registered_entity_types`; ver §4.2. |
| A05 | Padrões canônicos hipotéticos por domínio | `docs/architecture/canonical-domain-organization-matrix.v1.json` (`canonical_pattern_hypotheses`) | `HIP` | Nenhum pacote de domínio importa `sose.examples.canonical`; a associação não tem vínculo executável. |
| A06 | Dez arquétipos organizacionais | `docs/architecture/canonical-domain-organization-matrix.v1.json` (`organizations`); `docs/architecture/canonical-domain-organization-matrix.md` §3 | `HIP` | Listas de domínios sem fonte externa, sem `OrganizationDefinition` e sem falsificação. Só `trading_company` aponta para fluxos executados. |
| A07 | Matriz JSON e seu teste | `docs/architecture/canonical-domain-organization-matrix.v1.json`; `tests/unit/sose/examples/test_canonical_domain_organization_matrix.py` | `CTR` | O teste confere a JSON contra catálogo, manifests e registros reais de fronteira. Ele **não lê** a versão Markdown (ver D1). |
| A08 | Matriz Markdown (gates §6) | `docs/architecture/canonical-domain-organization-matrix.md` | `NOR` | Regras de promoção normativas; o conteúdo tabular duplica a JSON. Base declarada: `42778f0`. |
| A09 | Contrato estático de composição | `src/sose/composition/organization.py::OrganizationDefinition`; `src/sose/composition/organization.py::ProcessComponent`; `src/sose/composition/organization.py::BoundaryBinding`; `src/sose/composition/organization.py::ScheduledJob`; `src/sose/composition/organization.py::PhysicalPoolRef`; `src/sose/composition/organization.py::OperationalConfigReference`; `tests/unit/sose/composition/test_organization_definition.py` | `CTR` | Tipos imutáveis com fingerprint; não instanciam jobs, StateCharts nem estado organizacional. |
| A10 | Admissão estática fail-closed | `src/sose/composition/organization_admission.py::validate_organization_admission`; `tests/unit/sose/composition/test_organization_runtime_admission.py` | `EXE` | Confere charts registrados, manifests auditados v1, proveniência direcional de contratos, handlers instalados, ciclos e (com ledger) pools físicos. |
| A11 | Calendário estático UTC fixado | `src/sose/composition/calendar.py::parse_static_calendar_source`; `src/sose/composition/calendar.py::verify_static_calendar_reference`; `tests/unit/sose/composition/test_static_calendar_source.py` | `CTR` | Verificador independente; `validate_organization_admission` continua recusando qualquer `OperationalConfigReference`. |
| A12 | Fatias de runtime do #496 | `src/sose/composition/organization_runtime.py::OrganizationBoundaryConsumerRegistry`; `src/sose/composition/organization_runtime.py::OrganizationBoundaryService`; `src/sose/composition/organization_binding.py::validate_organization_binding`; `src/sose/composition/organization_jobs.py::build_attested_component_jobs`; `src/sose/composition/organization_reattest.py::reattest_component_jobs`; `src/sose/composition/organization_snapshot.py::snapshot_organization`; `src/sose/composition/physical_pools.py::require_admitted_pools`; `src/sose/jobs/model.py::OrganizationJobAttestation` | `EXE` | Provas: `tests/integration/sose/composition/test_attested_component_jobs.py`, `tests/integration/sose/composition/test_reattest_component_jobs.py`, `tests/integration/sose/composition/test_organization_snapshot.py`, `tests/integration/sose/composition/test_organization_postgres_equivalence.py`, `tests/integration/sose/composition/test_organization_boundary_backends.py`. Exercitadas com componentes WF/WM; fronteiras admitidas só com manifests hipotéticos de teste (ver §4.2). |
| A13 | Observadores read-only do #496 (W3a–W3c) | `src/sose/composition/job_observation.py::observe_organization_jobs`; `src/sose/composition/boundary_observation.py::inspect_selected_boundary_protocol`; `docs/architecture/organization-owner-evidence-projection.md`; `docs/architecture/organization-job-checkpoint-observation.md`; `docs/architecture/organization-selected-boundary-protocol.md` | `EXE` | Projeções de leitura sobre definição admitida; não executam composição. |
| A14 | Fluxos Trading Company | `src/sose/composition/trading_company_customer.py::run_customer_demand_path`; `src/sose/composition/trading_company_replenishment.py::run_replenishment_path`; `src/sose/composition/boundary.py::BoundaryConsumerRegistry`; `tests/integration/sose/composition/test_trading_company_customer_path.py`; `tests/integration/sose/composition/test_trading_company_replenishment_path.py` | `EXE` | 12 registros de fronteira executados por domínio de origem/destino. Os fluxos **não** constroem `OrganizationDefinition` nem passam por `validate_organization_admission`. |
| A15 | Identidade de recurso por escopo | `src/sose/core/resource_identity.py::ResourceAddress`; `src/sose/core/resource_identity.py::ResourcePoolContract`; `docs/architecture/pc6-finite-instanced-organizational-resources.md` | `EXE` | Escopo `organization` ou `shared`; `organization_id` é chave de escopo do ledger físico. |
| A16 | Roadmaps de composição e processos | `docs/architecture/organizational-composition-roadmap.md`; `docs/architecture/process-canonical-roadmap.md`; `docs/architecture/organization-composition-contract-v1.md` | `NOR` | Invariantes de identidade/ownership, ondas W1–W5, PC0–PC6 e tabela de ownership de conceitos (esta última declarada como hipótese). |
| A17 | ADRs de composição | `docs/architecture/decisions/adr-0006-cross-domain-boundary-messages.md`; `docs/architecture/decisions/adr-0008-organization-composition-admission.md`; `docs/architecture/decisions/adr-0009-owner-qualified-runtime-only.md` | `NOR` | ADR-0006 e ADR-0008 aceitos (ADR-0008 só admissão estática). ADR-0009 permanece `Proposed`. |
| A18 | Contrato `DomainReference` da trilha `sose.organizational` | `src/sose/organizational/domain_reference.py::DomainReference`; `src/sose/organizational/manufacturing_reference.py::ManufacturingReferenceDomain`; `src/sose/organizational/o2c_reference.py::O2CReferenceDomain`; `src/sose/organizational/mro_reference.py::MROReferenceDomain`; `docs/architecture/decisions/adr-0002-domain-reference-ownership.md` | `EXE` | Capacidade experimental por **domínio**; não modela organização. |
| A19 | Agência e atores sintéticos | `src/sose/organizational/agency.py::AgencyLevel`; `src/sose/organizational/actor_lifecycle.py::OrganizationalActor`; `docs/architecture/decisions/adr-0004-agency-ownership-boundaries.md` | `EXE` | Ator OD-2 contabiliza tempo sintético; o próprio módulo declara que não é `ResourceReservation` nem disponibilidade física. |
| A20 | Programa OD-5a e freezes científicos v1 | `src/sose/organizational/od5a_integrated.py::OD5aIntegratedOccurrence`; `docs/architecture/multi-organization-causal-certification.md`; `docs/organizational/results/three-domain-v1-scientific-comparison.md` | `HIS` | #457, #461 e #477 fechados como `not_planned`; freezes Manufacturing/O2C/MRO v1 são imutáveis e não são evidência organizacional. |
| A21 | Documentos Trading Company em `docs/organizational/` | `docs/organizational/trading-company-pc6-executable-audit.md`; `docs/organizational/trading-company-pc6-promotion-blockers.md` | `HIS` | O segundo ainda afirma que Warehouse Fulfillment está em PC5 (ver D10). |
| A22 | Catálogo de especificações de exemplos | `docs/examples/reference-domain-specification-template.md`; `docs/examples/procure-to-pay/specification.md`; `src/sose/examples/warehouse_management/specification.md` | `NOR` | 21 diretórios de domínio em `docs/examples/`; Warehouse Management tem especificação em `src/` e `p2p` aparece como `procure-to-pay` (ver D12). |
| A23 | Issues #494–#497 e dependências | rastreador GitHub, estado em 2026-12-06 | `HIS` | #494 `not_planned` (2026-12-05, consolidado em #496); #495 `completed`; #496 aberto, com #715–#718 abertos; #497 `not_planned`. #545 `not_planned`; #504 `completed`; #758 (Fleet) aberto e fora do escopo. Nenhum `not_planned` conta como entrega. |

## 3. Conceitos hoje confundidos

| Conceito | Onde aparece | Confusão observada |
| --- | --- | --- |
| Domínio × processo | `src/sose/examples/process_manifest.py::ProcessManifest` (`domain`); `src/sose/domain/config.py::DomainDefinition` (`process_version`) | Um domínio tem exatamente um processo auditado, chaveado pelo nome do domínio. ADR-0008 por isso recusa `process_version != 1`. Não há identidade de processo separada da de domínio. |
| Processo × componente | `src/sose/composition/organization.py::ProcessComponent`; `docs/architecture/canonical-domain-organization-matrix.v1.json` | Nos arquétipos, `component_id == domain` em todas as linhas. O contrato estático permite vários componentes do mesmo domínio, mas `validate_organization_admission` os recusa quando participam de fronteira (registro de handlers por domínio). |
| Componente × owner × job | `src/sose/composition/organization_jobs.py::build_attested_component_jobs`; `docs/architecture/organizational-composition-roadmap.md` (invariante 1) | O roadmap declara `owner_id` e `job_id` namespaces distintos; o runtime exige `ScheduledJob.job_id == ProcessComponent.owner_id`, porque um `SimulationJob` escreve como seu `job_id`. |
| Organização × owner | `src/sose/composition/trading_company_customer.py::run_customer_demand_path` | O parâmetro `organization_id` é passado como `owner_id` do runtime O2C (`o2c.build_runtime(..., owner_id=organization_id, ...)`). |
| Organização × job | `src/sose/organizational/od5a_integrated.py::OD5aIntegratedOccurrence` | O runner OD-5a preenche `organization_id=job_id`. |
| Organização × escopo de recurso | `src/sose/composition/physical_pools.py::require_admitted_pools`; `src/sose/core/resource_identity.py::ResourcePoolContract` | `PhysicalPoolRef.owner_id` carrega o `organization_id` do escopo do pool, ou o literal `shared`. O campo chamado "owner" é na verdade um escopo de tenant. |
| Organização × cliente | `docs/architecture/pc6-postgres-scoped-organization-fixtures.md` | Fixtures "organization-scoped" isolam `customer-a`/`customer-b` por `instance_key`; são clientes no mesmo namespace, não organizações. |
| Organização × arquétipo | `docs/architecture/canonical-domain-organization-matrix.v1.json` (`organizations`) | A chave se chama `organizations`, mas os itens são templates propostos, não `OrganizationDefinition`. |
| Canônico × domínio | `docs/architecture/canonical-domain-organization-matrix.md` §2 | Decomposição de domínio em P/C, SB, DP, RW e JS é hipótese sem import nem binding (A05). O épico #779 proíbe tratá-la como arquétipo. |
| Unidade organizacional, entidade legal, site, subsidiária, franquia, parceiro | — | **Ausentes**: nenhum tipo, campo ou documento normativo define esses conceitos (`LAC`). Hoje "organização" só existe como `organization_id` (identidade de configuração ou escopo), nunca como estrutura legal ou operacional. |

## 4. Divergências entre matriz Markdown, JSON e código

### 4.1 Lista de divergências

| ID | Divergência | Evidência | Situação |
| --- | --- | --- | --- |
| D1 | Markdown e JSON da matriz têm o mesmo conteúdo tabular (padrões, PC, recursos, contagem de contratos, arquétipos, registros de fronteira, testes citados), mas só a JSON era testada. | `tests/unit/sose/examples/test_canonical_domain_organization_matrix.py` lê só a `.v1.json` | Nenhuma diferença de conteúdo encontrada; a paridade agora é testada em `tests/unit/sose/examples/test_organization_assets_audit.py`. |
| D2 | Campos só na JSON (`canonical_binding_status`, `owner_binding`, `physical_pool_bindings`, `entrypoint`, `governance`) e seções só no Markdown (§5 camadas de recurso físico, §6 gates, diagrama). | ambos os arquivos da matriz | Duplicação parcial; nenhuma das duas é superconjunto da outra. |
| D3 | A matriz descreve o runtime como "`OrganizationInstance` / runner genérico: #496 pendente". Não existe classe `OrganizationInstance`; o #496 entregou fatias (A12, A13) sem atualização da matriz. A matriz foi alterada pela última vez no commit `e638981b` (#516); desde a base `42778f0`, 30 commits tocaram `src/sose/composition/organization*.py` ou `src/sose/composition/physical_pools.py`. `governance.source_of_truth` cita só `src/sose/composition/organization.py`. | A12; `git log 42778f0..69359a47` | Matriz desatualizada em relação ao código. |
| D4 | Matriz (gate 4) e `governance.scientific_status` apresentam #497, #461 e #477 como gates pendentes; os três estão fechados como `not_planned`. | A23 | Referências a gates encerrados sem entrega. |
| D5 | Matriz §5 e a linha de status do roadmap de composição dizem que pools físicos permanecem não admitidos; o código admite `PhysicalPoolRef` contra o ledger autoritativo quando `physical_ledger` é fornecido. | `src/sose/composition/organization_admission.py::validate_organization_admission`; `src/sose/composition/physical_pools.py::require_admitted_pools` | Documento atrás do código. ADR-0008 (decisão 8) fala em pool "não auditado" e não é contrariado. |
| D6 | Os fluxos Trading Company registram 12 contratos executáveis; os manifests atestam só os 5 contratos de Warehouse Fulfillment. Nenhum dos 12 tem egress no produtor **e** ingress no consumidor (§4.3). | §4.3 | A matriz registra "zero contratos atestados ≠ zero implementados", mas não diz a consequência: nenhuma fronteira Trading Company é admissível. |
| D7 | `trading_company` tem `composition_status="bounded_executable_flows"`, mas os fluxos executam sem `OrganizationDefinition`; só WF e WM podem ser componentes admitidos (§4.2). | A04, A14 | "Executável" vale para os fluxos por domínio, não para uma organização admitida. |
| D8 | `docs/architecture/organization-composition-contract-v1.md` diz "Dynamic organizational runtime composition remains unimplemented (#496)"; `docs/architecture/organization-component-boundary-runtime-p496.md` diz "implementation slice in Draft PR". O código correspondente está em `main`. | A12 | Status de documento desatualizado. |
| D9 | ADR-0009 continua `Proposed; acceptance blocked by #504`; #504 está fechado como `completed`. | A17, A23 | Ciclo de vida da ADR não reconciliado. |
| D10 | `docs/organizational/trading-company-pc6-promotion-blockers.md` diz "Warehouse Fulfillment remains PC5 on main"; o manifest atual dá PC6. | A03, A21 | Documento histórico sem marcação de superado. |
| D11 | O roadmap de composição declara `job_id` e `owner_id` namespaces distintos; o runtime exige que coincidam (§3). | §3 | Restrição de runtime não refletida no contrato estático nem no roadmap. |
| D12 | Layout do catálogo de exemplos: especificação de Warehouse Management em `src/sose/examples/warehouse_management/specification.md` (sem diretório correspondente sob `docs/examples/`); `p2p` documentado como `procure-to-pay`; wire alias `procure_to_pay` na fronteira. | A22; matriz §4 | Três nomes para o mesmo domínio; o alias de fronteira é testado, o de documentação não. |

### 4.2 Admissão isolada por domínio (retrato em `69359a47`, 2026-12-06)

Retrato histórico; não é atualizado com o código. Para o estado atual, execute `scripts/organization_assets_audit_tables.py`. Cada linha é o resultado de `validate_organization_admission` sobre uma `OrganizationDefinition` com um único `ProcessComponent` do domínio, usando `builtin_catalog()`, `builtin_process_manifests()` e um registro de handlers vazio. O nome de chart usado é o primeiro de `registered_entity_types` ou, quando não há nenhum, um nome qualquer.

| Domínio | Charts registrados | Manifest completo | Admissão isolada |
| --- | --- | --- | --- |
| `airports` | 0 | não | manifest-ausente |
| `aviation` | 0 | não | manifest-ausente |
| `cards_payments` | 0 | sim | statechart-nao-registrado |
| `construction` | 0 | não | manifest-ausente |
| `credit_loans` | 0 | não | manifest-ausente |
| `energy_utilities` | 0 | não | manifest-ausente |
| `field_service` | 0 | não | manifest-ausente |
| `hospitality` | 0 | não | manifest-ausente |
| `hospitals` | 0 | não | manifest-ausente |
| `insurance` | 0 | não | manifest-ausente |
| `itsm` | 0 | não | manifest-ausente |
| `logistics` | 0 | sim | statechart-nao-registrado |
| `manufacturing` | 0 | sim | statechart-nao-registrado |
| `mro` | 0 | sim | statechart-nao-registrado |
| `order_to_cash` | 0 | sim | statechart-nao-registrado |
| `p2p` | 0 | sim | statechart-nao-registrado |
| `record_to_report` | 0 | sim | statechart-nao-registrado |
| `subscription_saas` | 0 | não | manifest-ausente |
| `telecom` | 0 | não | manifest-ausente |
| `transit` | 0 | não | manifest-ausente |
| `warehouse_fulfillment` | 4 | sim | admitido |
| `warehouse_management` | 5 | sim | admitido |

Consequência: das sete componentes do arquétipo `trading_company`, só duas podem entrar numa organização admitida. Os testes de runtime do #496 que atravessam fronteira substituem o manifest de Warehouse Management por um manifest hipotético (por exemplo `tests/unit/sose/composition/test_organization_boundary_runtime.py`), o que ADR-0008 declara explicitamente como fixture, não como promoção.

### 4.3 Contratos executados × atestados (retrato em `69359a47`, 2026-12-06)

Retrato histórico; não é atualizado com o código. Para o estado atual, execute `scripts/organization_assets_audit_tables.py`. "Egress atestado" significa contrato em `egress_contracts` do manifest do produtor; "ingress atestado" significa contrato em `ingress_contracts` do manifest do consumidor. ADR-0008 (decisão 3) exige os dois.

| Fluxo | Produtor | Consumidor | Contrato | Egress atestado | Ingress atestado |
| --- | --- | --- | --- | --- | --- |
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v1` | não | sim |
| `trading_customer` | `order_to_cash` | `warehouse_fulfillment` | `o2c.fulfillment_requested.v2` | não | não |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_reservation_requested.v1` | sim | não |
| `trading_customer` | `warehouse_management` | `warehouse_fulfillment` | `warehouse.inventory_reserved.v1` | não | sim |
| `trading_customer` | `warehouse_fulfillment` | `warehouse_management` | `warehouse.inventory_consumption_requested.v1` | sim | não |
| `trading_customer` | `warehouse_fulfillment` | `logistics` | `warehouse.dispatch_ready.v1` | sim | não |
| `trading_customer` | `logistics` | `order_to_cash` | `logistics.delivery_completed.v1` | não | não |
| `trading_customer` | `order_to_cash` | `cards_payments` | `o2c.payment_requested.v1` | não | não |
| `trading_customer` | `cards_payments` | `record_to_report` | `accounting.entry_requested.v1` | não | não |
| `trading_replenishment` | `warehouse_management` | `p2p` | `warehouse.replenishment_requested.v1` | não | não |
| `trading_replenishment` | `p2p` | `warehouse_management` | `p2p.inventory_receipt_ready.v1` | não | não |
| `trading_replenishment` | `p2p` | `record_to_report` | `accounting.entry_requested.v1` | não | não |

## 5. Redundâncias

| ID | Redundância | Evidência |
| --- | --- | --- |
| R1 | O mesmo inventário existe em Markdown e JSON (D1, D2). | arquivos da matriz |
| R2 | O status da composição organizacional é declarado separadamente, com datas diferentes, no roadmap de composição, no contrato v1, na ADR-0008, na matriz e nos documentos P496/W3; vários já divergem do código (D3, D5, D8). | A08, A16, A17, A12 |
| R3 | "Composabilidade" tem duas evidências independentes: o nível PC6 do manifest (só WF) e os fluxos executados (7 domínios). Elas não se derivam uma da outra (D6, D7). | A03, A14 |
| R4 | Ownership de conceitos de negócio aparece como hipótese em `docs/architecture/process-canonical-roadmap.md` ("Business concept ownership") e implicitamente nos arquétipos da matriz, sem vínculo entre as duas. | A16, A06 |
| R5 | Dois registros de handlers de fronteira: por domínio (`BoundaryConsumerRegistry`) e por organização/componente/owner (`OrganizationBoundaryConsumerRegistry`). A sobreposição é intencional e documentada no docstring, mas os fluxos Trading Company só usam o primeiro. | A12, A14 |

## 6. Lacunas que o restante do épico deve resolver

| ID | Lacuna | Destino sugerido |
| --- | --- | --- |
| L1 | Não há representação de entidade legal, unidade operacional, site, subsidiária, franquia, parceiro nem relações de controle, afiliação, contrato e autoridade (§3). | #781 |
| L2 | Não há semântica de integração, padronização, autonomia, direitos de decisão, autoridade de política ou serviço compartilhado; `OrganizationDefinition` só tem componentes, fronteiras, jobs, pools e referências de configuração. | #781 |
| L3 | Os dez arquétipos não têm fonte externa, critério de discriminação nem cenário de falsificação; nada distingue dois arquétipos com os mesmos domínios. | #782, #785, #786 |
| L4 | Não há vínculo machine-readable entre arquétipo e `OrganizationDefinition`; os `component_id` dos arquétipos não são owners. | #783 |
| L5 | A matriz não está reconciliada com as fatias do #496 nem com o fechamento de #494, #497, #461 e #477 (D3, D4, D5). | #783 |
| L6 | Só WF e WM podem ser componentes admitidos e nenhuma fronteira é admissível com os manifests embutidos (§4.2, §4.3). Isso limita qualquer cenário que pretenda **executar** um arquétipo; registrar arquétipos como modelos de referência não depende disso. | fora do épico (#496 e auditorias PC6 por domínio); registrar como limite em #783 |
| L7 | Padrões canônicos por domínio não têm evidência de runtime; o épico proíbe convertê-los em arquétipos. | manter como `HIP` em #783 |
| L8 | Não há registro de fontes externas (MIT CISR, APQC PCF, SCOR, ISA-95, eTOM, BIAN) com versão, escopo e limites de reprodução. | #785, #786 |
| L9 | Status de documentos e ADRs desatualizados (D8, D9, D10) sem marcação de superado. | #783 (reconciliação documental; ADRs aceitas só mudam por nova ADR) |

## 7. Como manter este inventário

O teste `tests/unit/sose/examples/test_organization_assets_audit.py`:

1. resolve cada caminho entre crases que começa com `src/`, `tests/` ou `docs/`, e cada `caminho::Símbolo`, contra a árvore e a AST;
2. aceita só os códigos da §1 na coluna "Classe";
3. compara linha a linha as tabelas de domínios, arquétipos e fluxos da matriz Markdown com a JSON (invariante durável, não retrato);
4. exige que todo domínio citado em §4.2/§4.3 exista em `builtin_catalog()` e nos manifests, e que todo contrato da §4.3 seja um registro de fronteira da matriz JSON (por sua vez conferido contra `BoundaryConsumerRegistry.register` real pelo teste da matriz). Assim o documento não pode citar entidades inexistentes.

Os valores das §4.2/§4.3 e a ausência de `OrganizationInstance`/`GenericEnterprise` são fatos da base `69359a47`, não invariantes. `scripts/organization_assets_audit_tables.py` recalcula as duas tabelas com `validate_organization_admission` e `builtin_process_manifests()` e informa se as classes ausentes passaram a existir, sem afirmar nada em teste. Uma auditoria nova, e não a edição deste retrato, deve registrar o progresso posterior.
