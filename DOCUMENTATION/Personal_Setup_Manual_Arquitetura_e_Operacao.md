# Personal Setup — Manual de Arquitetura e Operação

**Versão:** 1.0 (Fase 1 concluída)
**Spec:** `1.0.0` · **Runtime:** `0.1.0`
**Status:** infraestrutura funcional e testada. 335 testes automatizados, 17 portões de aceitação, 6 cenários de demonstração.

---

## 1. O que é o Personal Setup

Uma **biblioteca operacional modular de capacidades** para agentes de IA. O
repositório contém agentes, skills, ferramentas, workflows e regras. Nenhuma
execução carrega o repositório inteiro: cada tarefa descobre, seleciona e carrega
apenas o que precisa, dentro de um escopo com permissões e auditoria.

O princípio central:

> **Tudo disponível, nada ativado desnecessariamente.**

O Personal Setup **não é um harness**. Não há pipeline obrigatório, não há
sequência fixa de etapas, não há metodologia universal. A biblioteca fornece
capacidades; o agente que executa a tarefa decide como usá-las. O runtime impõe
apenas três coisas:

1. **fronteiras** — um componente não ativo não é acessível pelas interfaces
   controladas;
2. **dependências** — o que é obrigatório é resolvido, o opcional não é carregado
   por conta própria;
3. **permissões** — nenhum componente é ativado sem as permissões que declara.

### O problema que resolve

Com 400 agentes, 600 skills e 300 ferramentas, um agente que "lê o repositório"
gasta contexto e atenção com conteúdo irrelevante. O Personal Setup troca isso por
um catálogo de metadados (dezenas de KB) que pode ser consultado em milissegundos,
seguido de carregamento seletivo dos poucos arquivos realmente usados.

Na demonstração A (campanha de anúncios), **4 arquivos foram lidos de 14
componentes disponíveis**. Nenhum arquivo de engenharia foi aberto. O agente nunca
recebeu as instruções dos outros componentes.

---

## 2. Arquitetura

```
┌──────────────────────────────────────────────────────────────────────┐
│  Agente externo / host MCP / CLI / código Python                     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │  Agent Integration Contract (§9)
┌───────────────────────────────▼──────────────────────────────────────┐
│  Fronteira controlada: McpFacade (15 operações) + Execution API      │
│  · valida parâmetros   · exige receipts   · registra recusas         │
└──────┬───────────────┬───────────────┬───────────────┬───────────────┘
       │               │               │               │
┌──────▼──────┐ ┌──────▼──────┐ ┌──────▼──────┐ ┌──────▼──────┐
│  Registry   │ │ Discovery   │ │  Resolver   │ │   Loader    │
│ metadados   │ │ seleção     │ │ dependências│ │ I/O único   │
└──────┬──────┘ └─────────────┘ └──────┬──────┘ └──────┬──────┘
       │                              │               │
┌──────▼──────────────────────────────▼───────────────▼──────────────┐
│  Permissions (grants/requires)   Journal (auditoria)              │
│  Execution (escopo, contadores, ciclo de vida)                     │
└────────────────────────────────────────────────────────────────────┘
                                │
                    Componentes em disco (Markdown + metadata)
```

Três invariantes arquiteturais:

| Invariante | Onde é imposta |
|---|---|
| Descoberta nunca lê instruções | `discovery.py` opera só sobre `registry.components` |
| I/O de componente existe só no loader | `loader.py` é o único módulo que abre arquivos de componente, e só dentro da raiz |
| Componente não ativo não é entregue | `Execution._require_active` em toda operação de leitura/uso |
| **Ativação só decorre de seleção** | `Execution._require_selected` — vale para MCP, CLI e biblioteca |
| **Sessão encerrada recusa tudo** | `PersonalSetupSession._require_open` e o portão da fachada MCP |
| **Dependências não ampliam privilégio** | `DependencyResolver` valida permissão de cada dependência antes de propor |

---

## 3. Estrutura do repositório

