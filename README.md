# Lancheira — Personal Setup

Biblioteca operacional modular de capacidades para agentes de IA.

**Tudo disponível, nada ativado desnecessariamente.**

Agentes, skills, ferramentas, workflows e regras coexistem no repositório. Cada
execução descobre o que precisa por metadados, seleciona com justificativa,
resolve dependências e carrega **apenas** os arquivos selecionados — dentro de um
escopo com permissões e auditoria.

```text
14 componentes disponíveis  →  4 carregados  →  0 de engenharia para uma campanha de marketing
268 testes automatizados    →  5 cenários de demonstração aprovados
```

## Comece aqui

| Quero… | Leia |
|---|---|
| Entender a arquitetura | [Manual de Arquitetura e Operação](DOCUMENTATION/Personal_Setup_Manual_Arquitetura_e_Operacao.md) |
| Integrar meu agente | [Agent Integration Contract](DOCUMENTATION/AGENT_CONTRACT.md) |
| Criar um componente | [Padrão de Metadados](DOCUMENTATION/METADATA_STANDARD.md) e §10 do manual |
| Saber o que não é garantido | [Limitações](DOCUMENTATION/LIMITATIONS.md) |
| Entender as decisões | [ADRs](DOCUMENTATION/adr/README.md) |
| Ver o resultado da Fase 1 | [Relatório da Fase 1](DOCUMENTATION/reports/PHASE1_REPORT.md) |

## Uso rápido

```bash
# verificar todos os critérios de conclusão da Fase 1 em um comando
python3 bin/verify_phase1

# descobrir capacidades para uma tarefa (nenhuma instrução é carregada)
./bin/pspec discover "Desenvolva uma campanha de anúncios para um produto digital."

# executar o ciclo completo em um escopo auditado
./bin/pspec run --task "Analise e corrija um erro de código no pagamento."

# rodar os cinco cenários de demonstração
./bin/pspec demo all

# validar o catálogo
./bin/pspec registry validate

# testes
python3 -m unittest discover -s TESTS -v
```

Python:

```python
import sys
sys.path.insert(0, "CORE")
from personal_setup import open_session

session = open_session(".")
execution = session.start_execution("Desenvolva uma campanha de anúncios.")
found = execution.discover()
selection = execution.select(found.candidates)
execution.activate([s["id"] for s in selection.selected])
print(execution.read(selection.selected[0]["id"])["content"])
execution.close()
```

## Estrutura

```
CORE/       runtime (Python 3.11, zero dependências)
AGENTS/     agentes            SKILLS/      skills
TOOLS/      ferramentas        WORKFLOWS/   workflows (advisory)
RULES/      regras             REGISTRY/    índice + schema
RUNTIME/    handlers de tools + artefatos de execução
TESTS/      suíte automatizada
DOCUMENTATION/  manual, contrato, padrão, limitações, ADRs, relatório
bin/pspec   CLI
```

## Princípios

1. **Metadados antes de instruções.** Descoberta nunca lê conteúdo de componente.
2. **Disponibilidade não é ativação.** Estar no repositório não autoriza uso.
3. **Dependências são declaradas, não inferidas.** Obrigatório resolve; opcional
   só com justificativa explícita.
4. **Escopo é imposição, não instrução.** O que passa pela fronteira do runtime
   passa por permissão e deixa rastro.
5. **Sem harness.** Não há pipeline obrigatório; a biblioteca oferece capacidades,
   o agente conduz a tarefa.

## Estado

Fase 1 (fundação e mecanismos centrais) concluída e verificada. O que ainda
depende do ambiente hospedeiro (sandbox de filesystem, coleta de journal,
handshake MCP completo) está documentado em
[Limitações](DOCUMENTATION/LIMITATIONS.md).
