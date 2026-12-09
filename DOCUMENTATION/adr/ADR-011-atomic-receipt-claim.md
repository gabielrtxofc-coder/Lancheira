# ADR-011 — Um recibo é reivindicado atomicamente, antes da seleção

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1
**Complementa:** ADR-009 (recibos verificáveis), ADR-010 (payload da descoberta)

## Contexto

A ADR-009 estabeleceu que um recibo de descoberta é de uso único: uma descoberta
sustenta uma seleção. A garantia era implementada verificando o recibo na entrada
de `Execution.select` (com `consume=False`) e consumindo-o em `mark_consumed`, no
**fim** da seleção.

Os dois momentos não são a mesma operação, e entre eles há trabalho: filtragem,
piso de relevância, checagem de disponibilidade, permissões, resolução de
dependências. `verify` libera o lock do `ReceiptLedger` antes desse trabalho
começar. Duas chamadas concorrentes podiam, portanto, ambas observar um recibo
válido e não consumido, e ambas produzir uma seleção.

Não era hipótese. Uma sonda que alarga a janela (sleep de 50 ms injetado no
`select` de descoberta, oito threads liberadas por uma barreira) produziu
**8 seleções bem-sucedidas de um único recibo, em 3 de 3 tentativas**, contra
`9536392`. O uso único não valia sob concorrência, e um agente que pudesse emitir
seleções em paralelo — ou um host que as serializasse mal — obteria N seleções de
uma descoberta.

O achado é desconfortável justamente porque a propriedade estava *documentada* e
*tinha testes*: eles apenas nunca correram duas seleções ao mesmo tempo.

## Decisão

**O recibo é reivindicado numa única seção crítica, antes de qualquer trabalho de
seleção; a reivindicação é devolvida se a seleção falhar.**

1. `ReceiptLedger.claim(token, execution_id, session_id)` valida o recibo e, **no
   mesmo bloco protegido pelo lock**, re-verifica o estado e marca o token como
   reivindicado. Verificação e mudança de estado são uma operação só. Não existe
   janela entre "é válido" e "está em uso".
2. `Execution.select` faz o claim antes de qualquer cálculo — tanto no caminho
   com token explícito quanto no caminho que escolhe a descoberta pendente mais
   recente. Escolher "a mais recente" também é reivindicar.
3. `release(token)` devolve a reivindicação. É chamado em **toda** saída que não
   seja uma seleção bem-sucedida: exceção, argumento inválido, resultado vazio.
4. `mark_consumed` continua sendo o único ponto que consome — agora ao final de
   uma seleção que **selecionou algo** — e limpa a reivindicação.

Códigos: `RECEIPT_IN_USE` (outra seleção está em curso), `RECEIPT_REPLAYED`
(já consumido). A distinção importa para o agente: no primeiro caso a mesma
seleção pode ser tentada de novo quando a outra terminar; no segundo, nunca.

## Alternativas rejeitadas

**Segurar o lock durante toda a seleção.** Fecharia a corrida, mas serializaria
toda seleção do processo num lock global e deixaria o lock exposto a código que
chama o usuário (handlers, resolução). Claim é o mesmo resultado com escopo menor.

**Consumir na entrada (`consume=True` em `verify`) e "desconsumir" em falha.**
Exigiria reintroduzir um recibo consumido, incluindo seu payload — estado
recriado a partir de estado apagado, e um caminho a mais para errar. A
reivindicação é um estado *separado* do consumo: é isso que permite preservar a
recuperação sem tocar na garantia de uso único.

**Deixar como estava e documentar.** Não é uma limitação de ambiente, como as de
`LIMITATIONS.md §9`; é uma garantia que o código afirmava ter e não tinha. A
diferença entre as duas categorias é a diferença entre declarar um limite e
declarar algo falso.

## Consequências

- **Positivas.** O uso único vale sob concorrência, não só em sequência. Falha de
  seleção não queima a descoberta: o chamador corrige o erro e tenta de novo sem
  re-executar descoberta. `stats()['claimed']` torna reivindicações vazadas
  observáveis e testáveis.
- **Negativas.** Um token reivindicado pode ficar preso se uma seleção travar
  para sempre; mitigado pelo TTL do recibo (900 s), que o torna inutilizável de
  qualquer forma. Custo: um dicionário a mais no ledger e um `try/except` em
  `select`.
- **Escopo.** A garantia é por processo (`threading.Lock`). Dois processos não
  compartilham ledger hoje — o ledger é por sessão, em memória (ADR-009). Se um
  dia compartilharem, a atomicidade passa a ser responsabilidade do host. Está
  declarado em `LIMITATIONS.md §9.2.3`.
- **Fronteira.** Isto é correção de um defeito de concorrência, não um mecanismo
  novo: nenhuma superfície ganhou parâmetro, nenhum caminho ganhou etapa. A
  quantidade de código removido do caminho crítico (a janela) é o produto.

## Verificação

`TESTS/test_concurrency_receipts.py` (22 testes): claim atômico no ledger, 8
threads e 1 recibo → 1 sucesso e 7 `RECEIPT_IN_USE`/`RECEIPT_REPLAYED`, um consumo,
nenhuma claim vazada, reprodutível em três corridas independentes; recuperação
após falha real (exceção injetada dentro da região reivindicada) mantém o recibo
utilizável; MCP e biblioteca contendem entre si pelo mesmo ledger.

Com a correção revertida (claim sem marcar), o mesmo arquivo falha com
`8 selections succeeded from one receipt`.
