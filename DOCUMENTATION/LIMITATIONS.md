# Limitações Conhecidas e Fronteiras Técnicas

Este documento existe para não haver ambiguidade sobre o que o Personal Setup
**realmente impõe** e o que depende do ambiente hospedeiro. Nenhuma limitação
abaixo é uma desculpa: cada uma indica a alternativa implementada e o que falta.

---

## 1. Isolamento lógico ≠ isolamento de sistema operacional

**Imposto pelo runtime** (testado em `TESTS/test_isolation.py`):

- uma operação que passa pela API da execução (`read`, `import_resource`,
  `call_tool`, `tool_manifest`, `activate`, `deactivate`) é recusada se o
  componente não estiver ativo;
- o manifesto de tools contém apenas tools de componentes ativos;
- ativação exige as permissões declaradas e registra receipts;
- toda recusa é escrita no `security.log.jsonl` com código e escopo;
- execução fechada rejeita qualquer operação.

**NÃO imposto:**

- um agente com acesso direto ao filesystem pode executar
  `cat SKILLS/engineering/ponytail-debugging.md` e obter instruções que não ativou.
  O runtime não tem como bloquear chamadas de sistema que não passam por ele;
- um agente com shell irrestrito tem capacidades que o runtime nunca concedeu;
- processos externos, outras sessões e ferramentas fora do runtime não são
  coordenados: o escopo é lógico e local ao processo.

**Alternativa viável implementada:** a fronteira de execução. Toda leitura e todo
uso de capacidade passa por `Execution`, que é o único objeto entregue ao agente
quando ele usa a fachada MCP/CLI. A garantia vale exatamente para o que cruza essa
fronteira.

**O que cabe ao hospedeiro** (documentado em ADR-006): executar o agente em uma
visão de filesystem que contenha apenas o runtime, o índice e os arquivos dos
componentes ativos. Com isso, a leitura direta de componentes não ativos falha
com `ENOENT` — o bloqueio passa a ser do SO, não do runtime. Esse sandbox não está
implementado neste repositório porque depende da plataforma do hospedeiro (Docker,
Firejail, seccomp, VM, montagem de overlay). O contrato descreve o requisito; a
escolha do mecanismo é do host.

---

## 2. Análise de tarefa é heurística

O classificador (`HeuristicTaskAnalyzer`) usa léxico bilíngue EN/PT e casamento
por prefixo. Consequências:

- tarefas muito ambíguas ("dá um jeito nisso") produzem poucos sinais;
- gírias e domínios novos não estão no léxico até serem adicionados;
- ele **não** entende intenção implícita como um LLM entenderia.

**Mitigação implementada:** o agente pode enviar requisitos explícitos
(`capabilities`, `categories`, `intents`, `keywords`), que são mesclados ao
resultado. O `TaskAnalyzer` é um protocolo: um analisador baseado em LLM pode ser
plugado sem tocar no núcleo.

**O que não foi feito (de propósito):** chamar um modelo na descoberta. Isso
tornaria a descoberta dependente de fornecedor, lenta e não determinística — o
oposto do objetivo.

---

## 3. Journal é local e não é transporte

- Um arquivo JSONL por processo (`RUNTIME/journal.jsonl`) e um de segurança.
- `fsync` a cada registro; sequência monotônica por processo.
- Múltiplos processos podem intercalar linhas (a ordem global não é garantida
  entre processos; a ordem por processo é).
- Não há rotação automática, agregação central, assinatura criptográfica ou
  envio para servidor. Para produção, o host deve coletar/rotacionar
  externamente.
- Redação de segredos é defesa em profundidade baseada em padrões comuns
  (`sk-…`, `AKIA…`, `ghp_…`, JWT, `password: …`). **Não é um vault.** Segredos
  não devem ser escritos em metadados nem em campos livres do journal.

---

## 4. Ferramentas precisam de handler registrado

Um componente pode declarar `entrypoints.mcp` sem que exista implementação. O
runtime **não finge** que a ferramenta funciona: `call_tool` retorna
`TOOL_HANDLER_MISSING`. Isso mantém a diferença entre "declarado" e "executável"
explícita.

- Handlers vivem em `RUNTIME/handlers.py` e rodam **no mesmo processo** do
  runtime. Não há isolamento de memória, CPU ou rede entre handler e runtime.
