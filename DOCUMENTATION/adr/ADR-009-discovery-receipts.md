# ADR-009 — Recibos de descoberta com identidade verificável

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1
**Substitui:** o "waiver" descrito em revisões anteriores de `AGENT_CONTRACT.md §2.1`

## Contexto

A Fase 1 tinha "activation receipts": `ps_select` recebia ids do agente,
construía `Candidate(id=...)` para qualquer id registrado e registrava esses ids
como "vistos". A auditoria explorou exatamente isso:

```
ps_select(execution_id, candidate_ids=["agent.marketing.copywriter"])
  → ok: True, selected: ['agent.marketing.copywriter'], recibos emitidos
```

O agente escolhia o componente **e** fabricava a prova de que ele havia sido
descoberto. O recibo provava apenas que o agente tinha digitado um id conhecido.

Além disso, `_require_receipts` honrava
`PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` e pulava a verificação
inteira, gravando `contract.receipts_waived` para "não ser silencioso" — a
flag foi documentada como escotilha de escape em vez de tratada como defeito.

## Decisão

**A seleção depende de uma descoberta com identidade criptográfica, e a
descoberta só existe dentro de uma execução.**

`DiscoveryReceipt` (`policy.py`) é emitido pelo runtime com
`secrets.token_urlsafe`, e vinculado a:

| Campo | Impede |
|---|---|
| `execution_id` | usar o recibo em outro escopo |
| `session_id` | usar o recibo em outro processo/sessão |
| `component_ids` | reapontar o recibo para outros ids |
| `issued_at_ns` / `expires_at_ns` | uso indefinido no tempo |
| consumo único | repetir a seleção com a mesma prova |

Verificação em `ReceiptLedger.verify`, nesta ordem: existência (forja) →
sessão → execução → expiração → reuso. Cada uma com `detail_code` distinto
(`RECEIPT_UNKNOWN`, `RECEIPT_WRONG_SESSION`, `RECEIPT_WRONG_EXECUTION`,
`RECEIPT_EXPIRED`, `RECEIPT_REPLAYED`) para que um auditor distinga os casos.

`ps_select.candidate_ids` passa a ser **filtro** sobre o conjunto apresentado;
ids não apresentados são reportados (`not_presented`), registrados como
`security.selection_rejected` e não podem ser selecionados.

O recibo é consumido somente **depois** de a seleção ter sucesso: uma falha de
validação não deve queimar a descoberta do chamador.

## O waiver foi removido, não reimplementado

A flag existia para hospedar processos que nascem por chamada. No modelo novo
esse host realmente **não pode** ativar o que não descobriu no mesmo processo —
e isso é a garantia funcionando, não um incômodo a contornar. O caminho
suportado é `bin/pspec mcp --stdio` como daemon, documentado em
`AGENT_CONTRACT.md §2.1`.

Não há alternativa de compatibilidade: manter a flag seria manter o achado.

## Consequências

- `ps_discover` passou a exigir `execution_id`; `ps_select` passou a exigir
  `discovery_receipt`. São mudanças de contrato incompatíveis com clientes
  antigos — deliberadas, porque a forma antiga era a vulnerabilidade.
- O recibo é devolvido no próprio resultado da descoberta
  (`discovery_receipt.parameters`), pronto para ser repassado sem o agente
  precisar reconstruí-lo.
- Em `Execution.select`, uma `DiscoveryResult` carrega o token; chamar
  `execution.select(found)` funciona e é o caminho recomendado. Sem token,
  vale a descoberta não consumida mais recente — nunca uma lista de ids.
- `close()` revoga os recibos pendentes: escopo fechado não deixa prova utilizável.
- TTL de 900 s (default). Expirar é fail-closed: descobre-se de novo.

## Alternativas rejeitadas

**Checar se o id está registrado.** Foi a implementação original; não verifica
nada sobre descoberta. Rejeitado.

**Recibo assinado em vez de ledger.** Sem chave de host na Fase 1 (zero
dependências, sem PKI), um HMAC exigiria gerenciamento de segredo que o projeto
não tem. O ledger em memória dá a mesma garantia dentro do modelo de ameaça
(agente não constrói objetos do runtime) sem introduzir criptografia gerida.

**Persistir recibos em disco para sobreviver a processos.** Tornaria o recibo
reutilizável entre processos, que é exatamente o furo. Rejeitado; o caminho é
o daemon stdio.