```
Lancheira/
├── CORE/personal_setup/        Runtime (Python 3.11, zero dependências externas)
│   ├── __init__.py             API pública
│   ├── util.py                 caminhos, hashing, versões
│   ├── errors.py               hierarquia de erros com códigos estáveis
│   ├── metadata.py             padrão de metadados + validador JSON Schema
│   ├── registry.py             Capability Registry (índice + consultas)
│   ├── task.py                 análise de requisitos da tarefa
│   ├── discovery.py            descoberta e seleção
│   ├── resolver.py             resolução de dependências
│   ├── permissions.py          modelo de permissões e escopos
│   ├── loader.py               dynamic loading (único ponto de I/O)
│   ├── execution.py            escopo de execução e isolamento
│   ├── journal.py              auditoria append-only + redação de segredos
│   ├── session.py              sessão do processo (registry + permissões + journals)
│   ├── mcp.py                  fachada MCP (contrato com hosts)
│   └── demo.py                 os 5 cenários de demonstração
├── AGENTS/{marketing,engineering}/          4 agentes de demonstração
├── SKILLS/{marketing,engineering}/          3 skills de demonstração
├── TOOLS/{marketing,engineering}/           2 ferramentas de demonstração
├── WORKFLOWS/{marketing,engineering}/       2 workflows (advisory)
├── RULES/{global,marketing,engineering}/    3 regras
├── REGISTRY/
│   ├── index.json              índice derivado (versionado, regravável)
│   └── schema/component.v1.schema.json
├── RUNTIME/
│   ├── handlers.py             implementações verificadas das tools
│   └── demo-results.json       último resultado dos cenários (artefato)
├── TESTS/                      14 suítes, 335 testes
├── DOCUMENTATION/
│   ├── AGENT_CONTRACT.md       contrato de integração (vendor-neutral)
│   ├── METADATA_STANDARD.md    padrão de metadados
│   ├── LIMITATIONS.md          o que é imposto e o que não é
│   ├── adr/                    12 decisões arquiteturais
│   └── reports/PHASE1_REPORT.md
├── bin/pspec                   CLI
├── .gitignore
└── README.md
```

**Como estender:** adicionar um arquivo `.md` com bloco de metadados em
`AGENTS/`, `SKILLS/`, `TOOLS/`, `WORKFLOWS/` ou `RULES/`, rodar
`bin/pspec registry build`. Nenhuma alteração no núcleo é necessária.
Ver §10.

---

## 4. O Capability Registry

### 4.1 O que ele é

Um catálogo de **metadados**, não de instruções. Para cada componente guarda:
id, nome, tipo, categoria, descrição, capacidades, tags, keywords, localização,
relações (skills/agents/workflows/tools/rules), dependências, compatibilidade,
permissões, status e o hash do arquivo.

O índice fica em `REGISTRY/index.json`:

```json
{
  "registry_format": 1,
  "spec_version": "1.0.0",
  "runtime_version": "0.1.0",
  "generated_at": "2025-12-05T...Z",
  "components": [ { "id": "agent.marketing.copywriter", "path": "AGENTS/marketing/copywriter.md",
                    "capabilities": [...], "dependencies": [...],
                    "file_sha256": "…", "metadata_hash": "…" } ],
  "stats": { "total": 14, "by_type": {...}, "by_category": {...} },
  "integrity": { "ok": true, "errors": [], "warnings": [], "fingerprint": "…" }
}
```

### 4.2 Fonte da verdade e artefato derivado

A **fonte da verdade é o arquivo do componente**. O índice é derivado e
regravável (`bin/pspec registry build`). O índice versionado permite que um host
leia metadados sem varrer o repositório.

Para evitar índice obsoleto, cada registro guarda `file_sha256`. Na carga inicial
a sessão chama `registry.validate()` e **falha fechado** se houver drift:

```
REGISTRY_ERROR: Registry integrity check failed: the index does not match the
component files. Run `bin/pspec registry build` (drift: MODIFIED_FILE: ...)
```

O loader repete a checagem de hash em cada arquivo antes de lê-lo.

### 4.3 Operações

