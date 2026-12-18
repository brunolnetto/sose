# Registro de frameworks externos de referência organizacional (#785)

- **Status:** registro de fontes (research / source governance); **não** é PRD, TRD nem ADR e não adota nenhuma fonte como requisito SOSE.
- **Versão do registro:** `1.1.0` (machine-readable: [`organization-reference-frameworks.v1.json`](organization-reference-frameworks.v1.json)).
- **Base:** `origin/main` em `db35c5e5` (2026-12-06); verificação na fonte primária em 2026-12-18 sobre `origin/main` em `5941a719`.
- **Rastreamento:** #785 → #780 → #779. Relacionadas: #784 (auditoria de ativos), #786 (crosswalk comparativo, consumidor deste registro).
- **Verificação:** `tests/unit/sose/examples/test_organization_reference_frameworks.py` valida campos obrigatórios, vocabulários, regras de gate e lacunas na JSON e confere que as tabelas e fichas deste documento concordam com ela.
- **Impacto documental:** nenhum (registro de fontes; nenhuma decisão de produto, contrato técnico ou arquitetura muda).

## 1. Proveniência e limites deste registro

A versão 1.0.0 trouxe os metadados do corpo da issue #785, sem acessar nenhuma URL. Na versão 1.1.0 (2026-12-18), cada campo conferido no site do publicador passou a `verificado_na_fonte_primaria`, com `verified_on` e `verification_note`; a ficha mostra o que foi conferido e onde. Foram lidos cisr.mit.edu (que redireciona para dspace.mit.edu), apqc.org, scor.ascm.org, isa.org, webstore.iec.ch, bian.org e learn.microsoft.com. iso.org e tmforum.org exibiram verificação anti-bot e não foram lidos: as entradas ISO e TM Forum seguem `declarado_na_issue`. Nada foi completado por suposição: o que a fonte não informa aparece como **a verificar** e consta das lacunas (§6).

