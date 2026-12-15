# Lancheira 🧰

> Biblioteca operacional de capacidades para agentes de IA em um repositório GitHub.

A Lancheira é um **catálogo versionado de capacidades operacionais** que agentes
usam em tarefas reais. Cada componente — agente, skill, tool, workflow ou rule —
é um arquivo Markdown com instruções operacionais, especialização, ferramentas
utilizáveis, regras e limites de responsabilidade.

O runtime que opera o catálogo é pequeno e deliberado: registry validado,
descoberta determinística, seleção com autorização de ativação, resolução de
dependências, carregamento seletivo, permissões internas e journal local.

## O que a Lancheira é

**Biblioteca de capacidades para agentes que já têm seu próprio ambiente.**
O agente continua comandando seu fluxo de trabalho — seu ambiente de execução,
suas sessões, seu filesystem, suas ferramentas. A Lancheira acrescenta
capacidades organizadas e verificáveis, sem substituir o ambiente do agente.

O escopo atual está registrado no [ADR-014](DOCUMENTATION/adr/ADR-014-scope-simplification.md):
biblioteca em repositório; sem servidor MCP; sem sandbox de sistema operacional;
sem gerenciamento de sessões conversacionais; sem coleta externa de journals.

## O que a Lancheira **não** é

| Não é | O que isso significa |
|---|---|
| Chatbot / assistente conversacional | Não conversa nem interpreta comandos em linguagem natural. |
| Plataforma de sessões | Não gerencia conversas, timeouts ou memória de diálogo. O ciclo de vida é da **execução** (tarefa). |
| Servidor MCP / protocolo de ferramentas | Sem servidor, sem handshake, sem manifesto externo. |
| Sandbox de sistema operacional | Não confina o processo: `safe_relpath`/`path_is_contained` contêm caminhos **dentro do repositório**, nada além disso. |
| Serviço hospedado | Não há deploy, login, API pública ou dashboard. |
| Orquestrador de agentes | Não decide quais agentes executam nem coordena equipes. |
| Infraestrutura de logs externa | O journal é local, para depuração e rastreabilidade. Sem upload, WORM ou coleta remota. |
| Executor de código | Não executa o que as capacidades descrevem. |

## Princípio operacional

> **Prover capacidades sem substituir o ambiente do agente.**
>
> A Lancheira **não deve** reconstruir o ambiente que o agente já possui.

A Lancheira **não é** o ambiente de execução do agente. O agente continua
responsável por seu próprio contexto de execução, ferramentas e
decisões — exceto onde esta biblioteca reivindicar explicitamente controle. As
capacidades fazem parte do trabalho real que o agente já realiza.

### Princípios

1. **A Lancheira procura e ativa capacidades.** Não gerencia sessões.
2. **A Lancheira prescreve comportamento das capacidades.** Não orquestra agentes.
3. **As capacidades descrevem como executar tarefas.** O agente decide quando e como usá-las.
4. **O encerramento é da execução.** `execution.close()` revoga o escopo
   (componentes ativos e recibos) ao fim da tarefa. Não existe ciclo de vida de
   conversa.

## Modelo de Componentes

A Lancheira organiza capacidades em cinco tipos:

```
agent.marketing.copywriter
├── identity        → copywriter, escrita estratégica e conversão
├── capabilities    → copywriting, marketing, estratégia de conteúdo
├── instructions    → como trabalhar, o que entregar
├── limitations     → limites de responsabilidade
└── dependencies    → [] (sem dependências até agora)

skill/…             → técnicas especializadas (a construir)
tool/…              → ferramentas especializadas (a construir)
workflow/…          → fluxos completos (a construir)
rule/…              → normas aplicáveis (a construir)
```

Os quatro tipos não-agente estão previstos pelo modelo de metadados, mas ainda
não têm componentes: serão construídos a partir das necessidades reais dos
agentes, sem inventar dependências ou responsabilidades.

### Exemplo de entrada

```yaml
---
id: agent.marketing.copywriter
type: agent
category: marketing
status: beta
metadata_version: "1.0"
created_at: 2026-12-14
updated_at: 2026-12-14
owners:
  - role: maintainer
    contact: gabriel@example.com
capabilities:
  - copywriting
  - marketing
  - strategy
grants_permissions:
  - component:read
  - component:activate
requires_permissions: []
dependencies:
  components: []
  capabilities: []
  permissions: []
entrypoints:
  tools: []
limits:
  execution_scope: task
  availability: enabled
  max_concurrent: 1
keywords:
  - copywriting
  - copy
  - campanha
tags: [marketing]
description: |
  Especialista em escrita estratégica, persuasão e conversão.
---
```

## Catálogo inicial

| Agente | Especialidade |
|---|---|
| `agent.marketing.copywriter` | Escrita estratégica, persuasão, conversão, campanhas e conteúdo. |
| `agent.engineering.software-engineer` | Análise, arquitetura, implementação, revisão, qualidade e manutenção de software. |
| `agent.design.designer` | Design visual, UX/UI, sistemas visuais e qualidade estética. O código é complemento, não o núcleo. |
| `agent.security.hacker` | Segurança ofensiva autorizada: pentest, identificação e documentação de vulnerabilidades. Correções são roteadas ao Software Engineer. |
| `agent.entertainment.screenwriter` | Narrativas, roteiros e conteúdo de entretenimento. Distinto do Copywriter. |