| Operação | Python | CLI | MCP |
|---|---|---|---|
| Registrar/rebuild | `session.rebuild_registry()` | `registry build` | — |
| Consultar por id | `registry.get(id)` | `registry get ID` | — |
| Pesquisar por categoria | `registry.by_category(c)` | `registry list --category` | `ps_registry_query` |
| Pesquisar por capacidade | `registry.by_capability(c)` | `registry list --capability` | `ps_registry_query` |
| Filtrar por tipo | `registry.by_type(t)` | `registry list --type` | `ps_registry_query` |
| Filtro combinado | `registry.search(FilterSpec(...))` | flags | `ps_registry_query` |
| Validar | `registry.validate()` | `registry validate` | — |
| Detectar ids duplicados | `validate()["errors"]` → `DUPLICATE_ID` | idem | — |
| Detectar arquivo inexistente | carga → `REGISTRY_ERROR` | `registry validate` | — |

### 4.4 Validação

Toda escrita/leitura de metadados passa por `metadata.validate_metadata()`:
validação estrutural contra o JSON Schema (allowlist: chave desconhecida é erro) e
validação semântica cruzada (prefixo do id, dependência condicional com `when`,
autodependência, permissões contraditórias, relações coerentes). Ver
`DOCUMENTATION/METADATA_STANDARD.md`.

### 4.5 Consultas são baratas

`registry.search()` percorre estruturas em memória. Com 1000+ registros
sintéticos, a descoberta completa ficou abaixo de 5 s (limite do teste) e, na
prática, na casa de dezenas de milissegundos. Nenhum acesso a disco ocorre na
descoberta (teste `test_no_files_are_read_during_discovery`).

---

## 5. Descoberta

### 5.1 Análise da tarefa

`HeuristicTaskAnalyzer` classifica o texto da tarefa em: `intents`
(create/analyze/fix/review/plan/execute/explain), `categories`
(marketing/engineering/…) e `capabilities` (tokens atômicos). O léxico é bilíngue
(EN/PT) e o match é por prefixo com folga de 2 caracteres para cobrir flexão
(`desenvolva`/`desenvolver`, `corrija`/`corrigir`).

O agente pode **acrescentar requisitos explícitos** (`capabilities`, `categories`,
`intents`, `keywords`) — eles são mesclados ao que o texto sugere. Um analisador
LLM pode ser plugado no futuro implementando `TaskAnalyzer`; nada no núcleo
depende do heurístico.

`task_id` é derivado de hash determinístico de (texto, requisitos explícitos):
duas chamadas com a mesma tarefa produzem o mesmo id, o que permite correlacionar
descoberta, seleção e execução nos logs.

### 5.2 Pontuação

| Sinal | Peso | Racional |
|---|---|---|
| Capacidade compartilhada | 4.0 / cada | sinal mais forte: o componente *faz* o que a tarefa pede |
| Categoria | 3.0 | agrupa a especialidade correta |
| Keyword em comum | 1.5 / cada | aproxima linguagem natural do catálogo |
| Tag = categoria da tarefa | 1.0 | reforço leve |
| Nome contém keyword | 1.0 | desempate |
| Somente categoria | ×0.35 | impede que "qualquer coisa de marketing" domine |

Componentes cujo sinal é apenas de categoria recebem a marca
`category_only_damped` e caem na seleção. Isso é o que impede quatro componentes
irrelevantes de aparecerem no cenário A.

Descoberta retorna no máximo `limit` candidatos (padrão 25) com a explicação em
`reasons`, mais `considered`, `ignored`, `elapsed_ms` e `truncated`.

### 5.3 Seleção

`select()` transforma candidatos em seleção fundamentada:

1. aplica filtros de tipo/categoria pedidos pelo agente;
2. corta por **relevância relativa** (`min_score_ratio`, padrão 0.4): nada abaixo
   de 40% do melhor candidato entra — evita "selecionar o catálogo inteiro";
3. rejeita componentes com status `deprecated`;
4. rejeita componentes cujas permissões o chamador não possui;
5. **pré-valida dependências obrigatórias** — se um pré-requisito exige permissão
   ausente, o componente é rejeitado agora, com a lista de bloqueios, em vez de
   falhar na ativação;
6. registra cada rejeição com `reason` (`below_relevance_threshold`,
   `missing_permissions`, `dependency_permission_blocked`, `not_in_discovery`,
   `selection_limit`, …).

Nenhuma etapa carrega instruções.

### 5.4 Fluxo completo

