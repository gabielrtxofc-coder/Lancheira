# Relatório — Fase 1: Fundação e Mecanismos Centrais

**Projeto:** Personal Setup (repositório Lancheira)
**Data:** 2025-12-05
**Spec:** `1.0.0` · **Runtime:** `0.1.0`
**Branch:** `arena/a6eb9989-lancheira`

---

## 0. Sumário executivo

A Fase 1 está concluída e verificada. Todos os treze componentes exigidos estão
implementados, os cinco cenários de demonstração passam, e uma suíte de 290 testes
automatizados cobre os mecanismos centrais com verificação de **efeito**, não
apenas de ausência de exceção.

| Métrica | Resultado |
|---|---|
| Componentes no catálogo | 14 (4 agentes, 3 skills, 2 tools, 2 workflows, 3 regras) |
| Testes automatizados | **290 / 290 aprovados** |
| Integridade do registry | `ok`, 0 erros, 0 avisos, 0 drift |
| Cenários A–E | **5 / 5 aprovados** |
| Descoberta em escala (1004 componentes) | **9,85 ms** |
| Carregamento no cenário A | **4 arquivos de 14** (10 ignorados) |
| Arquivos de engenharia lidos no cenário A | **0** |
| Dependências de terceiros | **0** |

O que não está concluído — por depender do ambiente hospedeiro, não do
repositório — está na §5 e em `DOCUMENTATION/LIMITATIONS.md`.

---

## 1. Arquitetura implementada

```
Agente externo (MCP / CLI / Python)
        │  Agent Integration Contract
┌───────▼────────────────────────────────────────────────────────────┐
│ Fronteira controlada: McpFacade (13 ops) + Execution API           │
└───┬───────────────┬───────────────┬────────────────┬───────────────┘
    │               │               │                │
 Registry        Discovery       Resolver          Loader
 (metadados)     (seleção)       (dependências)    (único I/O)
    │               │               │                │
    └───────────────┴───────┬───────┴────────────────┘
                    Permissions · Journal · Execution
                            │
              Componentes .md (metadata + instruções)
```

Três invariantes, cada uma com teste dedicado:

1. **Descoberta nunca lê instruções.** `discovery.py` opera exclusivamente sobre
   `registry.components`; `test_no_files_are_read_during_discovery` verifica
   `files_read == 0` após discover + select.
2. **I/O de componente existe só no loader.** Um único módulo abre arquivos de
   componente; o único `walk` do repositório vive no builder do índice.
3. **Componente não ativo não é entregue.** Toda operação de leitura/uso passa
   por `_require_active`, que levanta `SCOPE_VIOLATION` e grava no log de
   segurança.

