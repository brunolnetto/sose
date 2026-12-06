# Modelo de unidades organizacionais, identidades legais e relações estruturais (#787)

- **Status:** modelo de referência e vocabulário (domain modeling / research); **não** é PRD, TRD nem ADR, não é API de runtime e não amplia `OrganizationDefinition`.
- **Versão do modelo:** `1.0.0` (machine-readable: [`organization-structure-model.v1.json`](organization-structure-model.v1.json)).
- **Rastreamento:** #787 → #781 → #779. Depende de #784 ([auditoria de ativos](organization-assets-baseline-audit.md), lacuna L1) e #785 ([registro de frameworks](organization-reference-frameworks.md)). Relacionadas: #788 (dimensões de operating model), #789 (direitos de decisão e delegação), #783 (catálogo e reconciliação).
- **Verificação:** `tests/unit/sose/examples/test_organization_structure_model.py` contém o validador do modelo: todo exemplo valida sem violação e todo contraexemplo produz exatamente a violação que declara; cada invariante tem contraexemplo. `tests/unit/sose/examples/test_organization_structure_model_docs.py` confere a coerência interna da JSON, resolve cada campo SOSE citado contra o código e compara as tabelas deste documento com a JSON.
- **Impacto documental:** nenhum contrato, ADR ou runtime muda. As decisões da §2 são decisões de modelagem deste modelo de referência; incorporar qualquer uma delas a um contrato de runtime exige ADR própria.

## 1. Escopo, proveniência e limites

O modelo dá nome e tipo a organização, grupo, entidade legal, unidades, locais, arranjos interorganizacionais e partes externas, e às relações entre eles, de modo que "quem é dono", "quem controla", "quem opera", "quem pertence a quê em qual visão", "quem delega", "quem contrata", "quem presta serviço" e "quem troca informação" sejam perguntas distintas.

