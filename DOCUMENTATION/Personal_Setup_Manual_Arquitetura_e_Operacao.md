# Personal Setup — Manual de Arquitetura e Operação

**Versão:** 1.1 (simplificação de escopo — ADR-014)
**Spec:** `1.0.0` · **Runtime:** `0.1.0`
**Status:** infraestrutura funcional e testada. 233 testes automatizados, 16 portões de aceitação, 5 agentes reais no catálogo.

---

## 1. O que é o Personal Setup

Uma **biblioteca operacional modular de capacidades** para agentes de IA. O
repositório contém agentes, skills, ferramentas, workflows e regras. Nenhuma
execução carrega o repositório inteiro: cada tarefa descobre, seleciona e carrega
apenas o que precisa, dentro de um escopo com permissões e auditoria local.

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

Também **não é**: servidor MCP, sandbox de sistema operacional, gerenciador de
sessões conversacionais, serviço hospedado nem infraestrutura de coleta de logs
(ADR-014). O agente já tem o próprio ambiente; a Lancheira não o substitui.

### O problema que resolve

Com 400 agentes, 600 skills e 300 ferramentas, um agente que "lê o repositório"
gasta contexto e atenção com conteúdo irrelevante. O Personal Setup troca isso por
um catálogo de metadados (dezenas de KB) que pode ser consultado em milissegundos,
seguido de carregamento seletivo dos poucos arquivos realmente usados.

Na operação atual (catálogo com 5 agentes), a ativação do Copywriter para uma
tarefa de campanha **lê 1 arquivo dos componentes disponíveis**. Os arquivos dos
outros agentes nunca são abertos.

---

## 2. Arquitetura

### 2.1 Componentes

Um componente é um arquivo Markdown autocontido com duas partes:

1. **Frontmatter YAML** (entre delimitadores `---`): metadados estruturados.
   Esquema detalhado em [METADATA_STANDARD.md](METADATA_STANDARD.md).
2. **Corpo Markdown**: instruções, diretrizes, exemplos, limites.

```markdown
---
id: agent.marketing.copywriter
type: agent
...
---

# Copywriter

Você é um especialista em escrita estratégica...
```

O runtime nunca injeta capacidade que não foi explicitamente declarada e
ativada. Não existe "auto-carregamento" nem "discovery por afinidade" fora da
descoberta explícita.

### 2.2 Tipos de componente

| Tipo | Prefixo | Papel | Exemplos |
|---|---|---|---|
| `agent` | `agent.` | Especialista com identidade, capacidades e limites | `agent.marketing.copywriter` |
| `skill` | `skill.` | Técnica especializada, composta e reutilizável | (estrutura vazia hoje) |
| `tool` | `tool.` | Ferramenta operacional com entrypoints | (estrutura vazia hoje) |
| `workflow` | `workflow.` | Sequência de passos para um objetivo | (estrutura vazia hoje) |
| `rule` | `rule.` | Restrição, regra de negócio, política | (estrutura vazia hoje) |

Os quatro tipos não-agente são previstos pelo modelo de metadados e pelo
resolver; ainda não têm componentes — serão criados conforme as necessidades
reais dos agentes.

### 2.3 Metadados — resumo

Exemplo real (o arquivo completo tem 30 campos; ver
[METADATA_STANDARD.md](METADATA_STANDARD.md)):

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
keywords: [copywriting, copy, campanha]
tags: [marketing]
description: |
  Especialista em escrita estratégica, persuasão e conversão.
