# Limitações Conhecidas e Fronteiras Técnicas

Este documento existe para não haver ambiguidade sobre o que o Personal Setup
**realmente impõe** e o que está fora do seu escopo. Nenhuma limitação abaixo é
uma desculpa: cada uma indica a alternativa implementada e o que falta.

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

- um agente com acesso direto ao filesystem pode ler arquivos de componentes
  que não ativou. O runtime não tem como bloquear chamadas de sistema que não
  passam por ele;
- um agente com shell irrestrito tem capacidades que o runtime nunca concedeu;
- processos externos e ferramentas fora do runtime não são coordenados: o
  escopo é lógico e local ao processo.

**Alternativa viável implementada:** a fronteira de execução. Toda leitura e
todo uso de capacidade passa por `Execution`, o único objeto entregue ao agente
pela porta da biblioteca. A garantia vale exatamente para o que cruza essa
fronteira.

Dentro dela, três garantias são **impostas no próprio `Execution`**, e portanto
valem igualmente para a biblioteca e a CLI (não dependem de a camada de cima
lembrar de checar):

- ativação só de componente **selecionado** naquela execução
  (`COMPONENT_NOT_SELECTED` / `ACTIVATION_WITHOUT_DISCOVERY`);
- leitura e uso só de componente **ativo** (`COMPONENT_NOT_ACTIVE`);
- caminho de componente sempre **contido na raiz** do repositório
  (`PATH_ESCAPES_ROOT`), mesmo que o índice seja adulterado.

**O que está fora do escopo do produto** (ADR-014): a Lancheira não implementa
nem exige sandbox de filesystem, containers, firejail, seccomp, VM ou
equivalente — para o próprio runtime ou para o ambiente do agente. O agente e o
seu host são responsáveis pelo próprio ambiente de execução. A contenção de
caminhos (`safe_relpath`, `path_is_contained`) protege o runtime de si mesmo
contra índices adulterados; ela não confina o processo.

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

- Um arquivo JSONL por processo (`.runtime/journal.jsonl`) e um de segurança
  (`.runtime/security.log.jsonl`), gerados em execução e não versionados.
- `fsync` a cada registro; sequência monotônica por processo.
- Múltiplos processos podem intercalar linhas (a ordem global não é garantida
  entre processos; a ordem por processo é).
- Não há rotação automática, agregação central, assinatura criptográfica ou
  envio para servidor — **e não haverá**: o journal local existe para depuração
  e rastreabilidade do runtime (ADR-014). Coleta externa, WORM e rotação
  dependente de infraestrutura estão fora do escopo do produto.
- Redação de segredos é defesa em profundidade baseada em padrões comuns
  (`sk-…`, `AKIA…`, `ghp_…`, JWT, `password: …`). **Não é um vault.** Segredos
  não devem ser escritos em metadados nem em campos livres do journal.

---

## 4. Ferramentas precisam de handler registrado

Um componente pode declarar `entrypoints.tools` sem que exista implementação. O
runtime **não finge** que a ferramenta funciona: `call_tool` retorna
`TOOL_HANDLER_MISSING`. Isso mantém a diferença entre "declarado" e "executável"
explícita.

- Handlers são registrados em tempo de execução com
  `register_tool_handler(name, handler)` e rodam **no mesmo processo** do
  runtime. Não há isolamento de memória, CPU ou rede entre handler e runtime.
- Um handler que viola a intenção (ex.: lê o filesystem sem permissão) não é
  impedido pelo runtime. Revisão de código dos handlers é obrigatória.
- Handlers não recebem credenciais nem contexto de permissão; devem ser funções
  puras `input -> output`.

---

## 5. Estado de execução entre chamadas

A execução (escopo, componentes ativos, receipts, contadores) vive no processo
do runtime. Consequência real:

- `bin/pspec run` faz o ciclo completo em um comando e fecha a execução ao final;
- invocações separadas de `bin/pspec` **não compartilham** `execution_id`;
- a biblioteca em um processo de longa duração mantém estado entre execuções.

Saída suportada: usar a biblioteca em um processo só (o caso normal de um
agente) ou aceitar que cada comando da CLI é um ciclo independente.

**Não existe renúncia.** Revisões anteriores documentavam
`PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` como escotilha de escape para
hosts que nascem por chamada. Era um defeito de segurança disfarçado de opção:
desligava a verificação de recibos por completo. Foi removida (ADR-009). Um host
que insiste em um processo por chamada simplesmente não consegue ativar o que não
descobriu ali — isso é a garantia operando.

Persistir escopos em disco não foi implementado: exigiria serializar estado de
execução e traria risco de escopo revivido, o que é pior que a limitação.

**O encerramento é um ato do host, não do coletor de lixo.**
`execution.close(reason)` descarrega os componentes, revoga todos os recibos de
descoberta da execução e grava `execution.closed`. Depois disso toda operação
naquela execução é recusada com `EXECUTION_CLOSED`. Outras execuções do mesmo
runtime não são afetadas.

