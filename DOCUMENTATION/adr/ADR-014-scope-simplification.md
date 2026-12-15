# ADR-014 — Simplificação de escopo: biblioteca de capacidades, sem infraestrutura

**Status:** aceita · **Data:** 2026-12-14 · **Substitui:** ADR-007, ADR-013 (ciclo de vida de sessão) · **Refina:** ADR-006 · **Relacionada:** ADR-005, ADR-008, ADR-012

## Contexto

A Fase 1 entregou uma fundação técnica sólida (registry, descoberta, seleção,
carregamento seletivo, permissões, journal) mas também construiu — e documentou
como entregáveis — funcionalidades que não pertencem à finalidade do produto:
uma fachada MCP com servidor stdio, um ciclo de vida de sessões conversacionais,
obrigações de sandbox de sistema operacional para o hospedeiro, ambições de
coleta externa de journals e 14 componentes criados apenas para demonstrar a
infraestrutura.

A definição do produto foi reafirmada: **a Lancheira é uma biblioteca operacional
de capacidades para agentes de IA, mantida em um repositório GitHub.** Ela oferece
instruções, especializações, ferramentas, regras e outros recursos que o agente
usa conforme a tarefa. O agente já possui seu próprio ambiente de execução,
suas sessões, seu filesystem e suas capacidades operacionais — a Lancheira não
reconstrói nem administra nada disso.

## Decisão

1. **Lancheira é uma biblioteca de capacidades em um repositório.** O produto é o
   catálogo (agentes, skills, tools, workflows, rules) mais o runtime que o
   opera: registry, descoberta, seleção, resolução de dependências, carregamento
   seletivo, permissões internas e journal local. A unidade de trabalho é a
   **tarefa/escopo de execução**, não uma conversa.

2. **Sem servidor MCP.** A fachada MCP (`mcp.py`), o servidor stdio, o handshake,
   os manifestos e as ferramentas `ps_*` foram removidos, junto de testes,
   comandos de CLI e instruções de integração exclusivas do protocolo. Nenhum
   protocolo ou camada equivalente foi introduzido no lugar. As portas de
   entrada são a biblioteca Python e a CLI. O mecanismo de ferramentas do
   runtime (manifesto por componente, `call_tool`, validação de argumentos,
   handlers verificados) permanece — apenas sem a conotação MCP
   (`entrypoints.mcp` → `entrypoints.tools`).

3. **Sem sandbox de sistema operacional.** A Lancheira não implementa — nem
   exige do hospedeiro — sandbox de filesystem, containers, firejail, seccomp,
   VMs ou equivalentes. As proteções que existem são internas ao runtime:
   contenção de caminhos à raiz do repositório (`safe_relpath`),
   `path_is_contained`, escopo de execução e permissões. O que o agente faz
   fora do runtime com o próprio ambiente é responsabilidade do agente e do
   seu host, fora do escopo do produto.

4. **Sem gerenciamento de sessões conversacionais.** `session.close()`,
   `ps_end_session`, `ps_session_info`, revogação atrelada ao fim de uma
   conversa e timeouts de sessão foram removidos. O runtime de processo
   (`PersonalSetupRuntime`) é estado compartilhado (registry, permissões,
   journal, execuções); o que tem ciclo de vida é a **execução**:
   `execution.close()` revoga tudo que a execução detinha (componentes ativos,
   recibos) e a execução encerrada recusa qualquer operação.

5. **Sem coleta externa de journals.** O journal local (JSONL append-only, com
   redação de segredos e selo de integridade — ADR-005) permanece para
   depuração e rastreabilidade do runtime. Não haverá upload externo,
   armazenamento remoto, WORM, rotação/agregação dependentes de
   infraestrutura, nem qualquer obrigação operacional imposta ao hospedeiro.

6. **Responsabilidades operacionais do hospedeiro fora do escopo.** A
   documentação deixa de atribuir tarefas ao hospedeiro (rodar sandbox,
   coletar journals, operar servidores). A Lancheira descreve apenas o que ela
   própria faz e o que não faz.

7. **Prioridade da biblioteca real de agentes sobre componentes
   demonstrativos.** Os 14 componentes de demonstração foram removidos do
   registry. O catálogo inicial é composto pelos cinco agentes reais já
   definidos — **Copywriter** (`agent.marketing.copywriter`), **Software
   Engineer** (`agent.engineering.software-engineer`), **Designer**
   (`agent.design.designer`), **Hacker** (`agent.security.hacker`) e
   **Screenwriter/Roteirista** (`agent.entertainment.screenwriter`) — em status
   `beta`, sem dependências declaradas de componentes que ainda não existem.
   Skills, tools, workflows e rules serão construídos depois, a partir das
   necessidades reais dos agentes.

## Consequências

- A API pública encolhe: `open_runtime` (antes `open_session`), sem
  `McpFacade`, sem `close()` de sessão. `Execution.close()` é o encerramento
  autoritativo do escopo.
- O contrato de integração (`AGENT_CONTRACT.md`) passa a descrever duas portas
  (biblioteca e CLI) e o fluxo canônico termina em `execution.close()`.
- Os ADRs anteriores são preservados como histórico: ADR-007 é **substituído**
  por este; ADR-013 é **substituído em parte** (o ciclo de vida de sessão; o
  selo do journal permanece); ADR-006 é **refinado** (a "camada 2 — sandbox do
  hospedeiro" deixa de ser exigência).
- Os portões de aceitação (`bin/verify_phase1`) validam o escopo simplificado,
  incluindo a ausência dos mecanismos removidos.
- As proteções de segurança centrais permanecem (H1, H4, H5, H6, H7 e a
  revogação por execução): utilidade para a finalidade atual, não origem
  histórica, é o critério de retenção.