```
task text ──▶ HeuristicTaskAnalyzer ──▶ TaskSpec(intents, categories, capabilities)
                                         │
registry (metadata) ──▶ discover() ──▶ Candidate[] (+score, +reasons)
                                         │
                          select(permissions) ──▶ Selection(selected + rejected + razões)
                                         │
                          activate() ──▶ resolver ──▶ loader ──▶ Execution scope
```

---

## 6. Dynamic Loading

O `ComponentLoader` é o único módulo que abre arquivos de componente.

Garantias verificadas por testes:

- **carregamento individual** — sempre por id explícito; não existe API por
  categoria (`test_loading_a_category_is_not_possible`);
- **sem varredura de categoria** — um `os.walk` só existe no builder do índice;
  durante o load abre-se apenas `root / comp["path"]`;
- **sem duplicatas** — cache por execução; segunda leitura incrementa `load_count`;
  ativação repetida é no-op (`test_repeated_activation_is_idempotent`);
- **rastreabilidade** — `scan_events` + journal com evento `components.activated`
  (e `component.read`, `component.imported`, `component.unloaded`);
- **respeito a dependências** — o loader só recebe ids já resolvidos;
- **descarga** — `unload(token)` remove import do escopo; `close()` revoga tudo;
- **disponibilidade ≠ ativação** — o loader não é exposto na API pública da
  execução; só `activate`, `read` (com checagem de escopo) e `import_resource`
  chegam a ele.

Integridade: hash do arquivo conferido contra o índice antes da leitura; se o
arquivo mudou desde o build, o load falha com `REGISTRY_ERROR` e instrução de
rebuild. Se o arquivo desapareceu, falha com o caminho faltante.

Cada componente é devolvido em três formas: `content` (corpo completo),
`sections` (por heading H2) e `instructions` (corpo sem o bloco de metadados).
`read(id, section=...)` permite pedir apenas uma seção — contexto ainda menor.

---

## 7. Dependency Management

### 7.1 Declaração

```yaml
dependencies:
  - id: skill.marketing.direct-response-copywriting
    kind: required
    reason: "Copy must follow the direct-response structure."
  - id: skill.marketing.market-research
    kind: conditional
    when: "tasks:capability=market-research"
    reason: "Only when the brief asks for audience research."
  - id: tool.marketing.market-research-tool
    kind: optional
    reason: "Useful to validate audience claims, but the agent can write without it."
```

### 7.2 Semântica

| Tipo | Comportamento |
|---|---|
| `required` | resolvido recursivamente, sempre |
| `conditional` | resolvido só se `when` avalia verdadeiro no contexto da execução |
| `optional` | **nunca** carregado automaticamente; aparece em `optional_available` e carrega apenas se o agente justificar explicitamente |

A gramática de `when` é declarativa e pequena (sem `eval`):
`tasks:intent=…`, `tasks:capability=…`, `tasks:category=…`,
`execution:active=<id>`, `flag:<nome>`, `no-capability:<x>`, `no-tool:<x>`,
combináveis com `&`.

### 7.3 Detecção

| Falha | `detail_code` | Conteúdo do erro |
|---|---|---|
| dependência inexistente | `DEPENDENCY_MISSING` | componente + dependência + tipo |
| ciclo | `DEPENDENCY_CYCLE` | caminho completo (`a -> b -> c -> a`) |
| conflito de spec | `DEPENDENCY_SPEC_CONFLICT` | exigido vs. disponível |
| falta de permissão | `DEPENDENCY_PERMISSION_BLOCKED` | lista de permissões ausentes |

Duplicatas são contadas em `duplicates_prevented` e nunca produzem duas cargas.

### 7.4 Ordem e atomicidade

O resultado traz `order`: dependências antes dos dependentes. A ativação é
atômica — se qualquer componente falhar (permissão, ciclo, missing), todos os
carregados naquela chamada são removidos e nenhum fica ativo
(`test_failed_activation_is_atomic`, `test_missing_permission_blocks_activation_without_reading_files`).

---

## 8. Execution Isolation

### 8.1 Modelo

Uma `Execution` é a unidade de escopo. Ela contém: task spec, permissões,
componentes ativos, imports, contadores, timings, recusas e journal.

