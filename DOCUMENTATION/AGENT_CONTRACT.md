# Contrato de Integração — Lancheira

> **Para agentes compatíveis com a Lancheira.**
> Este documento é o contrato estável entre o agente e a biblioteca.

---

## 1. Visão Geral

A Lancheira é uma **biblioteca de capacidades**: o agente descobre, seleciona,
ativa e lê capacidades (agentes, skills, tools, workflows, rules) a partir de um
catálogo versionado em um repositório.

Duas portas de entrada sobre a **mesma** API:

1. **Biblioteca Python** (`CORE/personal_setup/`) — para agentes em Python e
   para testes.
2. **CLI** (`bin/pspec`) — para agentes com acesso a shell.

A unidade de trabalho é a **tarefa/escopo de execução**. O agente abre uma
execução, trabalha e encerra; o encerramento revoga o escopo. Não existe
gerenciamento de sessões conversacionais (ver
[ADR-014](adr/ADR-014-scope-simplification.md)).

### Conceitos

- **Capacidade** — especialização operacional autocontida, embutida em um
  arquivo Markdown.
- **Componente** — arquivo Markdown com frontmatter YAML (metadados) + corpo
  (instruções).
- **Registry** — índice de todos os componentes do repositório.
- **Escopo de execução** — ciclo de vida `discover → select → activate → … →
  close` em torno de uma tarefa. A ativação é limitada ao escopo.
- **Recibos de descoberta/seleção** — identidade verificável (agora legível
  offline) vinculando cada fase à tarefa e à execução.
- **Manifesto de ferramentas** — quando um componente declara
  `entrypoints.tools`, seu manifesto expõe ferramentas executáveis do runtime.
  Não há componentes com ferramentas hoje.

---

## 2. Fluxo Canônico

```
descobrir (discover) → selecionar (select) → ativar (activate) → trabalhar → encerrar (close)
```

| Etapa | Ação | Obrigatório? | Observação |
|---|---|---|---|
| 1 | `start_execution(task)` | ✅ | Define a tarefa e o escopo. |
| 2 | `discover(...)` | ✅ | Apresenta candidatos por ordem de confiança. |
| 3 | `select(...)` | ✅ | Atualiza a lista branca de ativação. A ativação exige seleção. |
| 4 | `activate(ids)` | ✅ | Traz as capacidades para o escopo. |
| 5 | `read(id)` / `call_tool(...)` | Conforme a tarefa | Operações dentro do escopo. |
| 6 | `close(reason)` | ✅ | Revoga o escopo: descarrega componentes e revoga recibos. |

**O encerramento é obrigatório.** Uma execução encerrada recusa qualquer
operação posterior.

---

## 3. Porta: Biblioteca Python

```python
import sys
sys.path.insert(0, "CORE")

from personal_setup.runtime import open_runtime

runtime = open_runtime()
execution = runtime.start_execution("Escreva um anúncio de conversão.")

# 1) Descobrir
found = execution.discover()
# found.candidates -> [{"id", "name", "type", "category", "capabilities", "match"}]
# found.discovery_receipt_token -> recibo da descoberta

# 2) Selecionar
selection = execution.select(found)          # ou select(found, ids=[...])
# selection.selected -> [{"id", "name"}]     # autoriza a ativação
# selection.selection_receipt_token -> recibo da seleção

# 3) Ativar
execution.activate(["agent.marketing.copywriter"])

# 4) Trabalhar
payload = execution.read("agent.marketing.copywriter")
# payload -> {"id", "type", "name", "description", "content", "path", "active"}

# 5) Encerrar (obrigatório)
execution.close(reason="tarefa concluída")
# -> {"closed": True, "receipts_revoked": N, ...}
```

### APIs principais

```python
# Runtime
open_runtime(root=None, *, journal_root=None, policy=None, permissions=None, profile=None)
runtime.registry          # CapabilityRegistry
runtime.security_log      # SecurityLog (CSV local)
runtime.journal           # Journal (JSONL local)
runtime.start_execution(task_text, *, profile=None, permissions=None, policy=None)
runtime.get_execution(execution_id)
runtime.grant(permissions, *, purpose, execution_id="")

# Execution
execution.execution_id / task_id / task / discovered / selected / active
execution.discover(text=None, *, explicit=None, limit=25, min_score=1.0,
                   types=None, category=None)
execution.select(candidates, *, ids=None, requested=None, types=None,
                 categories=None, max_components=20, discovery_receipt=None)
execution.activate(component_ids, *, include_optional_justified_by=None,
                   reason="selected")
execution.read(component_id)
execution.call_tool(name, arguments)      # exige tools:execute
execution.tool_manifest()                 # ferramentas dos componentes ativos
execution.unload(token)
execution.close(reason="completed")
execution.metrics()
```

Ferramentas declaradas em `entrypoints.tools` são expostas pelo
`tool_manifest()` da execução (apenas de componentes ativos) e invocadas via
`call_tool`, com validação estrita de argumentos pelo `input_schema`
declarado e handler registrado. Não há componentes com ferramentas hoje.

---

## 4. Porta: CLI (`bin/pspec`)

```bash
# Descobrir candidatos (saída JSON)
python3 bin/pspec discover "Crie uma campanha de lançamento" --top-k 5

# Executar um ciclo completo com o perfil default
python3 bin/pspec run --task "Escreva um anúncio de conversão"
# -> {"ok": true, "selected": [...], "files_read": N, "components_ignored": N,
#     "closed": {"closed": true, "receipts_revoked": 1, ...}}

# Listar catálogo
python3 bin/pspec registry list
python3 bin/pspec registry list --type agent --category marketing

# Mostrar um componente
python3 bin/pspec registry show agent.marketing.copywriter

# Validar registry
python3 bin/pspec registry validate
```