O que continua **não** garantido:

- o encerramento depende de o host chamá-lo; um processo que mantém uma execução
  aberta e nunca fecha mantém o escopo aberto. O runtime não tem relógio de
  inatividade nem timeout (seria política do host);
- o digest do journal detecta adulteração **se** alguém guardou o valor selado.
  Um atacante que reescreva o arquivo inteiro *e* o selo não é detectado por
  comparação local — isso exige assinatura/WORM ou coleta externa, ambas fora do
  escopo do produto (ADR-014).

---

## 6. Desempenho e escala

- Descoberta é O(n) sobre metadados em memória. Com 1000+ registros o teste
  garante < 5 s; na prática é dezenas de milissegundos. Não há índice invertido
  nem busca vetorial — não é necessário nesta escala.
- O índice completo é carregado em memória a cada runtime. Para dezenas de
  milhares de componentes seria preciso paginação/lazy loading (futuro).
- `registry.validate()` faz hash de todos os arquivos. É barato para centenas de
  arquivos, mas é O(files) — por isso roda na abertura do runtime, não em cada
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

## 8. O que é deliberadamente não-feito

Fora do escopo do produto (ADR-014), sem previsão:

- servidor MCP ou qualquer protocolo/serviço equivalente;
- sandbox de sistema operacional (filesystem, processos, rede);
- gerenciamento de sessões conversacionais (conversas, timeouts, memória de
  diálogo);
- coleta, upload, agregação ou armazenamento externo de journals;
- obrigações operacionais impostas ao hospedeiro.

Também fora do escopo desta fase, para não antecipar decisões futuras:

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
um `authority.granted` no journal e um teto largo em `runtime.authority` —
visível, mas não impedido.

**Quem resolve.** O host. O runtime oferece os meios de auditoria (fingerprint,
journal de concessões, teto exposto); a decisão de confiar é dele.

### 9.2 A autoridade é do processo, não do usuário final

**Significado.** Um runtime `PersonalSetupRuntime` tem uma política. Dois
agentes falando com o mesmo runtime compartilham teto. Não há identidade por
agente/cliente — `CallerIdentity` é informativo e não autenticado
(`runtime.caller.extra` é livre).

**Risco.** Em um host que multiplexa vários agentes num runtime, um agente pode
herdar permissões concedidas para outro. Um agente também pode *afirmar* ser
outro preenchendo `CallerIdentity`; nada valida.

**Quem resolve.** O host: um runtime por agente, ou uma camada de identidade
futura. O journal permite correlacionar, mas não impede.

### 9.2.1 Código in-process pode mutar objetos de imposição

**Significado.** `execution.permissions`, `execution.permission_ceiling`,
`runtime.policy` e `runtime.receipts` são objetos Python vivos. Código que roda
no mesmo interpretador pode chamar `execution.permissions.add("shell:execute")`,
substituir `execution.permissions` por outro `PermissionSet`, ou editar o
registro do ledger. Nada disso passa por uma decisão de segurança.

**Risco.** Nenhum **pela superfície do agente**: a CLI devolve apenas JSON,
verificado pela paridade de superfície (`TESTS/test_security_adversarial.py`).
Um agente que só recebe JSON não tem referência ao objeto para mutar. O risco
existe para código de host que importe e manipule o runtime diretamente — e
para esse código não há fronteira, porque ele *é* o host.

**Quem resolve.** O host: não executar código não confiável no processo do
runtime.

### 9.2.2 O payload de descoberta é memória do processo

**Significado.** Cada recibo pendente carrega uma cópia dos candidatos que a
descoberta apresentou (id, tipo, categoria, score, reasons). É o que garante que
a seleção use os dados originais (ADR-010). O payload é descartado quando o
recibo é consumido, expira ou a execução fecha.

**Risco.** Memória proporcional a "recibos pendentes × candidatos por
descoberta". Na escala atual (dezenas de componentes, uma descoberta por
execução) é irrelevante. Um host que dispare milhares de descobertas sem nunca
selecionar acumularia payloads até o TTL de 900 s expirá-los.

**Quem resolve.** O host, não disparando descobertas que não vai usar; ou um
teto de recibos pendentes por runtime, futuramente. Não é um limite de
segurança — o payload é cópia e não é acessível ao agente.

### 9.2.3 A garantia de uso único é por processo

**Significado.** O `ReceiptLedger` usa um `threading.Lock`: o claim de um recibo
(verificar e marcar na mesma seção crítica) é atômico **entre threads do mesmo
processo**. É o que impede duas seleções de um mesmo recibo, inclusive sob
concorrência — reproduzido e fechado (achado A do relatório de segurança).

**Risco.** Não há coordenação entre *processos*. Dois processos que
compartilhassem um ledger não existem hoje (o ledger é por runtime, em memória,
§9.3), mas um host que viesse a compartilhar recibos entre processos precisaria
fornecer a atomicidade no nível dele. A garantia é: *dentro de um processo, uma
descoberta sustenta no máximo uma seleção bem-sucedida*.