---
```

Campos-chave:

| Campo | O que controla |
|---|---|
| `dependencies` | `components` (ids diretos), `capabilities` (resolvidos por prioridade), `permissions` (obrigatórias), com condicionais (`when`) e opcionais (`reason`). |
| `entrypoints` | `tools[]` com `input_schema`/`output_schema` (JSON Schema); `cli[]`. |
| `grants_permissions` / `requires_permissions` | O que o componente dá e exige (§5). |
| `limits.availability` | `enabled` / `disabled` / `deprecated` — disponibilidade no índice (§5). |

### 2.4 Relações entre componentes

Quatro dimensões de relação (campos de metadados):

| Campo | Conteúdo | Exemplo |
|---|---|---|
| `skills` | ids de skill | `skill.eng.code-review` |
| `agents` | ids de agent | `agent.engineering.software-engineer` |
| `workflows` | ids de workflow | `workflow.eng.release-flow` |
| `tools` | ids de tool | `tool.eng.static-analysis` |

São relações descritivas (para navegação e descoberta), **não** dependências.
Dependências são resolvidas por `dependencies` (§3).

*(Os ids acima são ilustrativos; o catálogo atual não contém esses componentes.)*

### 2.5 Estrutura do repositório

```
Lancheira/
├── AGENTS/                    → Componentes do tipo agent
│   ├── marketing/copywriter.md
│   ├── engineering/software-engineer.md
│   ├── design/designer.md
│   ├── security/hacker.md
│   └── entertainment/screenwriter.md
├── SKILLS/                    → Componentes do tipo skill (estrutura vazia)
├── TOOLS/                     → Componentes do tipo tool (estrutura vazia)
├── WORKFLOWS/                 → Componentes do tipo workflow (estrutura vazia)
├── RULES/                     → Componentes do tipo rule (estrutura vazia)
├── REGISTRY/
│   ├── index.json             → Índice de todos os componentes
│   └── schema/component.v1.schema.json
├── CORE/personal_setup/       → Runtime Python
│   ├── runtime.py             → PersonalSetupRuntime / open_runtime
│   ├── registry.py            → build, validação, integridade
│   ├── discovery.py           → descoberta, seleção, receipts
│   ├── execution.py           → escopo de execução, carregamento, ferramentas
│   ├── resolver.py            → resolução de dependências
│   ├── policy.py              → HostPolicy, permissões, receipts legíveis
│   ├── journal.py             → journal JSONL local + selo
│   ├── security.py            → SecurityLog
│   ├── task.py                → análise heurística de tarefa
│   ├── metadata.py            → parser YAML próprio + validação
│   └── util.py                → safe_relpath, path_is_contained
├── bin/pspec                  → CLI
├── bin/verify_phase1          → Portões de aceitação
├── .runtime/                  → Gerado em execução: journal.jsonl e
│                                security.log.jsonl (não versionado)
├── TESTS/                     → Suíte automatizada
└── DOCUMENTATION/
    ├── AGENT_CONTRACT.md      → Contrato de integração
    ├── METADATA_STANDARD.md   → Esquema de metadados
    ├── PERMISSION_STANDARD.md → Modelo de permissões
    ├── LIMITATIONS.md         → Limitações e fronteiras
    ├── adr/                   → Architecture Decision Records
    └── reports/               → Relatórios