### Comportamento da CLI

| Comando | Comportamento |
|---|---|
| `discover` | Descoberta determinística; saída JSON. |
| `run` | Ciclo completo; encerra o escopo ao final (`closed` no resultado). |
| `registry list/show/validate/build` | Operações de catálogo. |
| `info` | Status do runtime. |

O perfil de permissões da CLI é fixado por comando (`run` usa `builder`) e
`--grant` só restringe: só permissões dentro do teto do perfil são aceitas.
Permissões destrutivas (`shell:execute`, `secret:read`) não são concedíveis
pela CLI.

---

## 5. Garantias de Segurança

Estas garantias valem para **ambas** as portas (impostas pelo runtime, não pela
interface):

| # | Garantia | Mecanismo | Violação |
|---|---|---|---|
| 1 | Metadados obrigatórios | Parser + schema | Erro de validação |
| 2 | Nenhum componente sem registro | Registry obrigatório | `COMPONENT_NOT_FOUND` |
| 3 | Escopo de capacidade | `Execution` com escopo | `SCOPE_VIOLATION` |
| 4 | Permissão explícita | `HostPolicy` (sem wildcard) | `AUTHORITY_DENIED` |
| 5 | Recibo de descoberta vinculado | `discovery_receipt_token` | `RECEIPT_REQUIRED` / `RECEIPT_WRONG_RUNTIME` / `RECEIPT_WRONG_EXECUTION` |
| 6 | Seleção autoriza ativação | `selected` atualizado por `select` | `COMPONENT_NOT_SELECTED` (`not_in_discovery` quando nunca apresentado) |
| 7 | Contenção de caminhos | `safe_relpath`/`path_is_contained` | Recusa de `ValueError` |
| 8 | Atomicidade | Tempos de registro e índice | Falha `fail-closed` |
| 9 | Integridade do índice | Validação + digest | `DRIFT_DETECTED` |
| 10 | Ativação autoritativa | `activation_gate` | `ACTIVATION_WITHOUT_DISCOVERY` / `COMPONENT_NOT_SELECTED` |
| 11 | Contenção de corrida | Claims de receipt + lock | `RECEIPT_IN_USE` |
| 12 | Anti-misativação | ID match + componente descoberto | `COMPONENT_NOT_DISCOVERED` |
| 13 | Encerramento revoga | `Execution.close()` | Recusas pós-fechamento |

A proteção de caminhos contém caminhos **dentro do repositório**; ela não é
sandbox de sistema operacional (ver [LIMITATIONS](LIMITATIONS.md)).

### Recibo de descoberta/seleção

```json
{
  "v": 1,
  "kind": "discovery",
  "execution_id": "exec_xxxxxxxx",
  "runtime_id": "runtime_xxxxxxxx",
  "task_id": "task_xxxxxxxx",
  "candidate_ids": ["agent.marketing.copywriter"],
  "payload_sha256": "sha256...",
  "claims": [{"cid": "...", "nonce": "...", "at_ms": 0}],
  "exp_ms": 60000
}
```

Recibos são voláteis: cada um pertence a uma execução, têm validade curta
(60s) e não sobrevivem ao encerramento. São emitidos, verificados e revogados
pelo runtime.

---

## 6. Tratamento de Erros

| Código | Significado |
|---|---|
| `COMPONENT_NOT_FOUND` | ID não existe no registry |
| `SCOPE_VIOLATION` | Tentativa de cruzar limites de escopo |
| `AUTHORITY_DENIED` | Permissão não concedida pelo host |
| `RECEIPT_REQUIRED` | Recibo ausente |
| `RECEIPT_EXPIRED` | Recibo vencido |
| `RECEIPT_WRONG_RUNTIME` | Recibo de outro runtime |
| `RECEIPT_WRONG_EXECUTION` | Recibo de outra execução |
| `RECEIPT_IN_USE` | Recibo reivindicado por outra thread |
| `RECEIPT_REPLAYED` | Recibo reutilizado |
| `COMPONENT_NOT_DISCOVERED` | Componente não está nos candidatos descobertos |
| `COMPONENT_NOT_SELECTED` | Componente não está na lista branca de ativação |
| `EMPTY_SELECTION` | Nenhum candidato passou no limiar |
| `INVALID_ARGUMENTS` | Argumentos inválidos |
| `TOOL_NOT_AVAILABLE` | Ferramenta não disponível |
| `TOOL_PERMISSION_UNDECLARED` | Permissão não declarada |
| `TOOL_HANDLER_MISSING` | Handler não registrado |
| `EXECUTION_CLOSED` | A execução foi encerrada |

Saída de erro estruturada:

```json
{
  "error": {
    "code": "COMPONENT_NOT_SELECTED",
    "message": "...",
    "details": {"detail_code": "...", "presented_but_not_selected": ["..."]}
  },
  "warnings": []
}
```

---

## 7. Compatibilidade

Qualquer agente que suporte **Python** ou **shell** pode consumir a Lancheira.
Não há dependência de SDK, servidor ou protocolo de terceiros.

Para o contrato completo de operação, ver
[Personal_Setup_Manual_Arquitetura_e_Operacao.md](Personal_Setup_Manual_Arquitetura_e_Operacao.md).