```python
# O host declara a autoridade; o agente só pode estreitar (ver §8.1.1 e ADR-008).
session = open_session(root, policy=HostPolicy.restrictive())
execution = session.start_execution(task)   # exige execution:manage
found = execution.discover()                # metadados + recibo de descoberta
execution.select(found)                     # bound à descoberta acima
execution.plan(ids)           # resolução seca, sem carregar
execution.activate(ids)       # valida disponibilidade + permissões → resolve → carrega
execution.read(id, section)   # só se ativo
execution.tool_manifest()     # só tools ativas
execution.call_tool(name, {}) # exige tools:execute + schema válido + handler
execution.import_resource(id) # inclui instruções no working set (token)
execution.unload(token)
execution.list_active(detail)
execution.status() / metrics()
execution.close(reason)       # revoga tudo e sela o escopo
```

### 8.1.1 Autoridade: o host concede, o agente só estreita

A auditoria independente da Fase 1 encontrou escalada de privilégio: as
permissões efetivas eram `set(profile) | set(permissions)`, ou seja, nasciam
dentro do argumento que o chamador controla. Duas chamadas concediam qualquer
coisa:

```
ps_start_execution(task, profile="readonly", permissions=["shell:execute", ...])
start_execution(task, permissions=["shell:execute", "secret:read"])
```

O modelo foi substituído (ADR-008). Hoje:

```
HostPolicy.authority          ← o host criou; é o teto absoluto
  └─ profile                  ← teto nomeado (readonly … operator)
       └─ execution.permissions ← pedido do agente ∩ teto; só estreita
```

- `session.grant([...], purpose=...)` é o **único** caminho que adiciona
  autoridade, limitado por `policy.grantable`, e é registrado no journal
  (`authority.granted` / `authority.grant_refused`).
- Pedido fora do teto → `PERMISSION_CEILING_EXCEEDED`, e **nenhuma execução é
  criada**.
- Sessão sem política → `restrictive` + `grantable` vazio (falha segura).
- A mesma função de teto vale para biblioteca, CLI e MCP — a paridade é
  estrutural, não uma convenção.

Detalhes normativos em `DOCUMENTATION/PERMISSION_STANDARD.md`. O que o modelo
não cobre está em `LIMITATIONS.md §9`.

### 8.1.2 Recibos de descoberta

`ps_select` não aceita mais ids soltos. A descoberta emite um `discovery_receipt`
gerado com `secrets`, vinculado a execução + sessão + exatamente os ids
apresentados, de uso único e com TTL. Sem recibo válido não há seleção, e sem
seleção não há ativação. A flag
`PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION` foi **removida** (ADR-009): ela
desligava a verificação por completo.

### 8.2 O que é tecnicamente imposto

Verificado por testes (`TESTS/test_isolation.py`, 20 testes):

- leitura de componente não ativo → `SCOPE_VIOLATION`/`COMPONENT_NOT_ACTIVE`;
- componente desconhecido → `UNKNOWN_COMPONENT` (razão distinta);
- manifest de tools lista apenas tools ativas;
- `call_tool` exige: `tools:execute` → tool ativa → argumentos válidos contra o
  schema declarado → componente declara `tools:execute` → handler registrado;
- ordem das checagens: permissão antes de disponibilidade (não vaza informação);
- ativação exige `grants` do componente; `requires` exige consentimento explícito
  (`CONSENT_REQUIRED`);
- execução fechada rejeita toda operação (`EXECUTION_CLOSED`);
- toda recusa é registrada em `security.log.jsonl` e no journal com código,
  operação, componente e escopo;
- escopos de execuções concorrentes não se misturam.

### 8.3 O que NÃO é imposto (e por quê)

Este é um **isolamento lógico**, não um sandbox de SO. Se o agente tem acesso
direto ao filesystem, ele pode ler `SKILLS/engineering/...` sem passar pelo
runtime. O runtime não pode impedir isso em processo. Ver
`DOCUMENTATION/LIMITATIONS.md` e ADR-006 para a fronteira de execução
recomendada ao hospedeiro.

---

## 9. Agent Integration Contract

Contrato completo em `DOCUMENTATION/AGENT_CONTRACT.md`. Resumo:

### 9.1 Requisitos mínimos do agente

1. Ler arquivos de texto e executar comandos ou HTTP.
2. Aceitar configuração de raiz do repositório.
3. Sete operações: `describe`, `registry query`, `discover`, `select`,
   `activate` (que implica resolver), `read`, `close`.
