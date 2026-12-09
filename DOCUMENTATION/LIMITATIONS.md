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

Dentro dela, três garantias são **impostas no próprio `Execution`**, e portanto
valem igualmente para a biblioteca, a CLI e o MCP (não dependem de a camada de
cima lembrar de checar):

- ativação só de componente **selecionado** naquela execução
  (`COMPONENT_NOT_SELECTED` / `ACTIVATION_WITHOUT_DISCOVERY`);
- leitura e uso só de componente **ativo** (`COMPONENT_NOT_ACTIVE`);
- caminho de componente sempre **contido na raiz** do repositório
  (`PATH_ESCAPES_ROOT`), mesmo que o índice seja adulterado.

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

- manifesto das 15 operações no formato de tool definitions (inclui
  `ps_session_info` e `ps_end_session`);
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

Saída suportada: manter um processo stdio de longa duração (`bin/pspec mcp
--stdio`) ou usar a biblioteca em um processo só.

**Não existe renúncia.** Revisões anteriores documentavam
`PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` como escotilha de escape para
hosts que nascem por chamada. Era um defeito de segurança disfarçado de opção:
desligava a verificação de recibos por completo. Foi removida (ADR-009). Um host
que insiste em um processo por chamada simplesmente não consegue ativar o que não
descobriu ali — isso é a garantia operando.

Persistir escopos em disco não foi implementado: exigiria serializar estado de
execução e traria risco de escopo revivido, o que é pior que a limitação.

**Encerramento agora é um ato do host, não do coletor de lixo.**
`session.close()` (ou `ps_end_session` no MCP) fecha todas as execuções, revoga
todos os recibos de descoberta, grava `session.closed` e sela os dois journals
com um digest encadeado. Depois disso toda operação — inclusive abrir nova
execução — é recusada com `SESSION_CLOSED`; só `ps_session_info` responde, para
que o agente possa ver *por quê*.

O que continua **não** garantido:

- o encerramento depende de o host chamá-lo; um host que mantém o processo vivo
  e nunca fecha mantém a autoridade aberta. O runtime não tem relógio de
  inatividade nem timeout de sessão (seria política do host);
- o digest do journal detecta adulteração **se** alguém guardou o valor selado.
  Um atacante que reescreva o arquivo inteiro *e* o selo não é detectado por
  comparação local — isso exige assinatura/WORM ou coleta externa.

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

## 9. Limites do modelo de autoridade (após a remediação)

A auditoria independente apontou três falhas, todas corrigidas e cobertas por
`TESTS/test_security_adversarial.py`. O que segue **não** está corrigido, porque
não é corrigível nesta camada. Cada linha declara o significado, o risco e quem
precisa resolver.

### 9.1 O runtime não protege o host contra si mesmo

**Significado.** `HostPolicy` é criada pelo host. Se o host criar
`HostPolicy.from_profile("operator", extra_authority=["secret:read"])` e entregar
ao agente, o agente tem `secret:read`. O runtime não tem base para dizer não.

**Risco.** Um host mal configurado contorna toda a hierarquia. O sintoma será
um `authority.granted` no journal e um teto largo em `ps_describe` — visível,
mas não impedido.

**Quem resolve.** O host. O runtime oferece os meios de auditoria (fingerprint,
journal de concessões, teto exposto); a decisão de confiar é dele.

### 9.2 A autoridade é do processo, não do usuário final

**Significado.** Uma sessão `PersonalSetupSession` tem uma política. Dois
agentes falando com a mesma sessão compartilham teto. Não há identidade por
agente/cliente na Fase 1 — `CallerIdentity` é informativo e não autenticado
(`session.caller.extra` é livre).

**Risco.** Em um host que multiplexa vários agentes numa sessão, um agente pode
herdar permissões concedidas para outro. Um agente também pode *afirmar* ser
outro preenchendo `CallerIdentity`; nada valida.

**Quem resolve.** O host: uma sessão por agente, ou uma camada de identidade
(Fase 2+). O journal permite correlacionar, mas não impede.

### 9.2.1 Código in-process pode mutar objetos de imposição

**Significado.** `execution.permissions`, `execution.permission_ceiling`,
`session.policy` e `session.receipts` são objetos Python vivos. Código que roda
no mesmo interpretador pode chamar `execution.permissions.add("shell:execute")`,
substituir `execution.permissions` por outro `PermissionSet`, ou editar o
registro do ledger. Nada disso passa por uma decisão de segurança.

**Risco.** Nenhum **pela superfície do agente**: o MCP devolve apenas JSON,
verificado por `TestMcpSurfaceIsDataOnly`, que percorre ciclo completo,
`ps_describe` e mensagens de erro e falha se um objeto de runtime escapar. Um
agente que só recebe JSON não tem referência ao objeto para mutar. O risco
existe para código de host que importe e manipule o runtime diretamente — e
para esse código não há fronteira, porque ele *é* o host.

**Quem resolve.** O host: não executar código não confiável no processo do
runtime. Um sandbox de processo por agente (Fase 2+) tornaria isso estrutural.

### 9.2.2 O payload de descoberta é memória do processo

**Significado.** Cada recibo pendente carrega uma cópia dos candidatos que a
descoberta apresentou (id, tipo, categoria, score, reasons). É o que garante que
a seleção use os dados originais (ADR-010). O payload é descartado quando o
recibo é consumido, expira ou a execução fecha.

**Risco.** Memória proporcional a "recibos pendentes × candidatos por
descoberta". Na escala da Fase 1 (dezenas de componentes, uma descoberta por
execução) é irrelevante. Um host que dispare milhares de descobertas sem nunca
selecionar acumularia payloads até o TTL de 900 s expirá-los.

