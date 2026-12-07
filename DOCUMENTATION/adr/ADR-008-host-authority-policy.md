# ADR-008 — Autoridade de permissão pertence ao host, não à chamada

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1
**Substitui parcialmente:** ADR-004 (a descoberta continua determinística, mas a
seleção passa a exigir prova), ADR-007 (a fachada deixa de ter estado próprio de
permissão)

## Contexto

Uma auditoria independente da Fase 1 encontrou duas escaladas de privilégio:

```
ps_start_execution(task, profile="readonly",
                   permissions=["shell:execute", "secret:read", ...])
  → granted: ['*', 'code:execute', 'component:read', 'filesystem:write',
              'network:http', 'secret:read', 'shell:execute', 'task:intent']

start_execution(task, permissions=["shell:execute", "secret:read"])
  → granted: ['secret:read', 'shell:execute']
```

A causa não era um filtro esquecido. Era o **modelo**: as permissões efetivas
eram `set(profile) | set(permissions)`, ou seja, a autoridade nascia dentro do
argumento que o chamador não confiável controla. Nenhuma camada tinha o conceito
de teto, então não havia contra o que validar.

## Decisão

**Autoridade é um objeto, criado pelo host, que só pode encolher.**

1. `HostPolicy` (`CORE/personal_setup/policy.py`) é construída pelo código do
   host. Carrega `authority` (teto absoluto), `default_profile`,
   `allow_profiles` e `grantable` (o que o host aceita conceder sob pedido).
2. `Execution` deriva seu teto de `policy.ceiling_for(profile)` =
   `profile ∩ authority`. O pedido do agente é validado contra esse teto por
   subsunção. Fora do teto → `AuthorityError` / `PERMISSION_CEILING_EXCEEDED`,
   e a execução **não é criada**.
3. `policy.narrow()` só remove; `policy.grant()` é o único caminho que adiciona,
   e é limitado por `grantable`.
4. `session.grant()` é a fachada de host para `policy.grant()`, com journal.
5. Sem política → `HostPolicy.restrictive()`. Fail-safe, não fail-open.

Perfis passam a ser **tetos nomeados**, não sugestões. Não são uma cadeia de
supersets (papéis têm formas diferentes); a garantia é por execução, via
interseção com a autoridade.

## Consequências

- A biblioteca, a CLI e o MCP usam a **mesma** função de teto; paridade não é
  mantida por disciplina, é estrutural.
- `--permission` na CLI deixou de somar ao baseline: agora estreita.
- Conceder permissão extra continua possível e é testado
  (`test_host_grant_is_honoured_for_a_grantable_permission`); a correção não
  proíbe concessões, exige que venham do host.
- `ps_describe` expõe fingerprint da política, teto e permissões efetivas —
  auditável de dentro do agente.
- Assinatura nova: `open_session(..., policy=...)`. `permissions=[...]` continua
  aceito e vira a própria autoridade (compatibilidade com chamadores existentes).
- Custo: o host precisa dizer o que autoriza. Isso é intencional — antes ele
  dizia por omissão, e a omissão era o buraco.

## Alternativas rejeitadas

**Bloquear toda permissão extra.** Corrigiria o sintoma destruindo o caso de uso:
um host legítimo às vezes precisa de `shell:execute`. Rejeitado; `grantable` +
`grant()` resolvem sem abrir mão da funcionalidade.

**Interseção com a sessão, sem objeto de política.** Mais simples, mas a
autoridade continuaria expressa como lista, indistinguível de um argumento de
agente. Um objeto criado pelo host é verificável: o agente não o constrói.

**Tabela fixa de perfis como única fonte.** Impediria hosts de definir tetos
próprios e não resolveria o caso de sessões com escopo menor que o perfil.