```

---

## 3. Registry e resolução de dependências

### 3.1 Construção do registry

```bash
python3 bin/pspec registry build
```

- Percorre todos os diretórios de componentes (`AGENTS/`, `SKILLS/`, `TOOLS/`, `WORKFLOWS/`, `RULES/`).
- Extrai metadados de cada arquivo (frontmatter YAML).
- Valida contra o JSON Schema + validações semânticas.
- Gera `REGISTRY/index.json` com:
  - lista de componentes (id, tipo, caminho, capabilities, status);
  - digests de todos os arquivos (para verificação de integridade);
  - ordenação estável (por id);
  - fingerprint de integridade.
- **Atualiza o filesystem apenas se bem-sucedido** (atomicidade).

### 3.2 Validação do registry

```bash
python3 bin/pspec registry validate
```

Saída JSON: `{"ok": true, "errors": [], "warnings": [], "drift": []}`.

Detecta:

- `missing_files` — componente registrado mas arquivo ausente.
- `missing_entries` — arquivo presente mas não registrado.
- `digest_mismatch` — arquivo alterado após build (drift).
- `digest_missing` — arquivo sem digest.
- `duplicate_ids` — id repetido.

Qualquer erro ou drift → `fail-closed`: nada pode ser ativado.

### 3.3 Resolução de dependências

Ao ativar um componente, o runtime resolve:

1. **Dependências diretas** (`dependencies.components`): ids explícitos.
   - `optional: true` → só carrega se `include_optional_justified_by` justificar.
2. **Dependências por capacidade** (`dependencies.capabilities`):
   - `priority: preferred | fallback | any` (default: `any`).
   - Prioridade: preferred > fallback > any.
   - Skill > Tool > Workflow > Rule > Agent.
   - Score de descoberta (maior primeiro).
   - ID em ordem alfabética (desempate final).
   - **No máximo 1 por capacidade declarada.**
   - `optional: true` → só carrega com justificativa.
   - `when: <capacidade>` → só resolve se a capacidade está ativa.
3. **Dependências por permissão** (`dependencies.permissions`):
   - Se `required: true` e o escopo não tem a permissão → falha.
   - Se `required: false` → apenas informativo.

**Advertências** (não bloqueiam):

- dependência direta que não existe no registry (`dangling_direct`);
- capacidade sem componente que a resolva (`unresolved`).

---

## 4. Descoberta (Discovery)

A descoberta é determinística e explícita. Não há "auto-discovery" implícito.

### 4.1 Pesos de descoberta

| Fonte | Peso |
|---|---|
| `capabilities` | 4.0 |
| `category` | 3.0 |
| `keywords` | 1.5 |
| `tags` | 1.0 |
| `name` | 1.0 |

### 4.2 Seleção e formato de entrada

- **Top-K**: 5 por padrão, máximo 20.
- **Floor**: score mínimo = 40% do melhor candidato.
- **Weak match**: se o único alinhamento for por categoria (sem capability,
  keyword ou tag), score × 0.35 e motivo `weak_match_category_only` (exceto
  quando o id é fixado explicitamente).
- **Statuses indisponíveis** (`disabled`, `deprecated`) são excluídos na
  descoberta.

### 4.3 Contrato de entrada

O agente pode fornecer:

```json
{
  "task": "Crie uma campanha de anúncios...",
  "explicit": {
    "capabilities": ["marketing", "copywriting"],
    "categories": ["marketing"],
    "keywords": ["campanha"]
  }
}
```

- `explicit.capabilities` → adicionado com peso 4.0.
- `explicit.categories` → adicionado com peso 3.0.
- `explicit.keywords` → adicionado com peso 1.5.
- Campos são **aditivos** (não substituem o resultado da análise heurística).
- Tarefa sem texto → usa apenas `explicit` (se presente).

### 4.4 Recibo de descoberta

Toda descoberta produz um `discovery_receipt_token` (base64url de um JSON com
`v`, `kind`, `execution_id`, `runtime_id`, `task_id`, `candidate_ids`,
`payload_sha256`, `claims`, `exp_ms`). A seleção deve ser vinculada a uma
descoberta da mesma execução (ver [AGENT_CONTRACT.md](AGENT_CONTRACT.md)).

---

## 5. Permissões

Modelo completo em [PERMISSION_STANDARD.md](PERMISSION_STANDARD.md). Resumo:

- Perfis (`readonly`, `default`, `analyst`, `builder`, `operator`) são tetos
  concretos, sem wildcard.
- `HostPolicy` pertence ao host (ADR-008); o runtime nunca se concede
  autoridade.
- `grants_permissions` do componente: permissões que ele confere ao ser ativado.
- `requires_permissions` do componente: permissões necessárias para ativá-lo.
- `limits.availability`:
  - `enabled` — disponível.
  - `disabled` — excluído da descoberta; ativação recusa (`COMPONENT_UNAVAILABLE`).
  - `deprecated` — funciona, mas gera `Warning: Component X is deprecated`.

### 5.1 Enforce de permissões

Ao ativar:

1. Verificar `requires_permissions` (obrigatórias) contra o escopo.
2. Verificar `dependencies.permissions` (obrigatórias) contra o escopo.
3. Se faltar → falha com `MissingGrantsError` e lista do que falta.

Permissões são cumulativas por ativação: escopo ganha `grants_permissions` do
componente + `grants_permissions` de suas dependências resolvidas.

---

## 6. Ativação e carregamento seletivo

### 6.1 Selective loading

Ao ativar um componente, o runtime carrega:

- O próprio componente (corpo completo).
- Dependências resolvidas (§3.3), carregadas atomicamente.

Nada além disso. Exemplo: ativar `agent.marketing.copywriter` lê o
`copywriter.md` (e eventuais dependências resolvidas); os arquivos dos outros
agentes não são tocados. Verificado pelos testes de selectividade
(`TESTS/test_loading.py`) e pelo portão `selective loading`.

### 6.2 Manifesto de ferramentas

Quando um componente tem `entrypoints.tools` (com `input_schema`), o manifesto
da execução expõe apenas ferramentas de componentes ativos:

```json
{
  "tools": [
    {"name": "analyze_symptoms", "description": "...", "input_schema": {...}}
  ],
  "permissions": {...},
  "note": "Only active tools are exposed. Invocation requires tools:execute."
}
```

Invocação: `execution.call_tool(name, arguments)` — com validação de argumentos
pelo `input_schema` declarado e recusa `TOOL_HANDLER_MISSING` se nenhum handler
estiver registrado. Não há componentes com ferramentas hoje.

### 6.3 Ciclo de vida da ativação

```
discover → select → activate → (read/call_tool...)* → close
```

- Um componente permanece ativo até `execution.close()` ou `unload(token)`.
- Re-ativar é idempotente (contador `duplicates_prevented`).
- Ativação é atômica: ou tudo carrega, ou nada fica ativo.

---

## 7. Auditoria

O runtime escreve **dois** registros locais, gerados durante a execução no
diretório `.runtime/` (criado sob demanda, não versionado):

1. `journal.jsonl` — eventos de execução (discover, select, activate, read, close);
2. `security.log.jsonl` — recusas e violações (`security.denied`).

Warnings (ex.: `Warning: Component X is deprecated`) seguem para `stderr`, sem
arquivo próprio.

Cada registro tem `seq` (monotônico por processo), `ts` (UTC ISO), `event` e
código de recusa. Segredos são redigidos (`redacted:***`). O journal local é
para depuração e rastreabilidade — não há coleta externa (ADR-014).

Os portões (`bin/verify_phase1`) cobrem: integridade do registry, índice
commitado, zero dependências externas, fronteira de escopo, suíte de testes,
carregamento seletivo, isolamento, ciclo de execução, documentação, contrato de
CLI, H1 (seleção autoriza ativação), revogação por execução, contenção de
caminhos (H4), integridade do journal (H5), autoridade do host na CLI (H7) e a
suíte de endurecimento.

---

## 8. Suíte de testes

```bash
python3 -m unittest discover -s TESTS
```

233 testes automatizados, todos verdes. Cobrem:

| Área | Arquivo |
|---|---|
| Registry e metadados | `test_registry.py` |
| Descoberta e seleção | `test_discovery.py` |
| Carregamento seletivo | `test_loading.py` |
| Isolamento e recusas | `test_isolation.py` |
| Composição e dependências | `test_composition.py` |
| Resolução de dependências | `test_resolver.py` |
| Concorrência e recibos | `test_concurrency_receipts.py` |
| Segurança adversarial | `test_security_adversarial.py` |
| Endurecimento H1–H7 | `test_phase1_hardening.py` |
| Journal e selo | `test_journal.py` |
| CLI | `test_cli.py` |

Os testes de mecanismos usam componentes de fixture em repositórios temporários;
os de integração usam o catálogo real.

---

## 9. Portas de entrada

Duas portas sobre a mesma API (ADR-014): **biblioteca Python** e **CLI**
(`bin/pspec`). Não há servidor, protocolo nem fachada externa.

As garantias de segurança valem para ambas as portas — são impostas pelo
runtime, não pela interface (ver [AGENT_CONTRACT.md](AGENT_CONTRACT.md)):

- ativação só de componente descoberto e selecionado na mesma execução;
- recibos vinculados à execução, com consumo único e expiração;
- permissões conforme `HostPolicy` (sem wildcard, sem auto-concessão);
- caminhos de componente contidos na raiz do repositório;
- encerramento revoga o escopo.

---

## 10. Exemplo rápido

```python
import sys
sys.path.insert(0, "CORE")

