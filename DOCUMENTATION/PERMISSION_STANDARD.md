# Padrão de Permissões

> Este documento descreve o modelo de autoridade **depois** da remediação de
> segurança (auditoria independente, achado 1) e do endurecimento H1–H7. Ele
> substitui qualquer descrição anterior em que permissões eram somadas a um
> perfil. Ver ADR-008, ADR-012 e ADR-014. (O ciclo de vida de sessões do
> ADR-013 foi removido; a revogação agora é por **execução**.)

## 1. O princípio

> **O host é a autoridade. O agente nunca concede permissão a si mesmo.**

Permissões existem para responder uma única pergunta: *o que este processo
executando este componente tem direito de tocar?* A resposta é decidida por
quem criou o runtime (o host), não por quem envia a tarefa.

> **O que é "host" aqui:** o processo integrador — quem chama `open_runtime`
> (o próprio agente, ou o código que o acompanha). `HostPolicy` é o mecanismo
> **interno** de autoridade da execução: ela existe para que o agente não
> conceda permissões a si mesmo. Nada disso exige infraestrutura externa: a
> Lancheira **não** pede sandbox de sistema operacional, isolamento externo,
> coleta de logs, armazenamento remoto nem administração do ambiente que
> executa o agente (ADR-014).

Três consequências diretas:

1. **Perfil é teto, não sugestão.** `profile="builder"` significa "no máximo o
   que o builder alcança", não "o builder e mais o que eu pedir".
2. **Lista de permissões é pedido, não concessão.** Pedir algo fora do teto é
   recusado com erro; nada é concedido parcialmente.
3. **Autoridade só entra por um caminho:** o host chamando `runtime.grant(...)`.

## 2. A hierarquia

```
HostPolicy.authority        (o que o host delegou — o teto absoluto)
   └── profile             (conjunto nomeado; a execução recebe profile ∩ authority)
        └── execution.permissions  (o pedido do agente ∩ teto; só estreita)
             └── componente       (declara grants/requires; ativação exige ambos)
```

Cada seta só pode **diminuir** autoridade. `profile ∩ authority` é calculado
por `HostPolicy.ceiling_for()`. O pedido do agente é comparado ao teto com
subsunção (`permissions.contains_all`): `filesystem:read` cabe em
`filesystem:*`, mas `filesystem:*` não cabe em `filesystem:read` e `*` não cabe
em nada além de `*`.

## 3. Perfis

Perfis são listas **concretas** (sem `*`, sem `dominio:*`); a invariante é
verificada na importação do módulo (`_assert_profiles_are_wellformed`) e uma
violação impede o runtime de subir.

| Perfil | Conteúdo | Uso pretendido |
|---|---|---|
| `readonly` | `component:read`, `execution:manage`, `task:intent` | ler/descobrir; não ativa nem executa |
| `default` | + `component:activate` | o padrão; ativa e lê instruções |
| `analyst` | + `network:http`, `web:search`, `data:read` | pesquisa e análise |
| `builder` | + `filesystem:read/write`, `tools:execute`, `code:execute` | trabalho de engenharia |
| `operator` | `builder` + `web:search`, `data:read`, `shell:execute` | operação local completa |

`operator` **não é o padrão em lugar nenhum**. O padrão da CLI é `default`; o de
um runtime sem política explícita é `restrictive` (só `component:read`,
`component:activate`, `execution:manage`, `task:intent`). O host da CLI
(`bin/pspec`) tem teto `builder` e um `grantable` **sem nenhum domínio
sensível**: `--grant shell:execute` é recusado com `GRANT_NOT_AUTHORISED`.

`execution:manage` aparece em **todos** os perfis porque é a permissão de
*abrir um escopo*, não de fazer algo dentro dele. Sem ela nenhuma execução
existiria; removê-la de `readonly` não endureceria nada e só produziria um
erro confuso.

> Perfis **não** formam uma cadeia de supersets. Um analista precisa de
> `web:search`, um builder não. O que vale é a garantia por execução:
> `profile ∩ authority`. Um perfil nunca pode exceder o que o host delegou,
> independentemente de como a tabela esteja organizada.

## 4. Conceder permissão extra (o caminho legítimo)

O host declara o que está disposto a conceder e depois concede:

```python
from personal_setup.policy import HostPolicy, profile_permissions
from personal_setup.runtime import open_runtime
from personal_setup.permissions import PermissionSet

policy = HostPolicy(
    authority=profile_permissions("operator"),      # teto
    default_profile="default",
    grantable=PermissionSet.from_iterable(["shell:execute"]),  # o que pode ser concedido
    label="meu-host",
)
runtime = open_runtime("/caminho", policy=policy)
runtime.grant(["shell:execute"], purpose="build local do usuário")  # journalled

execution = runtime.start_execution(
    "compile o projeto",
    permissions_profile="default",   # continua sendo o teto do perfil...
)
# ...mais a concessão explícita, que entra no teto da execução
```