- **Definições autorais.** Todas as definições têm `provenance: sose_autoral`: são hipóteses de modelagem SOSE, não citações. Nenhuma fonte do registro #785 é usada como autoridade (o próprio registro não tem fonte normativa para hierarquia de entidade jurídica, lacuna G03).
- **Sem fatos legais.** O modelo não define critérios jurídicos de nenhuma jurisdição (limiar de controle, conceito legal de subsidiária, consolidação). Toda relação de ownership, controle, delegação ou contrato cita uma fonte de autoridade; os exemplos usam só identificadores, jurisdições e referências sintéticos (`SYN-…`, `synthetic`, `synthetic:…`).
- **Sem mudança de runtime.** O mapeamento (§6) liga o modelo aos contratos atuais por *binding* explícito e por correspondência conceitual; nenhum campo é adicionado a `OrganizationDefinition`, `ProcessComponent`, `BoundaryBinding` ou `PhysicalPoolRef`.
- **Fora de escopo:** pessoas naturais, cargos e atores (guardrail do #781); dimensões de operating model (#788); direitos de decisão (#789); arquétipos (#782).

## 2. Decisões de modelagem

- **MD-01** — **Kind × papel.** Cada nó tem exatamente um `kind`. Controladora, controlada, subsidiária, franqueador, franqueado, parceiros de arranjo, parceiro contratual, cliente, fornecedor, regulador e terceirizado são **papéis**: derivam de uma relação (ou de `external_roles`) e nunca são kinds. A mesma entidade pode ser controladora de uma e controlada por outra.
- **MD-02** — **Identidade legal só em `legal_entity`.** Unidade, local, arranjo, grupo e organização nunca carregam `legal_identity`. Quando uma unidade tem veículo legal próprio, ele é outro nó `legal_entity`, ligado à unidade por `organizational_membership` (visão legal) ou `operational_responsibility`. Isso impede fundir entidade legal e unidade operacional.
- **MD-03** — **Relações declaradas, nunca derivadas.** Nenhuma relação é inferida de outra. Ownership não implica controle; controle não implica ownership; troca de informação, prestação de serviço e contrato não implicam ownership, controle nem delegação (campo `does_not_imply`). Um campo `derived_from` é recusado.
- **MD-04** — **Várias hierarquias.** `organizational_membership` exige uma visão (`legal`, `operational`, `functional`, `geographic`). Cada visão é uma floresta própria em cada instante (no máximo um contêiner por nó, sem ciclos); visões diferentes podem dar contêineres diferentes ao mesmo nó. O grafo de controle é acíclico e separado.
- **MD-05** — **Validade temporal.** Toda relação tem `valid_from` e `valid_to` (nulo = vigente), intervalo semiaberto `[valid_from, valid_to)`. Cardinalidades e aciclicidade valem em cada instante, não no histórico inteiro.
- **MD-06** — **Fonte de autoridade.** `legal_ownership`, `control`, `delegation` e `contract` exigem `authority_source` (`kind` do vocabulário + `reference`); nas demais é opcional.
- **MD-07** — **Controle exclusivo × conjunto.** Em cada instante, uma entidade tem no máximo um controlador `sole`, ou vários `joint`, nunca os dois. SOSE não define quando há controle: a fonte de autoridade define.
- **MD-08** — **Contratos só entre quem tem capacidade jurídica.** Partes de `contract` são entidades legais ou partes externas; unidades não contratam. Pelo menos uma parte de `contract` e de `information_exchange` é interna.
- **MD-09** — **Parte externa não é interna.** `external_party` não participa de `organizational_membership`, `control`, `operational_responsibility`, `delegation` nem `affiliation`; pode ser dona minoritária (`legal_ownership`), parte de contrato, terceirizada (`shared_service_provision` com papel `outsourcer`) e participante de troca de informação.
- **MD-10** — **Responsabilidade operacional única.** Em cada instante, um destino operável (unidade ou local pontual) tem no máximo um responsável operacional.
- **MD-11** — **Binding com SOSE só na estrutura operacional.** Um nó `organization`, unidade ou local pontual pode ser vinculado a (`organization_id`, `component_id`, `owner_id`) de uma `OrganizationDefinition`. Entidade legal, grupo, região, arranjo e parte externa não são vinculados: chega-se à entidade legal de um componente pela visão legal da unidade vinculada. Cada componente tem no máximo um nó vinculado.
- **MD-12** — **Namespaces disjuntos.** Identidade legal é separada de `organization_id`, `owner_id`, `component_id`, `correlation_id` e `job_id` (§6); um identificador legal não pode ser reutilizado como id SOSE, e `correlation_id` não é campo de nenhum registro do modelo.

## 3. Glossário tipado

### 3.1 Kinds

| Termo | Rótulo | Categoria | Pessoa jurídica | Interno | Definição |
| --- | --- | --- | --- | --- | --- |
| `organization` | Organização | `grouping` | não | sim | Perímetro de análise nomeado: o conjunto de entidades, unidades e locais que um modelo trata como uma organização. Pode corresponder a uma entidade legal, a várias ou a nenhuma. |
| `organizational_group` | Grupo organizacional / econômico | `grouping` | não | sim | Conjunto de entidades legais tratadas em conjunto por estarem ligadas por controle ou ownership declarados. O grupo não tem capacidade jurídica própria neste modelo. |
| `legal_entity` | Entidade legal | `legal` | sim | sim | Ente com identidade legal própria reconhecida por uma autoridade de registro, capaz de ser parte em contratos e de ser possuído ou controlado. SOSE não define regras jurídicas de nenhuma jurisdição; a identidade é sempre acompanhada da fonte que a reconhece. |
| `business_unit` | Unidade de negócio | `unit` | não | sim | Agrupamento interno orientado a um negócio, mercado ou linha de produto, com responsabilidade por resultados. Pode atravessar várias entidades legais. |
| `operating_unit` | Unidade operacional | `unit` | não | sim | Unidade interna que executa operações (processos, atendimento, produção). Na visão legal pertence a no máximo uma entidade legal em cada instante; uma operação que atravessa entidades é uma `business_unit` ou um conjunto de unidades. Não é pessoa jurídica: quando existe uma entidade legal dedicada, ela é outro nó, ligado por relação explícita. |
| `department` | Departamento | `unit` | não | sim | Subdivisão funcional interna (finanças, compras, TI) de uma entidade legal ou unidade. |
| `shared_service_unit` | Unidade de serviços compartilhados | `unit` | não | sim | Unidade interna que presta serviços a outras unidades ou entidades do mesmo perímetro. Prestar serviço não confere propriedade, controle nem autoridade sobre os consumidores. |
| `site` | Site | `location` | não | sim | Local físico onde a organização opera. |
| `plant` | Planta | `location` | não | sim | Site dedicado a produção ou transformação. |
| `branch` | Filial | `location` | não | sim | Ponto local de atendimento ou operação de uma entidade legal, sem identidade legal própria neste modelo. |
| `region` | Região | `location` | não | sim | Agrupamento geográfico de locais e unidades; usado como contêiner da visão geográfica. |
| `local_operation` | Operação local | `location` | não | sim | Presença operacional em um local sem site próprio (quiosque, operação em instalação de terceiro). |
| `franchise_network` | Rede de franquia | `arrangement` | não | sim | Arranjo de entidades legais independentes ligadas por contratos de franquia e afiliação. Não implica hierarquia societária. |
| `joint_venture` | Joint venture | `arrangement` | não | sim | Arranjo entre parceiros para um empreendimento comum. Quando existe veículo legal, ele é um nó `legal_entity` próprio, afiliado com papel `jv_vehicle` e sob controle conjunto declarado. |
| `consortium` | Consórcio | `arrangement` | não | sim | Arranjo contratual entre entidades para executar um objeto comum, com ou sem líder, sem veículo legal implícito. |
| `alliance` | Aliança | `arrangement` | não | sim | Arranjo de cooperação entre entidades legais independentes, sem controle nem ownership implícitos. |
| `external_party` | Parte externa | `external` | não modelado | não | Ente fora do perímetro analisado (cliente, fornecedor, regulador, terceirizado, parceiro contratual). Participa de contratos, troca de informação e prestação de serviço, mas nunca de hierarquias internas. Sua natureza jurídica não é modelada. |

### 3.2 Papéis

| Termo | Rótulo | Definido por | Definição |
| --- | --- | --- | --- |
| `controlling_entity` | Entidade controladora | `control.source` | Papel da entidade legal na origem de uma relação `control` vigente. |
| `controlled_entity` | Entidade controlada | `control.target` | Papel da entidade legal no destino de uma relação `control` vigente. |
| `subsidiary` | Subsidiária | `control.target` | Entidade controlada por outra entidade legal. SOSE não fixa limiar de participação nem critério jurídico: a relação `control` cita a fonte de autoridade que a sustenta. |
| `franchisor` | Franqueador | `affiliation.arrangement_role` | Papel de entidade legal afiliada a uma `franchise_network` que concede a franquia, normalmente também parte de contratos `franchise`. |
| `franchisee` | Franqueado | `affiliation.arrangement_role` | Papel de entidade legal independente afiliada a uma `franchise_network` que opera sob contrato de franquia. |
| `jv_partner` | Parceiro de joint venture | `affiliation.arrangement_role` | Papel de entidade legal afiliada a uma `joint_venture` como parceira. |
| `jv_vehicle` | Veículo de joint venture | `affiliation.arrangement_role` | Papel da entidade legal criada para a joint venture, afiliada a ela e normalmente sob controle conjunto declarado dos parceiros. |
| `consortium_leader` | Líder de consórcio | `affiliation.arrangement_role` | Papel de entidade legal afiliada a um `consortium` que o representa ou coordena, sem controlar os demais membros. |
| `consortium_member` | Membro de consórcio | `affiliation.arrangement_role` | Papel de entidade legal afiliada a um `consortium` (o líder usa `consortium_leader`). |
| `alliance_partner` | Parceiro de aliança | `affiliation.arrangement_role` | Papel de entidade legal afiliada a uma `alliance`. |
| `contractual_partner` | Parceiro contratual | `contract.source, contract.target, external_party.external_roles` | Papel de qualquer parte (entidade legal ou parte externa) em uma relação `contract` vigente. Unidades não são partes de contrato. |
| `customer` | Cliente | `external_party.external_roles` | Papel de parte externa que adquire bens ou serviços. |
| `supplier` | Fornecedor | `external_party.external_roles` | Papel de parte externa que fornece bens ou serviços. |
| `regulator` | Regulador | `external_party.external_roles` | Papel de parte externa com autoridade regulatória sobre a organização; recebe informação ou emite decisões citáveis como fonte de autoridade. |
| `outsourcer` | Terceirizado | `external_party.external_roles` | Papel de parte externa que presta serviço operacional à organização (origem de `shared_service_provision` externa). |

### 3.3 Exemplos, contraexemplos e mapeamento SOSE por termo

#### `organization`

- **Exemplo:** Uma organização de varejo analisada como o conjunto de duas entidades legais e suas lojas.
- **Contraexemplo:** Um `organization_id` de `OrganizationDefinition` não é, por si, uma organização deste modelo: é identidade de configuração/admissão de uma composição.
- **SOSE:** Pode ser vinculada a uma `OrganizationDefinition` por binding explícito; `organization_id` continua identidade de configuração e nunca identidade legal.

#### `organizational_group`

- **Exemplo:** Uma holding e as entidades que ela controla, agrupadas na visão legal.
- **Contraexemplo:** Uma rede de franquias sem controle societário entre os membros (é `franchise_network`, não grupo).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `legal_entity`

- **Exemplo:** Uma sociedade registrada com identificador e autoridade de registro declarados.
- **Contraexemplo:** Uma unidade operacional, um departamento ou uma loja (não têm identidade legal própria neste modelo).
- **Contraexemplo:** Uma rede de franquias ou um consórcio sem veículo legal.
- **SOSE:** Nenhum contrato SOSE atual carrega identidade legal; `legal_identity` existe só neste modelo e é separada de `organization_id`, `owner_id`, `component_id` e `correlation_id`.

#### `business_unit`

- **Exemplo:** Uma unidade de varejo que reúne operações de duas entidades legais do mesmo grupo.
- **Contraexemplo:** Uma subsidiária (é `legal_entity` no papel `controlled_entity`).
- **SOSE:** Pode ser vinculada a componentes de uma `OrganizationDefinition` por binding; não é `owner_id`.

#### `operating_unit`

- **Exemplo:** Um centro de distribuição operado por uma entidade legal que também opera outras unidades.
- **Contraexemplo:** Uma unidade operacional com registro legal próprio modelada como um único nó (a entidade legal deve ser um nó separado).
- **SOSE:** É o alvo natural de binding com `ProcessComponent` (`component_id`/`owner_id`): a unidade responde pela operação do componente; o componente não vira unidade.

#### `department`

- **Exemplo:** O departamento de compras de uma unidade de negócio.
- **Contraexemplo:** Um fornecedor externo que executa compras (é `external_party` com papel `outsourcer`).
- **SOSE:** Pode ser vinculado a componentes por binding; sem contrato SOSE próprio.

#### `shared_service_unit`

- **Exemplo:** Um centro de serviços financeiros que processa contas a pagar para duas subsidiárias.
- **Contraexemplo:** Um prestador terceirizado (é `external_party` com papel `outsourcer`).
- **SOSE:** Pode ser vinculada a componentes por binding. Recursos compartilhados em SOSE (`PhysicalPoolRef` com escopo `shared`) são escopo de recurso, não unidade de serviço.

#### `site`

- **Exemplo:** Um endereço com armazém e escritório.
- **Contraexemplo:** Uma região comercial (é `region`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `plant`

- **Exemplo:** Uma fábrica.
- **Contraexemplo:** A entidade legal dona da fábrica (é `legal_entity`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `branch`

- **Exemplo:** Uma agência local de atendimento.
- **Contraexemplo:** Uma subsidiária local com registro próprio (é `legal_entity`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `region`

- **Exemplo:** Região Sul contendo três sites.
- **Contraexemplo:** Uma jurisdição usada como fonte de identidade legal (é atributo de `legal_identity`, não região).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `local_operation`

- **Exemplo:** Uma operação de coleta dentro do armazém de um cliente.
- **Contraexemplo:** O cliente que hospeda a operação (é `external_party`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `franchise_network`

- **Exemplo:** Um franqueador e dois franqueados independentes afiliados à mesma rede.
- **Contraexemplo:** Um grupo em que o franqueador controla os franqueados (então há `control`, declarado à parte).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `joint_venture`

- **Exemplo:** Dois parceiros com controle conjunto sobre um veículo legal afiliado à joint venture.
- **Contraexemplo:** A joint venture modelada como pessoa jurídica sem nó `legal_entity` separado.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `consortium`

- **Exemplo:** Duas entidades afiliadas a um consórcio, uma no papel de líder.
- **Contraexemplo:** Um consórcio tratado como controlador dos membros.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `alliance`

- **Exemplo:** Duas transportadoras que compartilham rotas por acordo de aliança.
- **Contraexemplo:** Uma subsidiária descrita como "aliada" da controladora.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `external_party`

- **Exemplo:** Um regulador que recebe relatórios.
- **Exemplo:** Um terceirizado que presta serviço de folha.
- **Contraexemplo:** Um cliente membro de um departamento.
- **Contraexemplo:** Um fornecedor com delegação interna de autoridade.
- **SOSE:** Cliente/fornecedor em SOSE aparecem como entidades de domínio (`entity_id`) ou como `instance_key` de fixtures; nenhum deles é unidade organizacional.

#### `controlling_entity`

- **Exemplo:** Holding com controle exclusivo (`sole`) de uma subsidiária.
- **Contraexemplo:** Entidade que só detém participação minoritária sem controle declarado (é origem de `legal_ownership`, não de `control`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `controlled_entity`

- **Exemplo:** Veículo de joint venture sob controle conjunto de dois parceiros.
- **Contraexemplo:** Unidade operacional (não pode ser destino de `control`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `subsidiary`

- **Exemplo:** Entidade controlada por uma holding desde uma data declarada.
- **Contraexemplo:** Entidade com 30% detidos por outra sem `control` declarado.
- **Contraexemplo:** Filial sem identidade legal (é `branch`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `franchisor`

- **Exemplo:** Entidade que licencia marca e padrão operacional a franqueados.
- **Contraexemplo:** Franqueador tratado como controlador dos franqueados sem `control` declarado.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `franchisee`

- **Exemplo:** Entidade independente que opera duas lojas da rede.
- **Contraexemplo:** Loja própria do franqueador (é `site`/`operating_unit` do franqueador).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `jv_partner`

- **Exemplo:** Parceiro com controle conjunto sobre o veículo da joint venture.
- **Contraexemplo:** O próprio veículo legal (papel `jv_vehicle`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `jv_vehicle`

- **Exemplo:** Sociedade de propósito específico controlada em conjunto por dois parceiros.
- **Contraexemplo:** A joint venture (arranjo) tratada como se fosse o próprio veículo legal.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `consortium_leader`

- **Exemplo:** Entidade que coordena a execução do objeto do consórcio.
- **Contraexemplo:** Líder tratado como controlador dos membros.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `consortium_member`

- **Exemplo:** Entidade que executa parte do objeto do consórcio.
- **Contraexemplo:** Entidade controlada pelo líder do consórcio por esse motivo.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `alliance_partner`

- **Exemplo:** Transportadora que compartilha rotas com outra.
- **Contraexemplo:** Parceiro de aliança tratado como membro da hierarquia interna.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `contractual_partner`

- **Exemplo:** Fornecedor com contrato de fornecimento com uma entidade legal.
- **Contraexemplo:** Departamento como parte de contrato (o contrato é da entidade legal).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `customer`

- **Exemplo:** Parte externa com contrato `sale` com uma entidade legal.
- **Contraexemplo:** Cliente como membro da visão operacional.
- **SOSE:** Clientes em SOSE são entidades de domínio (por exemplo pedidos O2C), não unidades organizacionais.

#### `supplier`

- **Exemplo:** Parte externa com contrato `supply`.
- **Contraexemplo:** Fornecedor que recebe delegação de autoridade interna.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `regulator`

- **Exemplo:** Regulador que recebe relatório periódico (`information_exchange`).
- **Contraexemplo:** Regulador como controlador de uma entidade legal.
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

#### `outsourcer`

- **Exemplo:** Prestador externo de processamento de folha.
- **Contraexemplo:** Unidade de serviços compartilhados interna (é `shared_service_unit`).
- **SOSE:** Sem contrato SOSE correspondente; só existe neste modelo de referência.

## 4. Relações tipadas

Direção: sempre de `source` para `target`. Cardinalidade em cada instante.

| Relação | Origem | Destino | Cardinalidade (por origem / por destino) | Autoridade | Atributos | Não implica |
| --- | --- | --- | --- | --- | --- | --- |
| `legal_ownership` | `legal_entity`, `external_party` | `legal_entity` | 0..n / 0..n | `required` | — | `control`, `operational_responsibility`, `delegation` |
| `control` | `legal_entity` | `legal_entity` | 0..n / 0..1 sole ou 0..n joint, sem mistura | `required` | `control_mode`: `sole`, `joint` | `legal_ownership`, `operational_responsibility`, `delegation` |
| `operational_responsibility` | `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` | `operating_unit`, `department`, `site`, `plant`, `branch`, `local_operation` | 0..n / 0..1 | `optional` | — | `legal_ownership`, `control`, `organizational_membership` |
| `organizational_membership` | `organizational_group`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `region`, `local_operation` | `organization`, `organizational_group`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `region` | 0..1 por visão / 0..n | `optional` | `view`: `legal`, `operational`, `functional`, `geographic` | `legal_ownership`, `control`, `delegation` |
| `delegation` | `organization`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` | `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` | 0..n / 0..n | `required` | `scope`: texto | `legal_ownership`, `control`, `organizational_membership` |
| `contract` | `legal_entity`, `external_party` | `legal_entity`, `external_party` | 0..n / 0..n | `required` | `contract_type`: `franchise`, `supply`, `sale`, `outsourcing`, `service_level`, `joint_venture_agreement`, `consortium_agreement`, `alliance_agreement`, `other` | `legal_ownership`, `control`, `delegation`, `organizational_membership` |
| `affiliation` | `legal_entity` | `franchise_network`, `joint_venture`, `consortium`, `alliance` | 0..n / 0..n | `optional` | `arrangement_role`: `franchisor`, `franchisee`, `jv_partner`, `jv_vehicle`, `consortium_leader`, `consortium_member`, `alliance_partner` | `legal_ownership`, `control`, `organizational_membership` |
| `shared_service_provision` | `legal_entity`, `shared_service_unit`, `external_party` | `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` | 0..n / 0..n | `optional` | `scope`: texto | `legal_ownership`, `control`, `delegation`, `organizational_membership` |
| `information_exchange` | `organization`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `region`, `local_operation`, `external_party` | `organization`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `region`, `local_operation`, `external_party` | 0..n / 0..n | `optional` | — | `legal_ownership`, `control`, `delegation`, `organizational_membership`, `operational_responsibility` |

- **`legal_ownership`** (Ownership legal): A origem detém participação societária (ou direito de propriedade equivalente reconhecido) no destino.
- **`control`** (Controle): A origem controla o destino segundo a fonte de autoridade citada; `control_mode` distingue controle exclusivo (`sole`) de conjunto (`joint`). SOSE não fixa limiar nem critério jurídico.
- **`operational_responsibility`** (Responsabilidade operacional): A origem responde pela operação do destino (unidade ou local).
- **`organizational_membership`** (Pertencimento organizacional): A origem pertence ao destino em uma visão declarada (`view`). Cada visão é uma hierarquia própria.
- **`delegation`** (Delegação): A origem delega ao destino uma autoridade de escopo declarado (`scope`), por instrumento citado. O detalhe de direitos de decisão é do #789.
- **`contract`** (Contrato): A origem e o destino são partes de um contrato de tipo declarado; a direção vai de quem concede/fornece para quem recebe. Só entidades legais e partes externas são partes; pelo menos uma parte é interna.
- **`affiliation`** (Afiliação): A entidade legal de origem participa do arranjo de destino com o papel declarado (`arrangement_role`).
- **`shared_service_provision`** (Provisão de serviço compartilhado): A origem presta ao destino o serviço declarado (`scope`). Origem externa precisa do papel `outsourcer`.
- **`information_exchange`** (Troca de informação): A origem envia informação ao destino. Não implica nenhuma outra relação; pelo menos uma das partes é interna.

Fontes de autoridade (`authority_source.kind`): `registry_record`, `shareholder_record`, `shareholder_agreement`, `contract_document`, `board_resolution`, `delegation_instrument`, `regulatory_decision`, `internal_policy`, `declared_by_modeler`.

## 5. Visões (hierarquias)

| Visão | Relações | Membros | Contêineres | Propósito |
| --- | --- | --- | --- | --- |
| `legal` | `organizational_membership`, `control` | `organizational_group`, `legal_entity`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation` | `organization`, `organizational_group`, `legal_entity` | Em qual entidade legal cada unidade/local está e a que grupo cada entidade pertence; o controle entre entidades legais é um grafo acíclico separado. |
| `operational` | `organizational_membership` | `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation` | `organization`, `business_unit`, `operating_unit`, `shared_service_unit` | Como a operação é organizada, possivelmente atravessando entidades legais. |
| `functional` | `organizational_membership` | `operating_unit`, `department`, `shared_service_unit` | `organization`, `business_unit`, `operating_unit`, `department`, `shared_service_unit` | Linhas funcionais (finanças, compras, TI) independentes da estrutura legal. |
| `geographic` | `organizational_membership` | `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `region`, `local_operation` | `region` | Agrupamento de unidades e locais por região; regiões podem se aninhar. |

Papéis de arranjo por kind: `franchise_network` → `franchisor`, `franchisee`; `joint_venture` → `jv_partner`, `jv_vehicle`; `consortium` → `consortium_leader`, `consortium_member`; `alliance` → `alliance_partner`.

## 6. Identidades e mapeamento para os contratos SOSE

### 6.1 Namespaces de identidade

| Identidade | Escopo | Contrato SOSE | Papel | Não é |
| --- | --- | --- | --- | --- |
| `node_id` | modelo de referência | — | Identidade de um nó deste modelo (organização, entidade, unidade, local, arranjo, parte externa). | Não é identidade legal nem identidade de runtime SOSE. |
| `legal_identity` | modelo de referência | — | Identidade legal de um nó `legal_entity`: esquema, identificador, jurisdição e fonte de autoridade. | Não existe em nenhum contrato SOSE atual; não pode coincidir com `organization_id`, `owner_id`, `component_id` nem `correlation_id`. |
| `organization_id` | runtime SOSE | `src/sose/composition/organization.py::OrganizationDefinition.organization_id`<br>`src/sose/composition/organization_snapshot.py::OrganizationSnapshot.organization_id`<br>`src/sose/core/resource_identity.py::ResourceAddress.organization_id` | Identidade de configuração/admissão de uma composição e chave de escopo de recurso físico. | Não é entidade legal, grupo nem unidade; um nó só se relaciona a ele por binding explícito. |
| `owner_id` | runtime SOSE | `src/sose/composition/organization.py::ProcessComponent.owner_id`<br>`src/sose/composition/organization.py::PhysicalPoolRef.owner_id`<br>`src/sose/core/events.py::DomainEvent.owner_id` | Namespace de escrita durável de um componente (e, em `PhysicalPoolRef`, escopo do pool). | Não é ownership legal nem responsabilidade operacional; ownership legal é a relação `legal_ownership`. |
| `component_id` | runtime SOSE | `src/sose/composition/organization.py::ProcessComponent.component_id`<br>`src/sose/composition/organization.py::ScheduledJob.component_id` | Identidade de um componente de processo dentro de uma `OrganizationDefinition`. | Não é unidade organizacional; uma unidade responde por componentes via binding. |
| `correlation_id` | runtime SOSE | `src/sose/core/events.py::Command.correlation_id`<br>`src/sose/core/events.py::DomainEvent.correlation_id` | Agrupa eventos de um fluxo de negócio. | Não tem significado estrutural: nenhum nó, relação ou binding é derivado dele, e ele não é campo de nenhum registro deste modelo. |
| `job_id` | runtime SOSE | `src/sose/composition/organization.py::ScheduledJob.job_id` | Identidade de um job agendado de componente. | Não é organização nem unidade. |

### 6.2 Correspondência com os contratos atuais (sem mudança de runtime)

| Conceito | Contrato SOSE | Mapeamento |
| --- | --- | --- |
| organization (nó) ↔ OrganizationDefinition | `src/sose/composition/organization.py::OrganizationDefinition` | Binding opcional `node` → `organization_id`. A definição continua sendo só configuração de componentes, fronteiras, jobs e pools; não ganha campos. |
| operating_unit / business_unit / department / shared_service_unit / local ↔ ProcessComponent | `src/sose/composition/organization.py::ProcessComponent` | Binding `node` → (`organization_id`, `component_id`, `owner_id`): a unidade responde pela operação do componente. Cada componente tem no máximo um nó vinculado. |
| information_exchange ↔ BoundaryBinding | `src/sose/composition/organization.py::BoundaryBinding` | Uma `BoundaryBinding` entre componentes vinculados a nós distintos é uma instância possível de `information_exchange` entre esses nós; nunca de `control`, `delegation` nem `legal_ownership`. |
| shared_service_provision ↔ PhysicalPoolRef (escopo `shared`) | `src/sose/composition/organization.py::PhysicalPoolRef` | Um pool físico compartilhado é escopo de recurso. Usá-lo não cria `shared_service_provision`, ownership nem controle; a provisão de serviço é declarada à parte. |
| external_party ↔ entidades de domínio | `src/sose/core/events.py::DomainEvent` | Clientes e fornecedores nos domínios SOSE são `entity_id` de StateCharts; o modelo não os transforma em unidades nem em nós internos. |

Bindings ficam no registro `binding` (`id`, `node`, `organization_id`, `component_id`, `owner_id`) e só apontam para os kinds `organization`, `business_unit`, `operating_unit`, `department`, `shared_service_unit`, `site`, `plant`, `branch`, `local_operation`. O binding não cria `organization_id` nem altera a `OrganizationDefinition`: ele registra que um nó deste modelo responde pela operação de um componente já definido.

## 7. Registros tipados e invariantes

### 7.1 Registros

| Registro | Campos obrigatórios | Campos opcionais |
| --- | --- | --- |
| `node` | `id`, `kind`, `label` | `legal_identity`, `external_roles` |
| `legal_identity` | `scheme`, `identifier`, `jurisdiction`, `authority_source` | — |
| `authority_source` | `kind`, `reference` | — |
| `relation` | `id`, `type`, `source`, `target`, `valid_from`, `valid_to`, `authority_source` | `view`, `control_mode`, `contract_type`, `arrangement_role`, `scope` |
| `binding` | `id`, `node`, `organization_id`, `component_id`, `owner_id` | — |

### 7.2 Invariantes

Cada código é produzido pelo validador de `tests/unit/sose/examples/test_organization_structure_model.py` e tem pelo menos um contraexemplo na §8.

| Código | Invariante |
| --- | --- |
| `unknown_field` | Cada registro (nó, identidade legal, relação, fonte de autoridade, binding) só aceita os campos do seu tipo e traz todos os obrigatórios; `correlation_id`, `owner_id` ou qualquer campo extra em nó/relação é recusado. |
| `derived_relation` | Relações são declaradas, nunca derivadas: o campo `derived_from` é recusado. |
| `duplicate_id` | Identificadores de nó, relação e binding são únicos no modelo. |
| `unknown_kind` | Todo nó tem exatamente um `kind` do glossário (papéis não são kinds). |
| `unknown_relation_type` | Toda relação tem um `type` do catálogo de relações. |
| `dangling_endpoint` | Origem e destino de toda relação são nós do modelo. |
| `self_relation` | Nenhuma relação liga um nó a ele mesmo. |
| `kind_not_allowed_for_relation` | Origem e destino respeitam os kinds permitidos do tipo de relação. |
| `external_only_relation` | `contract` e `information_exchange` têm pelo menos uma parte interna. |
| `legal_identity_on_non_legal_entity` | Só `legal_entity` carrega `legal_identity`: unidade, local, arranjo, grupo ou organização com identidade legal funde conceitos e é recusada. |
| `legal_entity_without_legal_identity` | Toda `legal_entity` declara `legal_identity` com fonte de autoridade. |
| `kind_field_mismatch` | `external_roles` só existe (e é obrigatório e não vazio) em `external_party`; origem externa de `shared_service_provision` tem papel `outsourcer`. |
| `missing_validity` | Toda relação tem `valid_from` (data ISO). |
| `invalid_interval` | `valid_from` e `valid_to` são datas ISO e `valid_to`, quando presente, é posterior a `valid_from` (intervalo semiaberto). |
| `missing_authority` | Tipos com autoridade `required` exigem `authority_source` com `kind` do vocabulário e `reference`. |
| `missing_attribute` | Atributos obrigatórios do tipo (`view`, `control_mode`, `contract_type`, `arrangement_role`, `scope`) estão presentes. |
| `invalid_attribute` | Atributos enumerados usam valores do vocabulário do tipo. |
| `view_not_allowed` | Em `organizational_membership`, membro e contêiner respeitam os kinds da visão declarada. |
| `arrangement_role_mismatch` | O `arrangement_role` é compatível com o kind do arranjo. |
| `multiple_containers_in_view` | Em cada instante, um nó tem no máximo um contêiner por visão. |
| `multiple_operational_responsibles` | Em cada instante, um destino tem no máximo um responsável operacional. |
| `hierarchy_cycle` | Em cada instante, cada visão e o grafo de controle são acíclicos. |
| `conflicting_sole_control` | Em cada instante, uma entidade tem no máximo um controlador `sole` e não mistura `sole` com `joint`. |
| `binding_unknown_node` | Todo binding aponta para um nó do modelo. |
| `binding_kind_not_allowed` | Bindings só apontam para estrutura operacional (organização, unidades, locais pontuais), nunca para entidade legal, grupo, região, arranjo ou parte externa. |
| `component_bound_twice` | Cada (`organization_id`, `component_id`) é vinculado a no máximo um nó. |
| `legal_identifier_reuses_sose_id` | Nenhum identificador legal coincide com `organization_id`, `owner_id` ou `component_id` usados em bindings. |

## 8. Exemplos e contraexemplos

Todos sintéticos. Os registros completos (nós, relações, bindings) estão na JSON.

| Exemplo | Nós | Relações | Bindings | Descrição |
| --- | --- | --- | --- | --- |
| `group_with_multiple_views` | 16 | 28 | 2 | Holding controla duas subsidiárias; uma entidade legal contém duas unidades operacionais; uma unidade de negócio atravessa as duas subsidiárias; uma unidade de serviços compartilhados presta serviço às duas; visões legal, operacional, funcional e geográfica divergem. A segunda subsidiária passa a ser controlada em 2025. |
| `franchise_network_without_ownership` | 6 | 9 | 0 | Franqueador e dois franqueados independentes afiliados a uma rede; contratos de franquia e troca de informação, sem ownership nem controle. |
| `joint_venture_consortium_alliance` | 6 | 14 | 0 | Dois parceiros exercem controle conjunto sobre o veículo legal de uma joint venture; os mesmos parceiros participam de um consórcio sem veículo legal e de uma aliança. |
| `external_parties_and_outsourcing` | 8 | 9 | 1 | Uma entidade legal com uma unidade operacional e um departamento; cliente, fornecedor, regulador, terceirizado e investidor minoritário externos participam só de contratos, ownership minoritário, provisão de serviço e troca de informação. |
| `change_of_control_over_time` | 5 | 4 | 0 | Uma entidade troca de controlador exclusivo: o controle de A termina no mesmo dia em que o de B começa (intervalos semiabertos), e a entidade muda de grupo na visão legal. |

- **`group_with_multiple_views`** demonstra: Uma entidade legal pode conter múltiplas unidades operacionais. Uma organização pode ter várias hierarquias (legal, operacional, funcional, geográfica). Uma unidade operacional não é pessoa jurídica. Relações têm validade temporal e fonte de autoridade.
- **`franchise_network_without_ownership`** demonstra: Uma rede/franquia pode não ter hierarquia societária. Compartilhar dados não implica propriedade, controle ou autoridade.
- **`joint_venture_consortium_alliance`** demonstra: Controle conjunto sem controlador exclusivo. Arranjos sem veículo legal não são pessoas jurídicas.
- **`external_parties_and_outsourcing`** demonstra: Parte externa não é unidade interna. Ownership minoritário sem controle declarado.
- **`change_of_control_over_time`** demonstra: Relações temporais: mesma estrutura em instantes diferentes.

| Contraexemplo | Viola | Descrição |
| --- | --- | --- |
| `relation_with_correlation_id` | `unknown_field` | Troca de informação carrega `correlation_id` como se o fluxo definisse a relação estrutural. |
| `control_derived_from_data_sharing` | `derived_relation` | Controle inferido de troca de informação. |
| `duplicate_node` | `duplicate_id` | Dois nós com o mesmo id. |
| `role_used_as_kind` | `unknown_kind` | `subsidiary` usado como kind (é papel derivado de `control`). |
| `unknown_relation` | `unknown_relation_type` | Relação `owns_data` inexistente. |
| `dangling_target` | `dangling_endpoint` | Relação aponta para nó ausente. |
| `self_control` | `self_relation` | Entidade controla a si mesma. |
| `customer_member_of_department` | `kind_not_allowed_for_relation` | Cliente externo tratado como membro de um departamento. |
| `unit_as_contract_party` | `kind_not_allowed_for_relation` | Unidade operacional como parte de contrato (unidades não têm capacidade jurídica). |
| `ownership_of_operating_unit` | `kind_not_allowed_for_relation` | Ownership legal de uma unidade operacional. |
| `contract_between_externals` | `external_only_relation` | Contrato entre duas partes externas, fora do perímetro. |
| `operating_unit_with_legal_identity` | `legal_identity_on_non_legal_entity` | Unidade operacional com identidade legal (funde unidade e entidade legal). |
| `franchise_network_as_legal_person` | `legal_identity_on_non_legal_entity` | Rede de franquia com identidade legal sem veículo legal separado. |
| `legal_entity_without_identity` | `legal_entity_without_legal_identity` | Entidade legal sem identidade legal declarada. |
| `external_party_without_role` | `kind_field_mismatch` | Parte externa sem papel declarado. |
| `internal_unit_with_external_role` | `kind_field_mismatch` | Unidade interna marcada como fornecedora externa. |
| `non_outsourcer_provides_service` | `kind_field_mismatch` | Cliente externo como provedor de serviço compartilhado. |
| `relation_without_start` | `missing_validity` | Pertencimento sem `valid_from`. |
| `interval_ends_before_start` | `invalid_interval` | `valid_to` anterior a `valid_from`. |
| `control_without_authority` | `missing_authority` | Controle sem fonte de autoridade. |
| `membership_without_view` | `missing_attribute` | Pertencimento sem visão declarada (hierarquia única implícita). |
| `unknown_control_mode` | `invalid_attribute` | Modo de controle fora do vocabulário. |
| `unit_member_of_region_in_legal_view` | `view_not_allowed` | Região usada como contêiner na visão legal. |
| `franchisee_in_alliance` | `arrangement_role_mismatch` | Papel de franqueado em uma aliança. |
| `unit_in_two_legal_entities` | `multiple_containers_in_view` | Unidade em duas entidades legais ao mesmo tempo na visão legal. |
| `two_operators_for_one_site` | `multiple_operational_responsibles` | Dois responsáveis operacionais simultâneos pelo mesmo site. |
| `control_cycle` | `hierarchy_cycle` | A controla B e B controla A. |
| `overlapping_sole_control` | `conflicting_sole_control` | Dois controladores exclusivos com intervalos sobrepostos. |
| `binding_to_missing_node` | `binding_unknown_node` | Binding para nó inexistente. |
| `legal_entity_bound_as_organization` | `binding_kind_not_allowed` | Entidade legal vinculada diretamente a uma composição (funde identidade legal e `organization_id`). |
| `component_bound_to_two_units` | `component_bound_twice` | O mesmo componente vinculado a duas unidades. |
| `legal_identifier_equals_organization_id` | `legal_identifier_reuses_sose_id` | Identificador legal reutilizado como `organization_id`. |

## 9. Lacunas e dependências

| ID | Depende de | Lacuna |
| --- | --- | --- |
| M01 | — | Nenhuma fonte normativa sustenta as definições: todas são autorais SOSE (hipótese de modelagem). O registro #785 não tem fonte normativa para hierarquia de entidade jurídica (lacuna G03 do registro). |
| M02 | — | Critérios jurídicos de controle, subsidiária e consolidação (limiares, jurisdições) não são definidos; a relação `control` só cita a fonte de autoridade declarada. |
| M03 | #788 | Dimensões de operating model (integração, padronização, autonomia) não fazem parte deste modelo; serão anexadas a nós/visões pelo #788. |
| M04 | #789 | `delegation` registra só escopo e instrumento; direitos de decisão, autoridade de política e separação de autoridade/responsabilidade são do #789. |
| M05 | #783 | Os bindings dos exemplos usam ids sintéticos; vincular nós a `OrganizationDefinition` reais e reconciliar a matriz canônicos × domínios × organizações é do #783. |
| M06 | — | Pessoas naturais, cargos e atores não são modelados (guardrail do #781); ownership por pessoa natural aparece apenas como `external_party`. |

## 10. Política de versão

- **`model_versioning`:** SemVer em `model_version`: MAJOR muda esquema ou remove kind/relação/invariante; MINOR adiciona termo, relação, visão, invariante ou exemplo; PATCH corrige texto sem mudar semântica.
- **`examples`:** Exemplos e contraexemplos são sintéticos: identificadores legais com esquema `synthetic` e prefixo `SYN-`, jurisdição `synthetic`, referências de autoridade `synthetic:`. Nenhum fato legal real entra no modelo.
- **`counterexamples`:** Todo invariante tem pelo menos um contraexemplo que o viola sozinho; remover um invariante exige remover seus contraexemplos na mesma versão MAJOR.
- **`runtime`:** Este modelo não altera contratos de runtime SOSE; qualquer campo novo em `OrganizationDefinition` exige ADR própria.

## 11. Critérios de aceitação do #787

- **Glossário tipado e modelo conceitual com exemplos e contraexemplos:** §3 (kinds e papéis, cada termo com exemplo, contraexemplo e mapeamento SOSE), §4–§5 (relações e visões), §8 (exemplos estruturais que validam e contraexemplos que violam exatamente um invariante).
- **Identidade legal separada de `organization_id`, `owner_id`, `component_id` e `correlation_id`:** §6.1, MD-02, MD-11, MD-12 e os invariantes `legal_identity_on_non_legal_entity`, `binding_kind_not_allowed`, `legal_identifier_reuses_sose_id` e `unknown_field`.
- **Relações temporais e múltiplas hierarquias explicitadas:** MD-04, MD-05, §5 e os exemplos `group_with_multiple_views` e `change_of_control_over_time`.
- **Mapeamento para os contratos atuais sem mudança de runtime:** §6.2; o teste de documentação resolve cada campo citado contra o código de `src/` e nenhum arquivo de `src/` muda nesta entrega.