**Quem resolve.** O host, não disparando descobertas que não vai usar; ou a
Fase 2, com um teto de recibos pendentes por sessão. Não é um limite de
segurança — o payload é cópia e não é acessível ao agente.

### 9.2.3 A garantia de uso único é por processo

**Significado.** O `ReceiptLedger` usa um `threading.Lock`: o claim de um recibo
(verificar e marcar na mesma seção crítica) é atômico **entre threads do mesmo
processo**. É o que impede duas seleções de um mesmo recibo, inclusive sob
concorrência — reproduzido e fechado (§ do relatório, achado A).

**Risco.** Não há coordenação entre *processos*. Dois processos que
compartilhassem um ledger não existem hoje (o ledger é por sessão, em memória,
§9.3), mas um host que viesse a compartilhar recibos entre processos precisaria
fornecer a atomicidade no nível dele. A garantia é: *dentro de um processo, uma
descoberta sustenta no máximo uma seleção bem-sucedida*.

**Quem resolve.** Nada a fazer na Fase 1. Um host multi-processo usa um processo
daemon (`mcp --stdio`, §5.1).

### 9.3 Recibos vivem em memória e não sobrevivem ao processo

**Significado.** O `ReceiptLedger` é por sessão, em memória. É uma decisão de
projeto (ADR-009): persistir recibos os tornaria reutilizáveis entre processos,
que é justamente o furo fechado.

**Risco.** Nenhum de segurança. O custo é operacional: um host por processo não
consegue ativar. Documentado em §5.1.

**Quem resolve.** O host, escolhendo `mcp --stdio` como daemon.

### 9.4 Um agente com shell/FS próprio não é contido

**Significado.** Este é o §1 aplicado a permissões: se o processo do agente tem
`shell:execute` do sistema operacional — não a permissão do runtime, o shell de
verdade — ele pode `cat` qualquer componente, ignorando descoberta, seleção e
recibos.

**Risco.** Todo o modelo é sobre a **superfície do runtime**. Não é sandbox.

**Quem resolve.** Sandbox do host (contêiner, seccomp, montagem restrita). Ver
§1 para o detalhamento de isolamento lógico × de SO.

### 9.5 Mudar status exige rebuild do índice

**Significado.** A disponibilidade é lida do índice, e `call_tool` revalida a
cada invocação — por isso "desabilitado depois de ativado" é pego (testado em
`test_disabling_after_activation_stops_tool_invocation`, que faz rebuild e
confirma `COMPONENT_DISABLED`). Mas editar o arquivo **sem** rebuild é pego
antes: o hash diverge e a sessão falha fechada com `REGISTRY_ERROR` já na
abertura (verificado). O código será `REGISTRY_ERROR`, não `COMPONENT_DISABLED`.

**Risco.** Nenhum de segurança (falha fechada nos dois caminhos). O risco é
operacional: automação que trate `REGISTRY_ERROR` como transitório vai
re-tentar em vez de rodar `registry build`.

**Quem resolve.** Operação: `bin/pspec registry build` faz parte de mudar
status — o índice versionado é a fonte de verdade (ADR-002). Fase 2+: invalidar
por watcher, se isso vier a doer.

### 9.6 Não há revogação de sessão em andamento

**Significado.** `session.grant()` adiciona; não existe `session.revoke()`, e
fechar a execução não reduz a autoridade da sessão.

**Risco.** Uma concessão feita para uma tarefa continua valendo para execuções
seguintes naquela sessão. O teto não volta a encolher sozinho.

**Quem resolve.** O host, criando uma nova sessão para escopo menor. Revogação
com estado por execução é Fase 2+; o requisito desta fase era impedir que o
*agente* criasse autoridade, não implementar ciclo de vida completo.

### 9.7 A CLI é um host de confiança local

**Significado.** `bin/pspec` constrói uma política com teto `operator` e permite
`--grant` para o que é `grantable` (permissões fora do `default`).

**Risco.** Quem executa a CLI já tem shell local; a CLI não é uma fronteira de
segurança contra o usuário que a invoca. É uma superfície consistente, não um
sandbox.

**Quem resolve.** Nada a resolver: é o modelo correto para uma ferramenta local.
Documentado para que ninguém trate `--grant` como controle de acesso.

---

## 10. Resumo: imposto × dependente do host

| Propriedade | Runtime impõe | Depende do host |
|---|---|---|
| Não entregar instruções de componente inativo | ✅ via API | ❌ se o agente lê o FS direto |
| Não ativar sem permissão | ✅ | — |
| Não **conceder** permissão a si mesmo | ✅ (policy ∩ authority) | host define o teto |
| Não ativar sem descoberta | ✅ recibos verificáveis (MCP + biblioteca) | — |
| Recibo não reutilizável entre execuções/sessões | ✅ (escopo + consumo único) | — |
| Seleção usa metadados da descoberta, não do agente | ✅ (payload no ledger) | — |
| Componente indisponível (disabled/deprecated) | ✅ select/resolve/plan/load/execute | status correto no índice |
| Isolar agentes distintos entre si | ❌ | ✅ sessão por agente |
| Resolver dependências | ✅ | — |
| Não carregar categoria inteira | ✅ (não existe API) | ❌ se o agente usa `cat`/`grep` |
| Registrar recusas | ✅ | — |
| Isolamento de FS/memória/rede | ❌ | ✅ sandbox do host |
| Proteção de credenciais | parcial (redação) | ✅ gestão de segredos |
| Concorrência entre processos | ❌ | ✅ orquestração do host |