**Quem resolve.** Nada a fazer agora. Um host multi-processo usa um processo de
longa duração (§5).

### 9.3 Recibos vivem em memória e não sobrevivem ao processo

**Significado.** O `ReceiptLedger` é por runtime, em memória. É uma decisão de
projeto (ADR-009): persistir recibos os tornaria reutilizáveis entre processos,
que é justamente o furo fechado.

**Risco.** Nenhum de segurança. O custo é operacional: um processo por chamada
não consegue ativar. Documentado em §5.

**Quem resolve.** O host, usando a biblioteca em um processo de longa duração.

### 9.4 Um agente com shell/FS próprio não é contido

**Significado.** Este é o §1 aplicado a permissões: se o processo do agente tem
`shell:execute` do sistema operacional — não a permissão do runtime, o shell de
verdade — ele pode `cat` qualquer componente, ignorando descoberta, seleção e
recibos.

**Risco.** Todo o modelo é sobre a **superfície do runtime**. Não é sandbox.

**Quem resolve.** Ninguém, dentro do produto: sandbox do sistema operacional é
explicitamente fora de escopo (ADR-014). Quem precisa desse confinamento o
constrói no próprio ambiente do agente.

### 9.5 Mudar status exige rebuild do índice

**Significado.** A disponibilidade é lida do índice, e `call_tool` revalida a
cada invocação — por isso "desabilitado depois de ativado" é pego (testado em
`TESTS/test_security_adversarial.py`, que faz rebuild e confirma
`COMPONENT_DISABLED`). Mas editar o arquivo **sem** rebuild é pego antes: o hash
diverge e o runtime falha fechado com `REGISTRY_ERROR` já na abertura
(verificado). O código será `REGISTRY_ERROR`, não `COMPONENT_DISABLED`.

**Risco.** Nenhum de segurança (falha fechada nos dois caminhos). O risco é
operacional: automação que trate `REGISTRY_ERROR` como transitório vai
re-tentar em vez de rodar `registry build`.

**Quem resolve.** Operação: `bin/pspec registry build` faz parte de mudar
status — o índice versionado é a fonte de verdade (ADR-002). Futuro: invalidar
por watcher, se isso vier a doer.

### 9.6 Não há revogação de concessões em andamento

**Significado.** `runtime.grant()` adiciona; não existe `runtime.revoke()`, e
fechar uma execução não reduz a autoridade do runtime.

**Risco.** Uma concessão feita para uma tarefa continua valendo para execuções
seguintes naquele runtime. O teto não volta a encolher sozinho.

**Quem resolve.** O host, criando um novo runtime para escopo menor. Revogação
de concessão por execução é melhoria futura; o requisito desta fase era impedir
que o *agente* criasse autoridade, não implementar ciclo de vida completo de
concessões.

### 9.7 A CLI é um host de confiança local

**Significado.** `bin/pspec` constrói uma política com teto `builder` e permite
`--grant` para o que é `grantable` (permissões fora do `default`, dentro do
teto, sem domínios sensíveis).

**Risco.** Quem executa a CLI já tem shell local; a CLI não é uma fronteira de
segurança contra o usuário que a invoca. É uma superfície consistente, não um
sandbox.

**Quem resolve.** Nada a resolver: é o modelo correto para uma ferramenta local.
Documentado para que ninguém trate `--grant` como controle de acesso.

---

## 10. Resumo: imposto × dependente do host

"Host" nesta tabela é o processo integrador (quem abre o runtime e decide a
política), não uma infraestrutura externa. A Lancheira não exige sandbox,
coleta de logs nem qualquer administração de ambiente — o que está fora do
runtime está fora do escopo do produto (ADR-014), sem obrigação de ser
construído.

| Propriedade | Runtime impõe | Fora do runtime |
|---|---|---|
| Não entregar instruções de componente inativo | ✅ via API | ❌ se o agente lê o FS direto |
| Não ativar sem permissão | ✅ | — |
| Não **conceder** permissão a si mesmo | ✅ (policy ∩ authority) | host define o teto |
| Não ativar sem descoberta | ✅ recibos verificáveis | — |
| Recibo não reutilizável entre execuções | ✅ (escopo + consumo único) | — |
| Seleção usa metadados da descoberta, não do agente | ✅ (payload no ledger) | — |
| Componente indisponível (disabled/deprecated) | ✅ select/resolve/plan/load/execute | status correto no índice |
| Isolar agentes distintos entre si | ❌ | um runtime por agente |
| Resolver dependências | ✅ | — |
| Não carregar categoria inteira | ✅ (não existe API) | ❌ se o agente usa `cat`/`grep` |
| Registrar recusas | ✅ | — |
| Isolamento de FS/memória/rede | ❌ | fora do escopo (ADR-014) |
| Proteção de credenciais | parcial (redação) | ✅ gestão de segredos |
| Concorrência entre processos | ❌ | ✅ orquestração do host |