from personal_setup.runtime import open_runtime

# Abrir runtime
runtime = open_runtime()

# Criar execução para uma tarefa
execution = runtime.start_execution("Escreva um anúncio de conversão.")

# Descobrir candidatos
candidates = execution.discover()

# Selecionar (autoriza ativação)
execution.select(candidates)

# Ativar (o runtime resolve dependências e carrega)
execution.activate(["agent.marketing.copywriter"])

# Ler instruções
payload = execution.read("agent.marketing.copywriter")
# payload["content"] → corpo Markdown do componente

# Encerrar o escopo (obrigatório)
execution.close(reason="tarefa concluída")
```

---

## 11. PSPEC CLI

```bash
# Descobrir capacidades
python3 bin/pspec discover "Crie uma campanha" --top-k 5

# Ciclo completo (descoberta → ativação → leitura → encerramento)
python3 bin/pspec run --task "Escreva um anúncio de conversão"

# Listar componentes
python3 bin/pspec registry list
python3 bin/pspec registry list --type agent --category marketing

# Mostrar componente
python3 bin/pspec registry show agent.marketing.copywriter

# Validar registry
python3 bin/pspec registry validate

# Info
python3 bin/pspec info
```

Saída é JSON estruturado. Erros retornam exit code != 0.

---

## 12. Execução e ciclo de vida

O que tem ciclo de vida é a **execução** (a unidade de trabalho), não uma
conversa. `execution.close(reason)`:

- descarrega componentes ativos;
- revoga recibos de descoberta/seleção;
- grava `execution.closed` no journal;
- a partir daí, toda operação naquela execução é recusada
  (`EXECUTION_CLOSED`). Outras execuções do mesmo runtime seguem normais.

Não há timeout de execução, relógio de inatividade ou fechamento automático: o
encerramento é um ato de quem abriu a execução (o host/agente). O journal e o
selo de integridade (`Journal.seal()`) registram o que aconteceu, com cadeia
SHA-256 detectável por comparação.

---

## 13. Auditoria de segurança (portões)

Os portões de aceitação (`bin/verify_phase1`) verificam, entre outros:

- **H1** — ativação exige seleção (`ACTIVATION_WITHOUT_DISCOVERY`).
- **Revogação** — encerramento recusa operações e revoga recibos.
- **H4** — caminhos contidos na raiz (`PATH_ESCAPES_ROOT`).
- **H5** — journal com selo de integridade (adulteração detectável).
- **H6** — permissões sem wildcard, teto por perfil.
- **H7** — CLI não concede `shell:execute`/`secret:read` (`GRANT_NOT_AUTHORISED`).

A suíte adversarial (`test_security_adversarial.py`) cobre receipts replayados,
cross-execução, path traversal, payloads maliciosos e paridade de superfície.

---

## 14. Limitações conhecidas

Ver [LIMITATIONS.md](LIMITATIONS.md). Em resumo:

1. Análise de tarefa é heurística (não entende intenção como um LLM).
2. Isolamento é lógico, não é sandbox de SO (fora de escopo — ADR-014).
3. Journal é local; não há coleta externa (fora de escopo — ADR-014).
4. Ferramentas precisam de handler registrado para serem invocáveis.
5. Estado de execução é por processo.
6. Não há rotação de journal, busca vetorial, multi-tenant ou auto-scaling.
7. Metadados são em inglês; manual em português; léxico bilíngue.

---

**Fim do manual.**