Política de não reprodução: o registro guarda só identificação factual curta (título, edição, publicador, nomes de conceitos de topo citados na issue). Não copia tabelas, hierarquias, códigos de elementos, definições nem descrições. Crosswalks (#786) são autorais e referenciam a origem por `id` e edição.

## 2. Categorias (não intercambiáveis)

| Categoria | Rótulo | Referência para | Não confundir com |
| --- | --- | --- | --- |
| `operating_model` | Operating model | Como a empresa integra e padroniza processos entre unidades; base dos arquétipos (#782). | taxonomia de processos, entidade jurídica |
| `organizational_governance` | Governança organizacional | Princípios, autoridade, accountability e maturidade de governança. | operating model, maturidade de processo PC0–PC6 |
| `process_taxonomy` | Taxonomia de processos | Classificação hierárquica de processos independente de organização. | operating model, estrutura organizacional |
| `industry_reference_architecture` | Referencial setorial | Referência de processos, capabilities ou integração de um setor ou função (supply chain, manufatura, telecom, serviços financeiros). | taxonomia cross-industry, arquétipo organizacional |
| `legal_entity_hierarchy` | Hierarquia de entidade jurídica | Entidades legais, unidades operacionais e hierarquias de controle/relato. | domínio, componente, processo, unidade operacional |

MIT CISR classifica operating models; APQC classifica processos; SCOR, ISA-95/IEC 62264, eTOM e BIAN são referenciais setoriais; ISO 37000/37004 tratam governança. Nenhum deles é esquema de organização intercambiável com outro.

## 3. Vocabulários

| Status | Significado |
| --- | --- |
| `norma` | Norma publicada por organismo de normalização. |
| `draft` | Documento de normalização em desenvolvimento; nunca citado como norma. |
| `framework` | Framework publicado por organização não normalizadora. |
| `guia` | Guia ou orientação sem status de norma. |
| `pesquisa` | Publicação de pesquisa. |
| `documentacao_de_implementacao` | Documentação de produto; só ilustrativa. |

| Verificação | Significado |
| --- | --- |
| `declarado_na_issue` | Valor copiado da issue #785; não conferido na fonte primária. |
| `verificado_na_fonte_primaria` | Conferido na fonte primária; exige `verified_on` e `verification_note` na entrada. |
| `ausente` | Valor não disponível; registrado como lacuna. |

| Gate de claim | Regra |
| --- | --- |
| `citavel_com_ressalva` | Pode sustentar claim citando `id` e edição, com a ressalva "metadados não verificados na fonte primária" enquanto a verificação for `declarado_na_issue`. |
| `bloqueado_ate_verificacao` | Edição ou data ausente: não sustenta claim normativo até a lacuna ser fechada. |
| `somente_como_draft` | Só citável como draft em desenvolvimento. |
| `somente_ilustrativo` | Só como exemplo de implementação; nunca como norma. |

O gate é derivado: `draft` → `somente_como_draft`; `documentacao_de_implementacao` → `somente_ilustrativo`; edição ou data ausente → `bloqueado_ate_verificacao`; caso contrário `citavel_com_ressalva`. Confiança (`alta`, `media`, `baixa`) mede a identificação registrada, não a qualidade do framework; sem verificação na fonte primária nenhuma entrada passa de `media`.

## 4. Registro

| ID | Publicador | Edição/versão | Data | Categoria | Status | Gate | Confiança |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `mit_cisr_operating_models_2005` | MIT CISR | publicação de 2005 (sem número de versão) | 2005-12-09 | `operating_model` | `pesquisa` | `citavel_com_ressalva` | `alta` |
| `apqc_pcf_cross_industry_v8_0` | APQC | v8.0 | 2026-02-27 | `process_taxonomy` | `framework` | `citavel_com_ressalva` | `alta` |
| `apqc_pcf_industry_specific` | APQC | **a verificar** | **a verificar** | `process_taxonomy` | `framework` | `bloqueado_ate_verificacao` | `baixa` |
| `ascm_scor_ds` | ASCM | **a verificar** | **a verificar** | `industry_reference_architecture` | `framework` | `bloqueado_ate_verificacao` | `media` |
| `isa_95_00_01_2025` | ISA (aprovação ANSI indicada pelo prefixo da designação) | ANSI/ISA-95.00.01-2025 | 2025 | `industry_reference_architecture` | `norma` | `citavel_com_ressalva` | `media` |
| `iec_62264` | IEC (inferido do prefixo da designação; co-publicação a verificar) | **a verificar** | **a verificar** | `industry_reference_architecture` | `norma` | `bloqueado_ate_verificacao` | `baixa` |
| `tmf_etom_gb921_v26_0` | TM Forum | v26.0 | **a verificar** | `industry_reference_architecture` | `framework` | `bloqueado_ate_verificacao` | `media` |
| `bian_service_landscape_v14_0` | BIAN | v14.0 | 2026-02 | `industry_reference_architecture` | `framework` | `citavel_com_ressalva` | `alta` |
| `iso_37000_2021` | ISO | ISO 37000:2021 | 2021 | `organizational_governance` | `norma` | `citavel_com_ressalva` | `media` |
| `iso_37004_2023` | ISO | ISO 37004:2023 | 2023 | `organizational_governance` | `norma` | `citavel_com_ressalva` | `media` |
| `iso_dis_37014` | ISO | DIS (Draft International Standard), em desenvolvimento | **a verificar** | `organizational_governance` | `draft` | `somente_como_draft` | `baixa` |
| `ms_d365_org_hierarchies` | Microsoft | documentação online contínua, sem número de versão | 2026-09-01 | `legal_entity_hierarchy` | `documentacao_de_implementacao` | `somente_ilustrativo` | `alta` |

## 5. Fichas

### `mit_cisr_operating_models_2005`

- **Título:** Forget Strategy: Focus IT on Your Operating Model
- **Publicador / autoridade:** MIT CISR — centro de pesquisa acadêmica (não é organismo de normalização)
- **Edição/versão:** publicação de 2005 (sem número de versão) (`verificado_na_fonte_primaria`)
- **Data:** 2005-12-09 (`verificado_na_fonte_primaria`)
- **URL primária:** https://cisr.mit.edu/publication/2005_12_3C_OperatingModels
- **Categoria / status:** `operating_model` (Operating model) / `pesquisa`
- **Nível de abstração:** estratégico: tipologia de operating models de uma empresa
- **Referência para:**
  - eixos integração de processos × padronização de processos
  - nomes dos quatro operating models (Unification, Coordination, Replication, Diversification) como hipótese de classificação de arquétipos (#779 §3)
- **Não é referência para:**
  - tipo, hierarquia ou controle de entidade jurídica
  - taxonomia de processos ou de indústrias
  - evidência empírica de eficácia de arquétipos SOSE
  - modelo executável, ontologia de runtime ou OrganizationDefinition
- **Acesso:** Acesso aberto (open access) no repositório DSpace do MIT; licença CC BY-NC 4.0 declarada no registro.
- **Reprodução:** CC BY-NC 4.0 (não comercial) é incompatível com redistribuição sob a licença MIT do SOSE: manter só a identificação factual curta (título, autora, série, data e nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `mit_cisr_operating_models_2005`; usar só os nomes dos eixos e dos quatro modelos; definições operacionais SOSE são autorais e marcadas como hipótese.
- **Limitações semânticas:** Classifica operating models pela relação integração × padronização; não define unidade organizacional, entidade legal, ownership nem direitos de decisão. Em SOSE é eixo de hipótese, não fato.
- **Verificação na fonte primária:**
  - edição (2026-12-18): Sem número de versão: o registro do DSpace do MIT (dspace.mit.edu/handle/1721.1/174728), para onde a URL da issue redireciona, identifica a publicação como MIT CISR Research Briefing, Vol. V, No. 3C.
  - data (2026-12-18): Date Issued no registro do DSpace do MIT; autora Jeanne W. Ross.
  - URL (2026-12-18): Redireciona (via web.mit.edu/cisr) para o registro dspace.mit.edu/handle/1721.1/174728, com o título registrado.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `alta` — Título, autora, série, data, acesso e licença conferidos no registro do DSpace do MIT em 2026-12-18.

### `apqc_pcf_cross_industry_v8_0`

- **Título:** Process Classification Framework (PCF), Cross-Industry
- **Publicador / autoridade:** APQC — organização publicadora de framework (não é organismo de normalização)
- **Edição/versão:** v8.0 (`verificado_na_fonte_primaria`)
- **Data:** 2026-02-27 (`verificado_na_fonte_primaria`)
- **URL primária:** https://www.apqc.org/process-frameworks
- **Categoria / status:** `process_taxonomy` (Taxonomia de processos) / `framework`
- **Nível de abstração:** taxonomia hierárquica de processos, transversal a indústrias
- **Referência para:**
  - ancoragem de processos/capacidades dos domínios SOSE em uma taxonomia externa versionada (crosswalk autoral em #786)
- **Não é referência para:**
  - operating model ou arquétipo organizacional
  - estrutura organizacional, unidade operacional ou entidade jurídica
  - especificação de StateChart, contrato de fronteira ou maturidade PC0–PC6
- **Acesso:** A ficha da versão 8.0 marca o arquivo como conteúdo público (Public content) da APQC. Termos de uso do PCF não foram lidos.
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo). Reutilização de códigos/IDs de elementos do PCF depende dos termos de uso (a verificar).
- **Como SOSE cita:** Citar como `apqc_pcf_cross_industry_v8_0` com a edição; crosswalk referencia elementos sem reproduzir descrições.
- **Limitações semânticas:** Classifica processos, não organizações; a mesma taxonomia serve a qualquer operating model. Não implica que um domínio SOSE implemente o processo classificado.
- **Verificação na fonte primária:**
  - edição (2026-12-18): A página de frameworks da APQC oferece a Cross-Industry PCF Excel 8.0 como versão mais recente.
  - data (2026-12-18): Data 'Published on' da ficha 'APQC Process Classification Framework (PCF) - Cross-Industry - Excel Version 8.0' (apqc.org/pcf-excel).
  - URL (2026-12-18): Página Process Frameworks da APQC, com links para a versão 8.0.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `alta` — Versão, data de publicação e URL conferidas no site da APQC em 2026-12-18; termos de uso não lidos.

### `apqc_pcf_industry_specific`

- **Título:** Process Classification Framework (PCF), versões setoriais
- **Publicador / autoridade:** APQC — organização publicadora de framework (não é organismo de normalização)
- **Edição/versão:** **a verificar** (`ausente`)
- **Data:** **a verificar** (`ausente`)
- **URL primária:** https://www.apqc.org/process-frameworks
- **Categoria / status:** `process_taxonomy` (Taxonomia de processos) / `framework`
- **Nível de abstração:** taxonomias de processos específicas de setor
- **Referência para:**
  - ancoragem setorial de processos, somente após escolher setor e edição específicos
- **Não é referência para:**
  - operating model ou arquétipo organizacional
  - substituto da versão cross-industry sem crosswalk explícito
  - qualquer claim enquanto setor e edição não forem identificados
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Não citar genericamente. Cada versão setorial usada deve virar entrada própria (`apqc_pcf_<setor>_v<versão>`) com edição e data.
- **Limitações semânticas:** Entrada guarda-chuva: a APQC lista 19 versões setoriais, cada uma com edição e data próprias (por exemplo, Consumer Electronics 8.0 em 2026-09-22); nenhuma foi registrada.
- **Verificação na fonte primária:**
  - URL (2026-12-18): A página aponta para apqc.org/process-frameworks/industry-specific-process-frameworks, que lista 19 setores.
- **Gate de claim:** `bloqueado_ate_verificacao`
- **Confiança:** `baixa` — Lista de setores conferida em 2026-12-18; edições e datas variam por setor e não foram registradas.

### `ascm_scor_ds`

- **Título:** SCOR Digital Standard (SCOR DS)
- **Publicador / autoridade:** ASCM — associação profissional publicadora de modelo de referência (não é organismo de normalização)
- **Edição/versão:** **a verificar** (`ausente`)
- **Data:** **a verificar** (`ausente`)
- **URL primária:** https://scor.ascm.org/
- **Categoria / status:** `industry_reference_architecture` (Referencial setorial) / `framework`
- **Nível de abstração:** modelo de referência de processos de supply chain
- **Referência para:**
  - processos de supply chain organizados em Orchestrate, Plan, Order, Source, Transform, Fulfill e Return (nomes de topo declarados na issue)
- **Não é referência para:**
  - operating model ou arquétipo organizacional
  - governança organizacional ou entidade jurídica
  - processos fora de supply chain
- **Acesso:** Site público, sem login. Licença Creative Commons Attribution-NonCommercial-NoDerivatives 4.0 declarada no rodapé.
- **Reprodução:** CC BY-NC-ND 4.0: sem obras derivadas nem uso comercial; crosswalks citam só os nomes de topo, sem reproduzir descrições.
- **Como SOSE cita:** Citar como `ascm_scor_ds`; só os nomes de topo; nenhuma métrica ou prática SCOR é reproduzida.
- **Limitações semânticas:** Referencial funcional (cadeia de suprimentos), não de indústria inteira; a edição é identificada só como "Digital Standard" sem número de versão.
- **Verificação na fonte primária:**
  - URL (2026-12-18): Site público 'SCOR Digital Standard' da ASCM; os nomes de topo (Orchestrate, Plan, Order, Source, Transform, Fulfill, Return) aparecem na introdução.
- **Gate de claim:** `bloqueado_ate_verificacao`
- **Confiança:** `media` — Nome, nomes de topo e licença conferidos no site da ASCM em 2026-12-18; o site não informa número de versão nem data.

### `isa_95_00_01_2025`

- **Título:** ANSI/ISA-95.00.01-2025 (IEC 62264-1 Mod), Enterprise-Control System Integration − Part 1: Models and Terminology
- **Publicador / autoridade:** ISA (aprovação ANSI indicada pelo prefixo da designação) — organismo de normalização setorial
- **Edição/versão:** ANSI/ISA-95.00.01-2025 (`verificado_na_fonte_primaria`)
- **Data:** 2025 (`declarado_na_issue`)
- **URL primária:** https://www.isa.org/standards-and-publications/isa-standards/isa-95-standard
- **Categoria / status:** `industry_reference_architecture` (Referencial setorial) / `norma`
- **Nível de abstração:** integração enterprise-control em manufatura
- **Referência para:**
  - fronteira entre sistemas de negócio e de controle/operações de manufatura
  - vocabulário de operações de manufatura para o domínio `manufacturing`
- **Não é referência para:**
  - operating model ou governança organizacional
  - taxonomia de processos cross-industry
  - hierarquia de entidade jurídica
  - outras partes da série ISA-95 (não registradas)
- **Acesso:** Venda pela ISA (preço de lista 470 USD). A ISA declara proibir o uso de suas normas em ferramentas de IA e reserva todos os direitos, inclusive mineração de texto e dados.
- **Reprodução:** Todos os direitos reservados, inclusive para mineração de texto e treinamento de IA: só a identificação factual curta (designação, título e ano).
- **Como SOSE cita:** Citar como `isa_95_00_01_2025` com a designação completa; outras partes exigem entradas próprias.
- **Limitações semânticas:** Registra só a designação declarada na issue; a correspondência com a série IEC 62264 está em `iec_62264` e não é assumida como equivalência de edição. A própria ISA marca esta parte como adoção modificada ('Mod') da IEC 62264-1: equivalência de conteúdo com a IEC 62264-1:2013 não é assumida.
- **Verificação na fonte primária:**
  - edição (2026-12-18): Designação listada na página da série ISA-95 da ISA, marcada como 'IEC 62264-1 Mod'.
  - URL (2026-12-18): Página da série ISA-95 da ISA, que lista as partes e seus preços.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `media` — Designação, título e acesso conferidos na página da ISA em 2026-12-18; a página não informa a data de aprovação, então o ano segue o declarado na issue.

### `iec_62264`

- **Título:** IEC 62264 (série; partes e títulos a verificar)
- **Publicador / autoridade:** IEC (inferido do prefixo da designação; co-publicação a verificar) — organismo internacional de normalização
- **Edição/versão:** **a verificar** (`ausente`)
- **Data:** **a verificar** (`ausente`)
- **URL primária:** **a verificar** (não informada na issue)
- **Categoria / status:** `industry_reference_architecture` (Referencial setorial) / `norma`
- **Nível de abstração:** integração enterprise-control em manufatura
- **Referência para:**
  - contraparte internacional da série ISA-95, conforme a issue ("ISA-95 / IEC 62264")
- **Não é referência para:**
  - qualquer claim enquanto parte e edição não forem identificadas
  - operating model, governança ou entidade jurídica
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Não citar até que parte, edição e data sejam registradas em entrada própria (`iec_62264_<parte>_<ano>`).
- **Limitações semânticas:** A issue só nomeia a série; equivalência de conteúdo com ANSI/ISA-95.00.01-2025 não é assumida.
- **Gate de claim:** `bloqueado_ate_verificacao`
- **Confiança:** `baixa` — Somente a designação da série foi declarada; sem edição, data nem URL. O webstore da IEC (2026-12-18) lista as partes 1 a 6 com edições e datas próprias; a parte 1 está descrita na lacuna G07.

### `tmf_etom_gb921_v26_0`

- **Título:** Business Process Framework (eTOM), GB921 Suite
- **Publicador / autoridade:** TM Forum — consórcio setorial publicador de framework (não é organismo de normalização)
- **Edição/versão:** v26.0 (`declarado_na_issue`)
- **Data:** **a verificar** (`ausente`)
- **URL primária:** https://www.tmforum.org/resources/collection/gb921-business-process-framework-etom-suite-v26-0/
- **Categoria / status:** `industry_reference_architecture` (Referencial setorial) / `framework`
- **Nível de abstração:** referência setorial de processos de service providers
- **Referência para:**
  - ancoragem de processos de service providers, candidata para o domínio `telecom` (mapeamento em #786)
- **Não é referência para:**
  - operating model ou arquétipo organizacional
  - processos de outros setores
  - hierarquia de entidade jurídica
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `tmf_etom_gb921_v26_0` com a versão; crosswalk autoral sem reproduzir decomposição.
- **Limitações semânticas:** Referencial de um setor; não generaliza para organizações fora de service providers.
- **Gate de claim:** `bloqueado_ate_verificacao`
- **Confiança:** `media` — Publicador, versão e URL declarados na issue (GB921 consta da URL); data e termos de acesso ausentes. A verificação de 2026-12-18 não leu a página: o site exibiu verificação anti-bot.

### `bian_service_landscape_v14_0`

- **Título:** BIAN Service Landscape
- **Publicador / autoridade:** BIAN — consórcio setorial publicador de framework (não é organismo de normalização)
- **Edição/versão:** v14.0 (`verificado_na_fonte_primaria`)
- **Data:** 2026-02 (`verificado_na_fonte_primaria`)
- **URL primária:** https://bian.org/deliverables/service-landscape/
- **Categoria / status:** `industry_reference_architecture` (Referencial setorial) / `framework`
- **Nível de abstração:** service domains/capabilities de serviços financeiros
- **Referência para:**
  - ancoragem de capabilities de serviços financeiros, candidata para `cards_payments` e `credit_loans` (mapeamento em #786)
- **Não é referência para:**
  - operating model ou arquétipo organizacional
  - taxonomia de processos cross-industry
  - hierarquia de entidade jurídica ou regulação
- **Acesso:** Formulário de registro (nome, e-mail, empresa, país) antes do portal da versão 14; a página não informa preço. Rodapé: © 2026 BIAN, todos os direitos reservados; sem licença de reuso declarada.
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `bian_service_landscape_v14_0` com versão e data.
- **Limitações semânticas:** Service domain BIAN não é sinônimo de domínio SOSE, componente, processo nem unidade organizacional.
- **Verificação na fonte primária:**
  - edição (2026-12-18): BIAN Service Landscape 14.0 é a primeira e mais recente entrada da página de entregáveis.
  - data (2026-12-18): A página data a versão 14.0 como February 2026, sem dia.
  - URL (2026-12-18): Página Service Landscape da BIAN.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `alta` — Versão, mês/ano e acesso conferidos no site da BIAN em 2026-12-18; licença de reuso não declarada.

### `iso_37000_2021`

- **Título:** ISO 37000:2021 (orientação de governança de organizações; título oficial a verificar)
- **Publicador / autoridade:** ISO — organismo internacional de normalização
- **Edição/versão:** ISO 37000:2021 (`declarado_na_issue`)
- **Data:** 2021 (`declarado_na_issue`)
- **URL primária:** https://www.iso.org/standard/65036.html
- **Categoria / status:** `organizational_governance` (Governança organizacional) / `norma`
- **Nível de abstração:** orientação de governança organizacional
- **Referência para:**
  - vocabulário de governança organizacional (autoridade, accountability, supervisão) para a semântica de #781
- **Não é referência para:**
  - operating model ou taxonomia de processos
  - estrutura de grupo, controle societário ou entidade jurídica
  - requisito certificável (a issue a classifica como orientação)
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `iso_37000_2021`; termos SOSE são definidos de forma autoral, sem copiar definições da norma.
- **Limitações semânticas:** Orientação; não prescreve topologia organizacional nem arquétipo.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `media` — Designação, ano e URL declarados na issue; título oficial e termos de acesso não conferidos. A verificação de 2026-12-18 não leu a página: o site exibiu verificação anti-bot.

### `iso_37004_2023`

- **Título:** ISO 37004:2023 (modelo de maturidade de governança; título oficial a verificar)
- **Publicador / autoridade:** ISO — organismo internacional de normalização
- **Edição/versão:** ISO 37004:2023 (`declarado_na_issue`)
- **Data:** 2023 (`declarado_na_issue`)
- **URL primária:** **a verificar** (não informada na issue)
- **Categoria / status:** `organizational_governance` (Governança organizacional) / `norma`
- **Nível de abstração:** modelo de maturidade de governança
- **Referência para:**
  - noção de maturidade de governança como dimensão separada de PC0–PC6
- **Não é referência para:**
  - maturidade de processo SOSE (PC0–PC6)
  - operating model, processos ou entidade jurídica
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `iso_37004_2023`; nenhum nível de maturidade é reproduzido.
- **Limitações semânticas:** Maturidade de governança não equivale a maturidade de processo PC0–PC6 nem a status de admissão.
- **Gate de claim:** `citavel_com_ressalva`
- **Confiança:** `media` — Designação e ano declarados na issue; URL, título oficial e termos de acesso ausentes. A verificação de 2026-12-18 não leu a página: o site exibiu verificação anti-bot.

### `iso_dis_37014`

- **Título:** ISO/DIS 37014 (grupos controlados de entidades organizacionais; título oficial a verificar)
- **Publicador / autoridade:** ISO — organismo internacional de normalização (documento em desenvolvimento)
- **Edição/versão:** DIS (Draft International Standard), em desenvolvimento (`declarado_na_issue`)
- **Data:** **a verificar** (`ausente`)
- **URL primária:** **a verificar** (não informada na issue)
- **Categoria / status:** `organizational_governance` (Governança organizacional) / `draft`
- **Nível de abstração:** governança de grupos controlados de entidades
- **Referência para:**
  - sinal de que governança de grupos controlados é tema em normalização, a ser acompanhado
- **Não é referência para:**
  - norma publicada ou aprovada
  - fonte de definição de grupo, controle ou subsidiária em SOSE
  - qualquer claim normativo
- **Acesso:** A verificar: condições de acesso e licença não foram conferidas na fonte primária (nenhuma URL foi acessada nesta entrega).
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Só como "ISO/DIS 37014 (draft em desenvolvimento)"; nunca como norma. Ao ser publicada, registrar nova entrada e marcar esta como substituída.
- **Limitações semânticas:** Conteúdo pode mudar até a publicação; nada derivado dele é estável.
- **Gate de claim:** `somente_como_draft`
- **Confiança:** `baixa` — Status de draft declarado na issue; data, estágio exato e URL ausentes. A verificação de 2026-12-18 não leu a página: o site exibiu verificação anti-bot.

### `ms_d365_org_hierarchies`

- **Título:** Plan your organizational hierarchy (Dynamics 365 Finance & Operations, Microsoft Learn)
- **Publicador / autoridade:** Microsoft — fornecedor de software (documentação de produto)
- **Edição/versão:** documentação online contínua, sem número de versão (`verificado_na_fonte_primaria`)
- **Data:** 2026-09-01 (`verificado_na_fonte_primaria`)
- **URL primária:** https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/fin-ops/organization-administration/plan-organizational-hierarchy
- **Categoria / status:** `legal_entity_hierarchy` (Hierarquia de entidade jurídica) / `documentacao_de_implementacao`
- **Nível de abstração:** exemplo de implementação em ERP
- **Referência para:**
  - exemplo ilustrativo de distinção entre legal entities e operating units
  - exemplo ilustrativo de múltiplas hierarquias organizacionais simultâneas
- **Não é referência para:**
  - ontologia normativa de organização ou de entidade jurídica
  - requisito de produto SOSE ou modelo de ERP a reproduzir
  - evidência de prática setorial
- **Acesso:** Página pública, sem login. A licença da documentação não aparece no conteúdo da página.
- **Reprodução:** Default conservador até verificação: tratar como conteúdo protegido; não reproduzir texto, tabelas, figuras, hierarquias nem identificadores além da identificação factual curta (título, edição, nomes de conceitos de topo).
- **Como SOSE cita:** Citar como `ms_d365_org_hierarchies` com data de acesso; uso apenas ilustrativo.
- **Limitações semânticas:** Documentação viva sem versão: o conteúdo pode mudar sem aviso; registrar data de acesso a cada uso.
- **Verificação na fonte primária:**
  - edição (2026-12-18): A página não tem número de versão: é documentação online contínua.
  - data (2026-12-18): Metadado updated_at da página (2026-09-01T01:05:00Z): última atualização, não data de edição.
  - URL (2026-12-18): Página pública do Microsoft Learn, sem login.
- **Gate de claim:** `somente_ilustrativo`
- **Confiança:** `alta` — Título, data de atualização e URL conferidos em 2026-12-18; a página muda sem aviso, então a data vale como data de acesso.

## 6. Lacunas

| ID | Fonte | Lacuna |
| --- | --- | --- |
| G01 | todas | Verificação na fonte primária feita em 2026-12-18, exceto em iso.org e tmforum.org, que exibiram verificação anti-bot: as entradas ISO e TM Forum mantêm os valores declarados na issue. |
| G02 | todas | Termos de reuso conferidos onde a página os declara (MIT, ASCM, ISA, BIAN); termos de uso da APQC, da IEC, da ISO, da TM Forum e do Microsoft Learn não foram lidos. |
| G03 | todas | Não há fonte normativa registrada para hierarquia de entidade jurídica; a única entrada da categoria é ilustrativa. |
| G04 | `apqc_pcf_cross_industry_v8_0` | Fechada em 2026-12-18: data 2026-02-27 conferida no site da APQC. |
| G05 | `apqc_pcf_industry_specific` | Ausente: edição/versão, data. A APQC lista 19 versões setoriais, cada uma com edição e data próprias; cada setor usado vira entrada própria. |
| G06 | `ascm_scor_ds` | Ausente: edição/versão, data. O site da ASCM (conferido em 2026-12-18) não informa número de versão nem data. |
| G07 | `iec_62264` | Ausente: edição/versão, data, URL primária (entrada de série). O webstore da IEC (2026-12-18) lista IEC 62264-1:2013, edição 2.0, publicada em 2013-05-22 (https://webstore.iec.ch/en/publication/6675), e as partes 2 a 6; cada parte usada vira entrada própria. |
| G08 | `tmf_etom_gb921_v26_0` | Ausente: data. tmforum.org exibiu verificação anti-bot em 2026-12-18. |
| G09 | `iso_37004_2023` | Ausente: URL primária. iso.org exibiu verificação anti-bot em 2026-12-18. |
| G10 | `iso_dis_37014` | Ausente: data, URL primária. iso.org exibiu verificação anti-bot em 2026-12-18; estágio atual não conferido. |
| G11 | `ms_d365_org_hierarchies` | Fechada em 2026-12-18: data de atualização 2026-09-01 conferida no Microsoft Learn. |

## 7. Política de atualização e proveniência

- **`registry_versioning`:** SemVer em `registry_version`: MAJOR muda o esquema; MINOR adiciona fonte, edição ou verificação; PATCH corrige metadado sem mudar semântica.
- **`new_edition`:** Nova edição de um framework gera entrada nova com `id` que inclui a edição; a antiga recebe `superseded_by` e nunca é editada para outra edição nem removida, para preservar a proveniência de claims que a citam.
- **`verification`:** Passar um campo a `verificado_na_fonte_primaria` exige `verified_on` (data ISO) e `verification_note` (o que foi conferido e onde).
- **`snapshot`:** O snapshot de proveniência guarda só metadados (título, edição, data, URL, data de acesso e, opcionalmente, SHA-256 de cópia mantida fora do repositório); nenhum conteúdo protegido entra no repositório.
- **`draft_publication`:** Quando um draft for publicado, registrar a norma em entrada nova e marcar o draft com `superseded_by`.
- **`claims`:** Claims em outros documentos citam `source_id` + edição; crosswalks são autorais e referenciam a origem.