Regras da concessão:

- `grant()` recusa o que não está em `grantable` (`GRANT_NOT_AUTHORISED`) ou
  fora de `authority` (`GRANT_EXCEEDS_AUTHORITY`);
- sucesso grava `authority.granted` com o `purpose`; falha grava
  `authority.grant_refused`;
- a concessão vale para o runtime; o teto resultante aparece em
  `runtime.authority` e em `execution.started.permission_ceiling` no journal.

Isso é o que impede a correção de degenerar em "nunca conceda nada": um host
que quer dar `shell:execute` dá, e o journal mostra que deu.

## 5. Falha segura

| Situação | Comportamento |
|---|---|
| Runtime sem `policy=` | política `restrictive`; `grantable` vazio |
| `policy=` **e** `permissions=` | `POLICY_AMBIGUOUS` (autoridade declarada em um lugar só) |
| Perfil fora de `allow_profiles` | `PROFILE_NOT_PERMITTED` |
| Perfil desconhecido | `PERMISSION_DENIED` / `UNKNOWN_PROFILE` |
| Pedido fora do teto | `PERMISSION_CEILING_EXCEEDED` + `outside_ceiling` nomeado |
| Pedido recusado | **nenhuma execução é criada** |
| `grantable` fora de `authority` | `POLICY_INCONSISTENT` na construção |

Nenhum desses caminhos concede parcialmente. Não há flag de ambiente que
relaxe qualquer um deles; a flag `PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION`
foi removida (ADR-009).

## 6. Paridade entre as superfícies

A regra é a mesma na biblioteca e na CLI — porque é a mesma função
(`policy.ceiling_for` + `Execution.__init__`), não duas implementações.

| Superfície | Como pede | Como recusa |
|---|---|---|
| Biblioteca | `start_execution(permissions=[...])` | `AuthorityError` |
| CLI | `--permission ...` / `--profile ...` | JSON de erro + exit 2 |

A CLI constrói seu próprio `HostPolicy` com teto `builder`; `--grant` é o
caminho explícito e continua limitado por `grantable` (sem domínios
sensíveis).

## 7. O que este modelo **não** faz

Ver `LIMITATIONS.md §10`. Em resumo:

- não impede um agente com acesso direto ao sistema de arquivos de ler
  qualquer arquivo;
- não impede um agente com shell próprio de fazer o que o shell permite;
- não protege contra um host que entrega uma política `*` ao agente — isso é
  o host decidindo confiar no agente.

O modelo protege contra **escalada pela superfície do agente**: parâmetros de
tool call, flags de CLI e argumentos de biblioteca documentados como entrada
do agente.


## 9. Permissão não substitui seleção

Há duas perguntas diferentes, e o runtime as responde em camadas:

| Pergunta | Quem responde | Código de recusa |
|---|---|---|
| *Este componente foi escolhido para esta execução?* | `Execution._require_selected` | `ACTIVATION_WITHOUT_DISCOVERY` / `COMPONENT_NOT_SELECTED` |
| *O escopo tem as permissões que ele declara?* | `enforce_activation` + resolver | `MISSING_GRANTS` / `CONSENT_REQUIRED` / `DEPENDENCY_PERMISSION_BLOCKED` |
| *O componente está em serviço?* | `_require_available` / loader | `COMPONENT_UNAVAILABLE` (`status: disabled` etc.) |

A ordem é deliberada: seleção → disponibilidade → permissão. Inverter permitiria
usar a ativação como oráculo ("existe? está ligado? o que exige?") para
componentes que o agente nem chegou a escolher legitimamente.

Consequência: **ter a permissão não autoriza ativar**. Um `operator` com
`shell:execute` na mão não ativa nada que não tenha passado por
`discover → select` naquela execução. E **selecionar não concede permissão**: o
`select` já recusa candidatos cujas permissões declaradas o escopo não possui.

## 8. Encerramento revoga autoridade

`execution.close(reason)`:

1. descarrega os componentes ativos e revoga os recibos da execução;
2. grava `execution.closed` no journal;
3. a partir daí **toda** operação naquela execução falha com
   `EXECUTION_CLOSED` — inclusive `discover`, `select`, `activate` e `read`.

O encerramento é da **execução** (a unidade de trabalho), não de uma conversa.
Outras execuções do mesmo runtime não são afetadas.
