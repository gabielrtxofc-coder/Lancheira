# ADR-010 — O payload da descoberta pertence ao runtime, não ao chamador

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1
**Complementa:** ADR-009 (recibos verificáveis)

## Contexto

A segunda auditoria independente encontrou uma inconsistência que a primeira
correção não alcançou. `McpFacade.ps_select` reconstruía os candidatos a partir
de ids:

```python
Candidate(id=cid, type="", category="", score=0.0)   # reasons=[]
```

Isso descartava tudo que a descoberta havia calculado. Consequências medidas
contra `e30a367`:

| Sintoma | Efeito |
|---|---|
| `type=""` | filtro por tipo não casava nada (`types=["skill"]` → seleção vazia) |
| `category=""` | filtro por categoria deixava passar tudo |
| `score=0.0` | `top_score == 0` desligava o piso de relevância inteiro |
| `reasons=[]` | `category_only_damped` desaparecia; correspondências fracas eram aceitas |

O resultado era uma divergência de comportamento entre superfícies: para a mesma
descoberta, a biblioteca selecionava 3 componentes e o MCP selecionava 5.

A causa é a mesma dos achados anteriores, numa forma mais sutil: **dados que o
runtime havia produzido eram substituídos por dados derivados de entrada do
agente** — não por *confiança* explícita, mas por reconstrução empobrecida.

## Decisão

**A descoberta é dona dos metadados; o agente é dono apenas da escolha de ids.**

1. `ReceiptLedger.issue(..., candidates=...)` guarda uma **cópia** dos campos que
   a seleção usa (`id`, `type`, `category`, `score`, `reasons`), indexada pelo
   token do recibo. Cópia, não referência: mutar o `Candidate` original depois
   não altera o que o recibo representa.
2. `ReceiptLedger.candidates(token)` devolve cópias novas a cada chamada, pelo
   mesmo motivo — o chamador não edita o estado do runtime pelo retorno.
3. `Execution.select` monta o conjunto de candidatos **do payload**, nunca dos
   objetos do chamador. Se o chamador passa `Candidate`s, apenas os `.id` são
   lidos; `type`, `category`, `score` e `reasons` são substituídos pelos do
   payload.
4. Um recibo cujo payload não existe (uso direto da API de baixo nível) falha
   com `RECEIPT_NO_PAYLOAD` em vez de degradar para "selecionar por ids" — essa
   degradação era exatamente o defeito.
5. O payload é descartado no consumo (`mark_consumed`), na expiração, e quando a
   execução fecha. Depois de uma seleção não há o que reutilizar.
6. `discovery.select` ganhou `requested=`: "considere apenas estes ids, ainda
   filtrando" — distinto de `ids=`, que é "fixe exatamente estes ids". O MCP usa
   `requested=`; o `ids=` continua sendo o pin explícito da biblioteca. Passar
   os dois é `SELECTION_MODE_AMBIGUOUS`.

## Por que um payload e não um id opaco

A alternativa era o agente devolver à `ps_select` um identificador opaco por
candidato ("candidate_ref"), e o runtime resolver o par (recibo, ref) para os
metadados. Chega à mesma garantia e o mesmo estado — o runtime já precisa
guardar o payload para resolver a ref. A diferença é só a sintaxe. Mantivemos
`candidate_ids` porque é o formato já documentado e testado, e porque o id já é
o identificador natural do componente no registry. O invariante que importa é o
mesmo nos dois desenhos: **o agente nomeia; o runtime descreve**.

## Consequências

- Paridade MCP ↔ biblioteca voltou a ser estrutural, não acidental: ambas as
  rotas passam pela mesma resolução de payload.
- `Candidate` deixa de ser um tipo de transporte entre agente e runtime; é um
  tipo interno e uma conveniência da biblioteca.
- O schema MCP não tem campo para metadados (`additionalProperties: false`), o
  que já era verdade e agora é testado.
- Custo de memória: um payload por recibo pendente, descartado no consumo. Um
  recibo por descoberta, uma descoberta por `ps_discover` — irrelevante na
  escala da Fase 1.
- Uma descoberta legitimamente vazia devolve `EMPTY_SELECTION`, não
  `RECEIPT_NO_PAYLOAD`: os dois casos são distinguidos por `presented` não vazio.

## Alternativas rejeitadas

**Reconstruir `Candidate` no MCP a partir do resultado de descoberta que o
facade guardaria em memória.** Funcionaria, mas duplicaria o estado: o ledger já
é indexado por token e já tem ciclo de vida definido (consumo, expiração,
close). Uma segunda cópia seria uma segunda coisa para manter sincronizada, e a
primeira a divergir sob mudança.

**Confiar nos metadados que o agente devolve, validando-os contra o registry.**
O registry tem tipo e categoria, mas não tem score nem reasons — que são
exatamente os campos que decidem o piso de relevância e a rejeição de
correspondência fraca. Validar parcialmente deixaria os dois campos que importam
mais abertos.

**Proibir `ps_select` de filtrar por tipo/categoria.** Removeria o sintoma
removendo funcionalidade. Os filtros são úteis e passam a funcionar de fato.