- Um handler que viola a intenção (ex.: lê o filesystem sem permissão) não é
  impedido pelo runtime. Revisão de código dos handlers é obrigatória.
- Handlers não recebem credenciais nem contexto de permissão; devem ser funções
  puras `input -> output`.

---

## 5. MCP: contrato e servidor, sem handshake completo

Implementado:

- manifesto das 13 operações no formato de tool definitions;
- servidor stdio linha a linha (`{"method": ..., "params": ...}` →
  `{"ok": ...}`);
- validação de parâmetros, receipts de ativação, respostas e erros JSON.

Não implementado nesta fase:

- handshake MCP completo (`initialize`, negociação de protocolo, capabilities);
- transporte SSE/WebSocket;
- recursos e prompts MCP (apenas tools).

Um host MCP real pode usar a fachada como *backend* de ferramentas; o adaptador de
transporte fica com o host. Isso não bloqueia a Fase 1, mas é trabalho de
integração da Fase 2.

---

## 5.1 Estado de execução entre chamadas

A execução (escopo, componentes ativos, receipts, contadores) vive no processo do
runtime. Consequência real:

- `bin/pspec mcp --stdio` mantém estado enquanto o processo vive (recomendado
  para hosts que falam linha a linha);
- `bin/pspec run` faz o ciclo completo em um comando e fecha a execução ao final;
- invocações separadas de `bin/pspec` **não compartilham** `execution_id`.

Saídas documentadas no contrato: manter um processo stdio de longa duração, usar
a biblioteca em um processo só, ou optar explicitamente pela renúncia de receipts
via `PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` (registrada no journal).
A renúncia não é recomendada porque remove a garantia "descoberta antes do uso".
Persistir escopos em disco não foi implementado: exigiria serializar estado de
execução e traria risco de escopo revivido, o que é pior que a limitação.

---

## 6. Desempenho e escala

- Descoberta é O(n) sobre metadados em memória. Com 1000+ registros o teste
  garante < 5 s; na prática é dezenas de milissegundos. Não há índice invertido
  nem busca vetorial — não é necessário nesta escala.
- O índice completo é carregado em memória a cada sessão. Para dezenas de
  milhares de componentes seria preciso paginação/lazy loading (Fase 2+).
- `registry.validate()` faz hash de todos os arquivos. É barato para centenas de
  arquivos, mas é O(files) — por isso roda na abertura da sessão, não em cada
  operação.

---

## 7. Idioma

- Metadados, código e documentação em inglês; o manual principal e este
  documento em português.
- O léxico de descoberta cobre EN e PT. Novos idiomas exigem extensão do léxico
  em `CORE/personal_setup/task.py` (ou um `TaskAnalyzer` próprio).
- Acentos são preservados (`anúncio`, `código`); o casamento normaliza para
  minúsculas mas **não** remove diacríticos. Tarefas sem acento casam pelas
  variantes sem acento já presentes no léxico.

---

## 8. O que não é Fase 1

Deliberadamente fora do escopo, para não antecipar Fase 2/3:

- orquestração sofisticada de equipes de agentes;
- execução automática de workflows (workflows são advisory);
- memória de longo prazo ou aprendizado a partir de execuções;
- marketplace, interface gráfica, serviço hospedado;
- integrações prontas com Claude Code, Codex, Cursor ou qualquer IDE;
- assinatura/verificação criptográfica de componentes;
- multi-tenant e quotas.

O que é estrutural está pronto para receber essas camadas: tipos de componente
são dados, o registry é extensível, o contrato é vendor-neutral e o journal tem
formato estável.

---

## 9. Resumo: imposto × dependente do host

| Propriedade | Runtime impõe | Depende do host |
|---|---|---|
| Não entregar instruções de componente inativo | ✅ via API | ❌ se o agente lê o FS direto |
| Não ativar sem permissão | ✅ | — |
| Não ativar sem descoberta (MCP) | ✅ receipts | — |
| Resolver dependências | ✅ | — |
| Não carregar categoria inteira | ✅ (não existe API) | ❌ se o agente usa `cat`/`grep` |
| Registrar recusas | ✅ | — |
| Isolamento de FS/memória/rede | ❌ | ✅ sandbox do host |
| Proteção de credenciais | parcial (redação) | ✅ gestão de segredos |
| Concorrência entre processos | ❌ | ✅ orquestração do host |