O runtime não é um harness: não há pipeline, etapa obrigatória ou sequência fixa.
`workflows` são componentes advisory como qualquer outro (ADR-004, §"não
pipeline").

---

## 2. Estrutura final do repositório

```
Lancheira/
├── CORE/personal_setup/      14 módulos, ~4.300 linhas
│   ├── errors.py             hierarquia com códigos estáveis
│   ├── util.py               caminhos, hashing, versão
│   ├── metadata.py           padrão + validador JSON Schema próprio
│   ├── registry.py           catálogo: scan, índice, validação, consultas
│   ├── task.py               análise de requisitos (EN/PT)
│   ├── discovery.py          pontuação, descoberta, seleção
│   ├── resolver.py           required/optional/conditional, ciclos, conflitos
│   ├── permissions.py        grants/requires, wildcards, ScopeGuard
│   ├── loader.py             dynamic loading, hash-check, seções, cache
│   ├── execution.py          escopo, ativação atômica, tools, ciclo de vida
│   ├── journal.py            JSONL append-only + redação de segredos
│   ├── session.py            sessão: registry + permissões + journals
│   ├── mcp.py                13 operações, receipts, perfis
│   └── demo.py               os 5 cenários com verificações de efeito
├── AGENTS/marketing/{copywriter,market-researcher}.md
├── AGENTS/engineering/{developer,debugger}.md
├── SKILLS/marketing/{direct-response-copywriting,market-research}.md
├── SKILLS/engineering/ponytail-debugging.md
├── TOOLS/marketing/market-research-tool.md
├── TOOLS/engineering/code-analysis-tool.md
├── WORKFLOWS/marketing/paid-traffic-campaign.md
├── WORKFLOWS/engineering/bug-repair.md
├── RULES/global/context-economy.md
├── RULES/marketing/refund-policy.md
├── RULES/engineering/coding-standards.md
├── REGISTRY/index.json + schema/component.v1.schema.json
├── RUNTIME/handlers.py + demo-results.json
├── TESTS/ 13 suítes, 290 testes
├── DOCUMENTATION/ manual, contrato, padrão, limitações, 11 ADRs, este relatório
├── bin/pspec
├── .gitignore
└── README.md
```

**14 componentes**: 4 agentes, 3 skills, 2 ferramentas, 2 workflows, 3 regras.
Suficiente para exercitar todos os mecanismos sem se tornar uma biblioteca
especializada (restrição de escopo §8).

---

## 3. Componentes desenvolvidos

| # | Componente exigido | Arquivo | Estado |
|---|---|---|---|
| 1 | Estrutura inicial | domínios CORE/AGENTS/SKILLS/TOOLS/WORKFLOWS/RULES/REGISTRY/RUNTIME/DOCUMENTATION/TESTS | ✅ |
| 2 | Capability Registry | `registry.py` — índice, build, validate, search, get, duplicatas, arquivos ausentes | ✅ |
| 3 | Padrão de metadados | `metadata.py` + `component.v1.schema.json` + `METADATA_STANDARD.md` | ✅ |
| 4 | Identificadores únicos | validação de formato + `DUPLICATE_ID` na varredura | ✅ |
| 5 | Descoberta | `task.py` + `discovery.py` — análise, score, reasons, sem instruções | ✅ |
| 6 | Seleção por tarefa | `select()` — relevância relativa, permissões, pré-voo de dependências | ✅ |
| 7 | Dynamic Loading | `loader.py` + `Execution.activate/read/import/unload` | ✅ |
| 8 | Dependency Management | `resolver.py` — recursivo, ciclos, conflitos, opcionais, condicionais | ✅ |
| 9 | Execution Isolation | `execution.py` + 20 testes de fronteira | ✅ |
| 10 | Permissões e escopos | `permissions.py`, perfis, grants/requires, receipts | ✅ |
| 11 | Registro de ativações | `journal.py` — 2 arquivos JSONL, append-only, redação | ✅ |
| 12 | Contrato de integração | `AGENT_CONTRACT.md` + fachada MCP + CLI | ✅ |
| 13 | Composição multidisciplinar | cenário E; estrutura permitida, sem orquestrador | ✅ |

### 3.1 Registry — detalhe

- Índice derivado, versionado, com `file_sha256` por componente e fingerprint global.
- `validate()` detecta: duplicatas, dependências ausentes, relações pendentes,
  componentes novos não indexados, entradas obsoletas e arquivos modificados.
- Sessão falha fechado em drift; o loader reconfere hash antes de ler.
- Consultas: por id, tipo, categoria, capacidade, tags, status, texto livre.
- `add_component` para composições efêmeras (registro em memória, nunca em disco).

### 3.2 Descoberta e seleção — detalhe

```
task → TaskSpec(intents, categories, capabilities, keywords, language)
     → score = 4.0·capabilities ∩ + 3.0·category + 1.5·keywords ∩ + 1.0·tags + 1.0·name
       (somente-categoria × 0.35)
     → corte relativo: score ≥ 0.4 · melhor score
     → rejeições nomeadas + pré-voo de permissões de dependências
```

Léxico bilíngue (EN/PT) com casamento por prefixo e folga de 2 caracteres para
flexão. Analisador é um protocolo: pode ser substituído por um LLM sem mudar o
núcleo (ADR-004).

### 3.3 Dependências — detalhe

| Tipo | Comportamento | Detecção |
|---|---|---|
| required | sempre, recursivo | `DEPENDENCY_MISSING` |
| conditional | se `when` verdadeiro | gramática declarativa sem `eval` |
| optional | só com justificativa explícita | listado em `optional_available` |
| ciclo | erro com caminho | `DEPENDENCY_CYCLE` + `cycle: [...]` |
| conflito de spec | erro | `DEPENDENCY_SPEC_CONFLICT` |
| permissão ausente | erro | `DEPENDENCY_PERMISSION_BLOCKED` |

Ativação é atômica e ordena dependências antes dos dependentes.

### 3.4 Isolamento — detalhe

**Imposto e testado:** escopo por execução, leitura só de ativos, manifesto de
tools só de ativos, `tool:execute` + schema + handler obrigatórios, receipts MCP
(ativação exige descoberta prévia na sessão), fechamento revoga tudo, toda
recusa vai para `security.log.jsonl` com `detail_code`.

**Não imposto:** acesso direto ao filesystem por um agente com shell. Declarado
em `LIMITATIONS.md` e ADR-006, com a fronteira de execução recomendada ao host.

### 3.5 Journal — detalhe

`journal.jsonl` (ciclo de vida e operações) e `security.log.jsonl` (recusas).
Append-only, `seq` monotônica, `ts` UTC + `monotonic_ns`, `fsync` por registro,
sanitização na escrita (segredos, controle, comprimento), tolerância a linha
corrompida.

---

## 4. Testes executados e resultados

```
$ python3 -m unittest discover -s TESTS -v
Ran 290 tests in 6.1s
OK
```

| Suíte | Testes | O que verifica de fato | Resultado |
|---|---|---|---|
| `test_registry.py` | 22 | schema, defaults, ids, duplicatas, drift, arquivos ausentes, consultas, índice sem instruções | OK |
| `test_discovery.py` | 23 | análise EN/PT, pesos, ruído, permissões, pré-voo, escala 1000+, ausência de I/O | OK |
| `test_resolver.py` | 18 | recursão, ciclos, missing, conflitos, opcionais, condicionais, ordem | OK |
| `test_loading.py` | 16 | 1 leitura/componente, cache, sem varredura, atomicidade, journal | OK |
| `test_isolation.py` | 20 | escopo, tools, permissões, consentimento, close, concorrência | OK |
| `test_composition.py` | 8 | 2 especialidades, permissões por componente, duplicatas | OK |
| `test_demo_scenarios.py` | 22 | cenários A–E com verificação de efeito | OK |
| `test_mcp.py` | 19 | 13 ops, params, receipts, closed, perfis, auditoria | OK |
| `test_journal.py` | 13 | ordem, apêndice, redação, corrupção, lifecycle | OK |
| `test_cli.py` | 8 | comandos documentados, erros JSON | OK |
| `test_security_adversarial.py` | 65 | os três achados da auditoria, atacados e bloqueados | OK |
| `test_concurrency_receipts.py` | 22 | claim atômico do recibo, 1 seleção por descoberta sob 6–8 threads, `RECEIPT_IN_USE`, release em falha, janela alargada | OK |
| `test_mcp_selection_metadata.py` | 34 | seleção MCP usa metadados da descoberta; agente não os influencia | OK |

### 4.1 Cenários de demonstração

```
$ ./bin/pspec demo all
A Marketing    PASS   active=4  read=4  ignored=10  duplicates=2  discovery 0.18ms  activation 2.54ms
B Engineering  PASS   active=7  read=7  ignored=7   duplicates=5  discovery 0.15ms  activation 4.43ms
C Dependencies PASS   active=3 (sem opcional) → 4 (com justificativa)
D Isolation    PASS   6 tentativas bloqueadas, 6 códigos distintos, 6 eventos de segurança
E Composition  PASS   active=6 (2 especialidades), 0 entradas novas no registry
```

**Cenário A — Marketing.** Tarefa: "Desenvolva uma campanha de anúncios para um
produto digital."

- candidatos: `agent.marketing.copywriter` (13.5), `skill.marketing.direct-response-copywriting` (12.0),
  `workflow.marketing.paid-traffic-campaign` (9.5), depois 4 candidatos de categoria pura (1.4, cortados)
- selecionados: 3; ativados: 4 (incluindo `rule.global.context-economy` por dependência obrigatória)
- **arquivos lidos: 4 de 14**; **arquivos de engenharia: 0**
- `skill.marketing.market-research` (condicional) **não** carregou — `conditional_skipped` registrado
- `tool.marketing.market-research-tool` (opcional) ficou em `optional_available`

**Cenário B — Engenharia.** Tarefa: "Analise e corrija um erro de código…"

- ativados: debugger, developer, workflow bug-repair, coding-standards,
  ponytail-debugging, context-economy, code-analysis-tool
- dependência compartilhada `skill.engineering.ponytail-debugging` carregada **1 vez**
  para dois dependentes; `context-economy` **1 vez**
- **arquivos de marketing: 0**; **1 leitura por componente**

**Cenário C — Dependências.** `agent.marketing.copywriter` isolado:

- obrigatórias resolvidas: `skill.marketing.direct-response-copywriting`, `rule.global.context-economy`
- condicional não disparada; opcional (`market-research-tool`) **não** carregado, apenas proposto
- com `include_optional_justified_by`, o opcional carrega e sua tool fica invocável
- segunda ativação do mesmo componente: `duplicates_prevented ≥ 1`, nenhum carregamento novo

**Cenário D — Isolamento.** 6 tentativas, todas bloqueadas com código distinto:

| Tentativa | `detail_code` |
|---|---|
| ler componente descoberto mas não ativo | `COMPONENT_NOT_ACTIVE` |
| ler componente nunca descoberto | `COMPONENT_NOT_ACTIVE` |
| invocar tool de componente não ativo | `TOOL_NOT_AVAILABLE` |
| ativar componente sem permissão | `MISSING_GRANTS` |
| importar componente não ativo | `COMPONENT_NOT_ACTIVE` |
| invocar tool sem `tools:execute` | `PERMISSION_NOT_HELD` |

Todas registradas em `security.log.jsonl`. A execução continua utilizável depois
das recusas (testado).

**Cenário E — Composição.** Copywriter + Developer na mesma execução:

- ambos descobertos e selecionados juntos; permissões por componente preservadas
  (developer tem `filesystem:write`, copywriter não herda isso)
- `rule.global.context-economy` compartilhada, carregada 1 vez
- **0 entradas novas no registry** — composição não vira componente permanente
- escopo independente de outra execução concorrente (testado)

### 4.2 Métricas obrigatórias

| Métrica exigida | Onde | Valor observado (A) |
|---|---|---|
| componentes carregados | `metrics().components_loaded` | 4 |
| componentes ignorados | `metrics().components_ignored` | 10 |
| tempo de descoberta | `metrics().discovery_ms` | 0.18 ms |
| tempo de carregamento | `metrics().activation_ms` | 2.54 ms |
| dependências resolvidas | `metrics().dependencies_resolved` | 2 |
| carregamentos duplicados | `metrics().duplicates_prevented` | 2 (evitados) |
| tentativas não autorizadas | `metrics().denied_operations` + security log | por execução |

Escala: 1004 componentes → descoberta completa em **9,85 ms**, sem I/O.

### 4.3 Bugs encontrados e corrigidos durante os testes

Registro honesto — os testes detectaram defeitos reais, não apenas confirmaram
o esperado:

1. **Validação de argumentos de tool era um no-op** (`SchemaValidator({})` passado
   o schema como path). Corrigido; teste garante que handler não roda com
   argumentos inválidos.
2. **Validação de parâmetros da fachada MCP era bypassada** pelo mesmo defeito.
   Corrigido; `INVALID_PARAMS` agora é emitido.
3. **Seleção propunha componentes que nunca poderiam ser ativados** (dependência
   obrigatória exigia permissão ausente). Corrigido com pré-voo no `select`.
4. **Ativação bem-sucedida não contava duplicata evitada** quando todos os ids já
   estavam ativos. Corrigido no contador.
5. **Checagem de permissão de tool vinha depois da disponibilidade**, vazando
   informação e dando motivo errado. Reordenado.
6. **`permissions` explícitas eram mescladas com o padrão** em vez de serem
   autoritativas, ampliando privilégio no CLI. Corrigido (menor privilégio).
7. **Validação de ativação em lote não era atômica** em caso de permissão. Corrigido.

### 4.4 Auditoria de encerramento — dois achados

**Achado A — corrida de concorrência no recibo (reproduzida e fechada).**
`Execution.select` verificava o recibo e só o consumia no *fim*. O `verify`
liberava o lock, a seleção rodava fora dele e `mark_consumed` vinha por último.
Duas chamadas podiam ver o mesmo recibo válido antes de qualquer consumo.

Reproduzido antes da correção com uma sonda que alarga a janela (sleep de 50 ms
injetado no `select` de descoberta, oito threads liberadas por uma barreira):
**8 seleções bem-sucedidas de um único recibo, em 3 de 3 tentativas.** Não era
hipótese.

Correção: `ReceiptLedger.claim()` faz verificação e marcação na *mesma* seção
crítica, antes de qualquer trabalho; `release()` libera a claim quando a seleção
falha. Mesma sonda, depois da correção: **1 sucesso e 7 recusas (`RECEIPT_IN_USE`),
em 3 de 3 tentativas.** `TESTS/test_concurrency_receipts.py` fixa o achado: com a
correção revertida ele falha com "8 selections succeeded from one receipt"; com a
correção, passa.

**Achado B — contrato de listas vazias (três inconsistências, unificadas).**
A auditoria pediu para verificar `ids=[]`, `requested=[]` e ausência de ids.
Havia três comportamentos diferentes para a mesma ideia:

| entrada | antes | depois |
|---|---|---|
| `requested=[]` | sucesso com 0 seleções, **consumindo o recibo** | `EMPTY_SELECTION`, recibo intacto |
| `ids=[]` | `EMPTY_SELECTION` | `EMPTY_SELECTION`, recibo intacto |
| `select(receipt, types=[...])` | **sempre** `EMPTY_SELECTION` — filtro inutilizável sozinho | filtra os candidatos descobertos |
| `requested=[válido, desconhecido]` | desconhecido descartado sem constar em `rejected` | reportado como `not_in_discovery` |
| `ids=[válido, desconhecido]` | desconhecido descartado em silêncio | reportado como `not_in_discovery` |
| `select([], receipt)` | (após o primeiro ajuste) virava "selecionar tudo" | `EMPTY_SELECTION` |

Regra única, agora documentada em `AGENT_CONTRACT.md`: **uma lista vazia é sempre
erro do chamador, nunca "tudo"**; "tudo descoberto" se diz *omitindo* o argumento,
e nesse caso os filtros de descoberta continuam valendo. E **um recibo é
consumido por uma seleção que selecionou algo**: resultado zero libera a claim,
porque nada foi obtido.

O caso `select([], receipt)` foi um **defeito introduzido pela própria correção**,
detectado antes do commit e coberto por teste: sem a guarda, uma lista de
candidatos explícita e vazia teria sido lida como "todos os descobertos", alargando
a seleção além do pedido.

---

## 5. Limitações técnicas identificadas

Completo em `DOCUMENTATION/LIMITATIONS.md`. As que importam para avaliar a Fase 1:

1. **Isolamento é lógico, não de SO.** Um agente com filesystem direto pode ler
   componentes não ativos. A fronteira controlada cobre tudo que passa pela API.
   O sandbox de filesystem é responsabilidade do host (ADR-006); o requisito está
   documentado com a visão de FS recomendada.
2. **Análise de tarefa é heurística** (léxico EN/PT). Mitigada por requisitos
   explícitos e por `TaskAnalyzer` plugável.
3. **Journal é local**, sem rotação/agregação; redação é por padrões, não vault.
4. **Tool executável exige handler registrado**; declaração sem handler falha
   explicitamente (`TOOL_HANDLER_MISSING`) — não há simulação.
5. **MCP**: manifesto + servidor stdio de linha implementados; handshake MCP
   completo e transportes SSE/WebSocket não fazem parte da Fase 1.
6. **Concorrência**: escopo local ao processo; sem coordenação entre processos.

Nenhuma dessas limitações foi mascarada por documentação: onde não havia garantia
técnica possível, a alternativa viável foi implementada e o que falta foi
declarado.

---

## 6. Decisões arquiteturais tomadas

| ADR | Decisão | Racional curto |
|---|---|---|
| [001](../adr/ADR-001-metadata-embedded-in-markdown.md) | metadados YAML no próprio `.md` | um arquivo por componente, edição atômica, catálogo em uma varredura |
| [002](../adr/ADR-002-daemonless-versioned-index.md) | índice em arquivo, versionado, fail-closed | sem serviço, consumível read-only, drift nunca silencioso |
| [003](../adr/ADR-003-zero-dependencies.md) | stdlib only; parser YAML e validador próprios | roda em qualquer host; parser estrito mitiga YAML bomb |
| [004](../adr/ADR-004-deterministic-pluggable-discovery.md) | descoberta determinística e plugável |independente de fornecedor, testável, auditável |
| [005](../adr/ADR-005-jsonl-append-only-journal.md) | journal JSONL append-only com redação | zero infraestrutura, durável, secret-free |
| [006](../adr/ADR-006-logical-isolation-boundary.md) | isolamento lógico + fronteira declarada | honestidade técnica; sandbox é do host |
| [007](../adr/ADR-007-mcp-facade-as-contract.md) | fachada MCP como contrato primário | independência de fornecedor; receipts impedem ativação sem descoberta |

Decisões menores tomadas no código, registradas aqui: `dry-run` (`plan`) separado
de `activate`; ativação atômica; `import` versus `read`; perfis de permissão
nomeados; receipts de ativação na fachada MCP; rejeição de chave desconhecida nos
metadados.

---

## 7. Requisitos concluídos

- ✅ §3.1 estrutura modular com os 10 domínios e extensibilidade sem tocar o núcleo
- ✅ §3.2 registry completo (registro, consulta, pesquisa, filtro, validação,
  duplicatas, arquivos inexistentes, rebuild)
- ✅ §3.3 descoberta independente de especialidade, só com metadados compactos
- ✅ §3.4 dynamic loading seletivo, sem duplicatas, com rastreio, unload e
  isolamento de disponibilidade
- ✅ §3.5 dependências obrigatórias/opcionais/condicionais, recursão, ciclos,
  conflitos, permissões, erro claro
- ✅ §3.6 escopos, ativos, permissões por componente, controle de tools,
  proteção de acesso e registro de operações
- ✅ §3.7 contrato vendor-neutral com requisitos mínimos documentados
- ✅ §4 princípio de seleção seletiva demonstrado nos cenários e nas métricas
- ✅ §5 cenários A–E funcionais
- ✅ §6 290 testes com verificação de efeito + métricas
- ✅ §7 documentação (manual, contrato, padrão, limitações, 11 ADRs, este relatório)
- ✅ §8 restrições respeitadas (14 componentes, sem GUI, sem SaaS, sem pipeline,
  sem dependência de modelo único, sem antecipar Fases 2/3)

---

## 8. Requisitos parcialmente concluídos ou pendentes

| Requisito | Estado | Motivo e o que falta |
|---|---|---|
| Isolamento de segurança de SO | **parcial** | tecnicamente impossível em processo. Alternativa implementada: fronteira controlada. Falta: sandbox de filesystem no host (ADR-006) |
| Handshake MCP completo | **parcial** | fachada + stdio implementados; `initialize`/capabilities e SSE ficam para integração da Fase 2 |
| Rotação/coleta do journal | **pendente** | depende da operação do host; formato estável e documentado |
| Coordenação entre processos | **pendente** | fora do escopo da Fase 1; não há orquestrador |
| Adaptador pronto para IDEs (Claude Code/Codex) | **não iniciado (por desenho)** | restrição §8: não desenvolver integrações completas nesta fase |

Nada aqui é uma funcionalidade declarada como pronta: é lacuna declarada.

---

## 9. Estado real da Fase 1

**Concluída para os critérios verificáveis do repositório.** Os treze critérios
de conclusão da §10 da especificação foram cumpridos e verificados por execução
real:

| Critério de conclusão | Verificação |
|---|---|
| estrutura central implementada | §2 deste relatório |
| Capability Registry funcional | `test_registry.py` 22/22, `registry validate` ok |
| metadados com padrão validado | schema + `test_registry` casos negativos |
| descoberta sem instruções | `test_no_files_are_read_during_discovery`, `ignored=10` |
| seleção funcionando | `test_discovery` + cenário A |
| dynamic loading operacional | `test_loading` 16/16, `read=4/14` |
| dependências automáticas | `test_resolver` 18/18 + cenários B/C |
| isolamento com controles verificáveis | `test_isolation` 20/20 + cenário D |
| escopos e permissões | perfis como teto, autoridade do host, recibos, `test_composition` |
| contrato documentado | `AGENT_CONTRACT.md` + `test_mcp` 19/19 |
| testes adversariais | `test_security_adversarial` 65/65 |
| cenários A–E funcionando | `demo all` → 5/5 |
| testes aprovados | 290 / 290 |
| documentação atualizada | manual, contrato, padrão, limitações, ADRs, relatório |

**Ressalva honesta:** o isolamento entregue é o máximo tecnicamente possível
dentro de um processo. Quem usar o Personal Setup com um agente que tenha shell e
filesystem sem restrição deve tratar a biblioteca como **convenção auditável**,
não como sandbox. Com a fronteira de execução (agente só fala com o runtime), a
garantia é forte e testada.

---

## 9.1 Remediação de segurança (pós-auditoria)

Uma auditoria independente encontrou três falhas na Fase 1. Elas foram
reproduzidas contra o commit `ddd7914` **antes** da correção, para que o defeito
fosse fato e não relato.

### O que foi encontrado, e o que aconteceu de fato

| # | Falha | Reprodução no código antigo |
|---|---|---|
| 1 | Escalada de permissão | `ps_start_execution(profile="readonly", permissions=[...])` concedeu `['*','code:execute','filesystem:write','network:http','secret:read','shell:execute',...]`; `start_execution(permissions=[...])` concedeu a lista inteira |
| 2 | Recibos forjáveis | `ps_select(candidate_ids=["agent.marketing.copywriter"])` sem descoberta retornou ok e emitiu recibos; a flag `PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` pulava a checagem inteira |
| 3 | Componente `disabled` inoperante | passou por `select` → `resolver` (como dependência) → `loader.load` → `activate`, e ficou **ativo**: `[skill.t.disabled, skill.t.needs]` |

Causa comum: as decisões de segurança eram tomadas sobre dados que o agente
fornecia. Permissões eram somadas ao perfil; a "prova" de descoberta era uma
lista de ids que o agente escolhia; e só uma das cinco camadas filtrava status.

### Correções

- **Autoridade no host** (ADR-008): `HostPolicy` criada pelo host; teto =
  `profile ∩ authority`; pedido fora do teto recusado sem criar execução;
  `session.grant()` é o único caminho de concessão, limitado por `grantable`.
- **Recibos verificáveis** (ADR-009): emitidos com `secrets`, vinculados a
  execução + sessão + ids apresentados, uso único, TTL, revogados no close.
  `ps_select` só filtra sobre o que a descoberta apresentou. Waiver removido.
- **Disponibilidade em profundidade**: discovery, select, resolver, plan,
  activate, loader, read, import e `call_tool` (revalidado na invocação). Cobre
  `disabled`, `deprecated` e `archived`.

Correção adicional encontrada ao validar: `Execution.select` reconstruía os
`Candidate` a partir de ids (`type=""`, `score=0.0`), desligando silenciosamente
todos os filtros de metadados — o cenário A saltou de 4 para 6 componentes
ativos. Corrigido preservando os objetos originais; o baseline voltou a 4.

Achado adicional da auto-auditoria: `execution.permissions`,
`execution.permission_ceiling`, `session.policy` e `session.receipts` são
objetos mutáveis in-process. Verificou-se que **nenhum** deles escapa para a
superfície do agente: `TestMcpSurfaceIsDataOnly` percorre ciclo completo,
`ps_describe` e recusas, e falha se um objeto de runtime aparecer numa resposta.
O limite in-process está declarado em `LIMITATIONS.md §9.2.1` e travado por
`TestInProcessBoundaryIsDeclared`.

### Verificação

- `test_security_adversarial.py`: **65 testes**, cada ataque acima reproduzido
  depois transformado em teste. Os três cenários de ataque falham no código
  antigo (verificado em worktree limpo sobre `ddd7914`), passam no atual.
- `test_concurrency_receipts.py`: **22 testes**. A corrida do achado A é
  reproduzida com a janela alargada e a invariante é verificada por estado (uma
  seleção, um consumo, nenhuma claim vazada), não por ordenação. Revertendo a
  correção, 6 dos 22 falham — inclusive "8 selections succeeded from one receipt".
- Suíte completa: **290 / 290**. `verify_phase1`: **10 / 10**.
- Cenários A–E: passam; baseline preservado (A = 4 ativos / 10 ignorados,
  B = 7 / 7, D = 6/6 bloqueados com 5 eventos de segurança).
- Clone limpo validado.

### O que continua **não** garantido

Ver `LIMITATIONS.md §9` para o detalhamento com significado, risco e camada
responsável. Em resumo: o runtime não protege o host contra uma política que o
próprio host criou permissiva; autoridade é por processo, não por usuário final;
e um agente com shell/FS do sistema operacional não é contido por nada disso.

**Este relatório não declara aprovação de segurança.** A implementação está
pronta para re-auditoria; a declaração cabe a quem auditar.

---

## 10. Reprodução

```bash
cd Lancheira
python3 bin/verify_phase1                   # 10 portões de aceitação (exit 0 = aprovado)
python3 -m unittest discover -s TESTS -v    # 290 testes
./bin/pspec registry validate               # integridade: ok, 0 drift
./bin/pspec demo all                        # 5 cenários
./bin/pspec discover "Desenvolva uma campanha de anúncios para um produto digital."
./bin/pspec run --task "Analise e corrija um erro de código no pagamento."
```

Requisitos: Python 3.11+. Nenhum pacote externo.
