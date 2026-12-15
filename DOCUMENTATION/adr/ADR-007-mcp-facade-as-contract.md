# ADR-007 — Fachada MCP como contrato primário, independente de fornecedor

**Status:** substituída pelo [ADR-014](ADR-014-scope-simplification.md) · **Data:** 2025-12-05 · **Fase:** 1

> **Nota histórica (2026-12-14):** a fachada MCP e as ferramentas `ps_*` foram
> removidas do produto pelo ADR-014. Este documento é preservado como registro
> da decisão original; o contrato vigente descreve as portas de entrada
> biblioteca e CLI.

## Contexto

O contrato precisa ser compreensível por "qualquer agente compatível", sem
depender de Claude Code, Codex ou de um ambiente específico. Ao mesmo tempo, a
maior parte dos agentes hoje consome ferramentas via definições JSON (MCP,
_open function calling_).

## Decisão

O contrato tem três portas de entrada sobre a **mesma** API:

1. **Fachada MCP/JSON** (`CORE/personal_setup/mcp.py`) — 13 ferramentas
   `ps_*` com `input_schema`, manifest exportável, servidor stdio linha a linha;
2. **CLI** (`bin/pspec`) — para agentes com shell;
3. **Biblioteca Python** — para código e testes.

O documento normativo é `DOCUMENTATION/AGENT_CONTRACT.md`, escrito de forma
independente de transporte. A fachada é uma *implementação de referência* do
contrato, não o contrato em si.

A fachada adiciona uma camada própria de imposição: **activation receipts** — um
componente só pode ser ativado se apareceu numa resposta de descoberta/seleção na
mesma sessão. Isso impede que um modelo "invente" um id e ative direto.

## Consequências

**Positivas**

- Um host MCP pode expor as 13 ferramentas ao modelo sem escrever código: o
  modelo recebe definições de ferramenta, não o repositório.
- Um host não-MCP usa CLI ou a biblioteca; o comportamento é idêntico porque é a
  mesma implementação.
- Um agente de outra linguagem pode implementar só o documento — ele descreve
  formato de request/response, códigos de erro e fluxo.
- O contrato é pequeno (~20 KB de manifest), então cabe no orçamento de contexto
  de qualquer modelo razoável.

**Negativas**

- O manifesto é estático por processo: um componente que declara uma tool nova
  aparece em `ps_tools` apenas dentro de uma execução, não na fachada global
  (a fachada é o meta-contrato, não a lista de todas as tools do repositório).
  É deliberado: expor 300 tools ao modelo violaria o princípio central.
- Servidor stdio não implementa handshake MCP completo (ver `LIMITATIONS.md` §5).
- Duas camadas de validação (fachada e execução) significam duas mensagens
  possíveis para o mesmo erro. Ambas usam os mesmos `code`/`detail_code`.

## Alternativas rejeitadas

- **Só Python**: exclui agentes não-Python e hosts MCP.
- **Só CLI**: exige shell; muitos hosts de modelo não têm.
- **Integração específica com Claude Code/Codex**: violaria o requisito de
  independência e amarraria o projeto a um fornecedor.

## Referências

`CORE/personal_setup/mcp.py`, `DOCUMENTATION/AGENT_CONTRACT.md`,
`TESTS/test_mcp.py` (18 testes).