4. Capacidade de manter estado entre chamadas (id de execução).

Não depende de fornecedor, modelo, SDK proprietário ou ambiente específico.

### 9.2 Três portas de entrada

| Porta | Uso | Exemplo |
|---|---|---|
| CLI | agentes com shell | `bin/pspec discover "..."`, `bin/pspec run --task "..."` |
| MCP/JSON | hosts de ferramentas | `ps_describe`, `ps_discover`, `ps_activate`, … |
| Python | código e testes | `open_session().start_execution(...)` |

### 9.3 Fluxo canônico

```
ps_describe → ps_registry_query? → ps_discover → ps_start_execution
→ ps_select → ps_plan → ps_activate → ps_read → ps_tools → ps_call_tool
→ ps_status → ps_close
```

`ps_activate` exige que os componentes tenham aparecido em `ps_select` na mesma
sessão (*activation receipts*): descoberta não autoriza uso, e pular a descoberta
é um erro explícito.

---

## 10. Como adicionar componentes

1. **Escolha a pasta** pelo tipo: `AGENTS/`, `SKILLS/`, `TOOLS/`, `WORKFLOWS/`,
   `RULES/`, dentro de uma categoria (`marketing`, `engineering`, …).
2. **Escreva o arquivo** com o bloco de metadados:

````markdown
# Título

```personal-setup:metadata
spec_version: "1.0.0"
id: skill.marketing.example
name: Example
type: skill
category: marketing
description: "Uma frase que explica o que o componente faz."
version: "0.1.0"
capabilities: [example-capability]
tags: [marketing]
keywords: [exemplo, example]
dependencies:
  - id: rule.global.context-economy
    kind: required
permissions:
  grants: [component:read]
```

## Overview
## Instructions
````

3. **Registre** o componente:

```bash
bin/pspec registry build
```

4. **Valide** (deve sair com código 0):

```bash
bin/pspec registry validate
```

5. **Teste a descoberta** com uma tarefa realista e confira se ele aparece quando
   deveria — e se **não** aparece em tarefas de outra especialidade:

```bash
bin/pspec discover "tarefa que deveria encontrar o componente"
bin/pspec discover "tarefa de outra especialidade"   # não deve aparecer
```

### Ferramentas com interface executável

Uma tool só é **invocável** se declarar `entrypoints.mcp` **e** tiver handler
registrado em `RUNTIME/handlers.py`. Sem handler, é advisory-only e a invocação
falha com `TOOL_HANDLER_MISSING` — o runtime não simula ferramentas.

```python
from personal_setup.execution import register_tool_handler
register_tool_handler("minha_tool", lambda args: {"ok": True})
```

---

## 11. Testes

```bash
cd /path/to/Lancheira
python3 bin/verify_phase1                   # 17 portões de aceitação, exit 0 = tudo ok
python3 -m unittest discover -s TESTS -v     # 335 testes
./bin/pspec selftest                        # equivalente
./bin/pspec demo all                        # 5 cenários
./bin/pspec registry validate               # integridade do índice
```

| Suíte | Testes | Cobertura |
|---|---|---|
| `test_registry.py` | 22 | metadados, schema, ids únicos, duplicatas, drift, consultas |
| `test_discovery.py` | 23 | análise de tarefa, score, seleção, corte de ruído, permissões |
| `test_resolver.py` | 18 | obrigatórias, opcionais, condicionais, ciclos, conflitos, duplicatas |
| `test_loading.py` | 17 | carregamento seletivo, cache, atomicidade, rastreio, portão de seleção |
| `test_isolation.py` | 20 | escopo, permissões, tools, ciclo de vida, consentimento |
| `test_phase1_hardening.py` | 40 | ativação sem seleção, ciclo de sessão, entrada hostil no MCP, contenção de caminho, integridade do journal, concorrência, autoridade do CLI |
| `test_composition.py` | 8 | duas especialidades, permissões por componente, duplicatas |
| `test_demo_scenarios.py` | 22 | os cinco cenários, verificações de efeito |
| `test_mcp.py` | 19 | contrato, validação de parâmetros, receipts, auditoria |
| `test_journal.py` | 13 | append-only, ordenação, redação de segredos |
| `test_cli.py` | 8 | comandos documentados |
| `test_security_adversarial.py` | 68 | os três achados da auditoria + autoridade do CLI |
| `test_concurrency_receipts.py` | 22 | claim atômico do recibo sob threads |
| `test_mcp_selection_metadata.py` | 34 | seleção usa os metadados da descoberta |