Todos em status `beta`, sem dependências declaradas.

## Arquitetura

```
Lancheira/
├── AGENTS/                   → Componentes do tipo agent
│   ├── marketing/copywriter.md
│   ├── engineering/software-engineer.md
│   ├── design/designer.md
│   ├── security/hacker.md
│   └── entertainment/screenwriter.md
├── SKILLS/                   → Componentes do tipo skill (estrutura vazia)
├── TOOLS/                    → Componentes do tipo tool (estrutura vazia)
├── WORKFLOWS/                → Componentes do tipo workflow (estrutura vazia)
├── RULES/                    → Componentes do tipo rule (estrutura vazia)
├── REGISTRY/                 → Índice versionado + schema
│   ├── index.json
│   └── schema/component.v1.schema.json
├── CORE/personal_setup/      → Runtime (biblioteca Python)
│   ├── runtime.py            → PersonalSetupRuntime / open_runtime
│   ├── discovery.py          → descoberta, seleção, receipts
│   ├── execution.py          → escopo de execução + carregamento seletivo
│   ├── policy.py             → HostPolicy, permissões, receipts (legível offline)
│   ├── registry.py           → build, validação, integridade
│   ├── metadata.py           → parsing e validação YAML (frontmatter próprio)
│   ├── journal.py            → journal JSONL local, redação, selo
│   └── …
├── bin/pspec                 → CLI de operação
├── bin/verify_phase1         → Portões de aceitação do escopo
├── .runtime/                 → Gerado em execução: journal.jsonl e
│                               security.log.jsonl (não versionado)
└── TESTS/                    → Suíte automatizada sobre componentes de fixture
```

## Modelo de Permissões (H6)

- **Sem wildcard (`*`).** Permissões são explícitas.
- **Perfis declarados:** `readonly`, `default`, `analyst`, `builder`, `operator`.
- **Teto por perfil:** cada perfil tem um conjunto fixo de permissões; um
  `grant` nunca amplia além do teto.
- **`HostPolicy` pertence ao host** (ADR-008): quem executa decide o teto.

```python
from personal_setup.runtime import open_runtime
from personal_setup.policy import HostPolicy

runtime = open_runtime(
    policy=HostPolicy.legacy(authority=("component:read", "component:activate"))
)
```

## Contrato de integração

O contrato com agentes compatíveis está em
[DOCUMENTATION/AGENT_CONTRACT.md](DOCUMENTATION/AGENT_CONTRACT.md). Duas portas
de entrada sobre a mesma API: **biblioteca Python** e **CLI** (`bin/pspec`).

Fluxo canônico:

```
descobrir (discover) → selecionar (select) → ativar (activate) → executar → encerrar (close)
```

O encerramento é obrigatório: `execution.close()` revoga o escopo da tarefa.

### Exemplo Python

```python
from personal_setup.runtime import open_runtime

runtime = open_runtime()
execution = runtime.start_execution("Escreva um anúncio de conversão.")

candidates = execution.discover()            # apresenta candidatos
execution.select(candidates)                  # autoriza a ativação
execution.activate(["agent.marketing.copywriter"])
payload = execution.read("agent.marketing.copywriter")
# ... trabalhe com o conteúdo ...
execution.close(reason="tarefa concluída")    # revoga o escopo
```

## Início rápido

```bash
# Descobrir capacidades para uma tarefa
python3 bin/pspec discover "Crie uma campanha de lançamento"

# Executar um ciclo completo (descoberta → ativação → carregamento → encerramento)
python3 bin/pspec run --task "Escreva um anúncio de conversão"

# Validar registry
python3 bin/pspec registry validate

# Rodar portões de aceitação e testes
python3 bin/verify_phase1
python3 -m unittest discover -s TESTS
```

## Governança

- **Novo componente:** criar arquivo Markdown com frontmatter válido, rebuildar o
  registry (`python3 bin/pspec registry build`) e rodar a validação.
- **Metadata Standard:** [DOCUMENTATION/METADATA_STANDARD.md](DOCUMENTATION/METADATA_STANDARD.md)
- **Limitações:** [DOCUMENTATION/LIMITATIONS.md](DOCUMENTATION/LIMITATIONS.md)
- **Decisões de arquitetura:** [DOCUMENTATION/adr/](DOCUMENTATION/adr/)

## Métricas atuais

- **5 componentes** (5 agentes, 0 skills, 0 tools, 0 workflows, 0 rules)
- **233 testes automatizados** — suíte verde
- **16 portões de aceitação** (`bin/verify_phase1`)
- **0 dependências externas** — Python stdlib apenas
- **5 agentes definidos** — Copywriter, Software Engineer, Designer, Hacker, Screenwriter

## Licença

Uso interno — ver repositório para detalhes.