**Qualidade dos testes:** não basta "não lançou exceção". Cada teste de
mecanismo verifica o *efeito*: quantos arquivos foram lidos, quais ids ficaram
ativos, qual código de erro foi emitido, se o evento chegou ao log de segurança.

Métricas monitoradas (disponíveis em `execution.metrics()`):

`components_loaded`, `components_ignored`, `dependencies_resolved`,
`duplicates_prevented`, `denied_operations`, `files_read`,
`discovery_ms`, `activation_ms`, `tool_calls`.

---

## 12. Limitações conhecidas

Ver `DOCUMENTATION/LIMITATIONS.md` para a lista completa e honesta. Resumo:

- **Isolamento lógico, não de SO.** Filesystem direto ignora o escopo. O
  hospedeiro deve rodar o agente em uma visão de filesystem que contenha apenas
  os arquivos ativos (ADR-006).
- **Análise de tarefa é heurística** (léxico EN/PT). Para tarefas ambíguas, o
  agente deve passar requisitos explícitos.
- **Journal é local** (JSONL). Não é transporte, não é agregador central.
- **Uma tool só é executável com handler registrado** em processo.
- **MCP**: a fachada expõe o contrato e um servidor stdio de linha a linha
  (JSON request/response). Handshake MCP completo (`initialize`) não está
  implementado nesta fase.
- **Concorrência**: um `PersonalSetupSession` é thread-safe para as operações do
  runtime, mas não há coordenação entre processos. Journal é append-only e
  tolera escrita concorrente via `fsync` + sequência local; múltiplos processos
  podem intercalar linhas (a sequência continua monotônica por processo).

---

## 13. Decisões arquiteturais

Índice em `DOCUMENTATION/adr/`:

| ADR | Decisão |
|---|---|
| 001 | Metadados YAML embutidos no próprio Markdown do componente |
| 002 | Índice daemonless e versionado, fail-closed em drift |
| 003 | Zero dependências externas; validador de schema próprio |
| 004 | Descoberta heurística determinística, plugável |
| 005 | Journal JSONL append-only por processo, com redação |
| 006 | Isolamento lógico com fronteira de execução declarada |
| 007 | Fachada MCP como contrato primário, não Claude/Codex-specific |

Manutenção de componentes: ver §10. O manual será mantido na raiz de
`DOCUMENTATION/`; as ADRs guardam o *porquê*.

---

## 14. Estado da Fase 1

| Critério | Estado |
|---|---|
| Estrutura central | ✅ implementada |
| Capability Registry funcional | ✅ índice, consultas, validação, rebuild |
| Padrão de metadados validado | ✅ JSON Schema + validação semântica |
| Descoberta sem instruções | ✅ testada (nenhum I/O) |
| Seleção de recursos | ✅ com corte de relevância e pré-voo de permissões |
| Dynamic Loading operacional | ✅ loader com hash, cache, seções, unload |
| Dependências automáticas | ✅ required/optional/conditional, ciclos, conflitos |
| Isolamento verificável | ✅ 20 testes de fronteira e recusa |
| Escopos e permissões | ✅ grants/requires, perfis, receipts |
| Contrato documentado | ✅ `AGENT_CONTRACT.md`, MCP + CLI + Python |
| Cenários A–E | ✅ 5/5 passando |
| Ativação só após seleção | ✅ imposta em `Execution` (não só na fachada) |
| Ciclo de vida de sessão | ✅ `close()` encerra execuções, revoga recibos, sela journals |
| Integridade do journal | ✅ digest encadeado gravado no selo |
| Testes automatizados | ✅ 335/335 |
| Portões de aceitação | ✅ 17/17 |
| Documentação | ✅ este manual + ADRs + relatório |

**Fase 1 concluída.** Nenhuma funcionalidade da Fase 2 ou 3 foi antecipada.
O registro da passagem de endurecimento (H1–H7) está na §9.1 do relatório.
