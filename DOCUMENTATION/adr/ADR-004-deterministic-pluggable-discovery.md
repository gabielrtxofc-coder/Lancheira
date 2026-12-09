# ADR-004 — Descoberta determinística, sobre metadados, plugável

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1

## Contexto

O requisito central é: com centenas de componentes, o agente deve encontrar os
poucos relevantes sem carregar instruções. Duas tentações:

1. **Chamar um LLM** para classificar a tarefa e escolher componentes;
2. **Dar ao agente todo o catálogo** e deixar ele ler o que quiser.

(1) torna a descoberta dependente de fornecedor, lenta, caro e não
determinística — e viola "não torne o sistema dependente de um único modelo".
(2) viola o princípio de seleção seletiva.

## Decisão

Descoberta é uma função determinística de `(TaskSpec, registry)`:

- análise da tarefa por léxico bilíngue + requisitos explícitos do chamador;
- pontuação explícita (capacidade 4.0, categoria 3.0, keyword 1.5, tag 1.0,
  nome 1.0; somente-categoria ×0.35);
- seleção com corte de relevância relativa (≥ 40% do melhor) e pré-voo de
  permissões de dependências;
- cada candidato traz `reasons` — a seleção é auditável, não uma caixa-preta.

O `TaskAnalyzer` é um protocolo: um host que queira usar um modelo pode
implementá-lo sem alterar o núcleo. O núcleo nunca chama um modelo.

## Consequências

**Positivas**

- Determinística: os mesmos inputs dão os mesmos scores e o mesmo `task_id` —
  testes e julgamentos de caso se tornam possíveis.
- Rápida e offline; nenhuma dependência de API, chave ou latência externa.
- Explicável: dá para responder "por que este componente foi sugerido?".
- Funciona para qualquer especialidade sem regras específicas de domínio: o
  léxico é dado, o algoritmo é genérico.
- O agente continua com a decisão final: pode passar um subconjunto de ids para
  `select` e ignorar sugestões.

**Negativas**

- Não entende intenção implícita nem paráfrases fora do léxico. Mitigado por
  requisitos explícitos e por `keywords` extensíveis nos metadados.
- A calibração de pesos é heurística e precisará de revisão com catálogos
  reais. Os pesos estão num único dicionário (`WEIGHTS`), fáceis de ajustar
  com dados de teste.

## Alternativas rejeitadas

- **Embeddings/vetor store**: excelente recall semântico, mas exige modelo,
  índice construído e serviço — dependência de fornecedor e custo por descoberta.
  Candidato para Fase 3 como *upgrade opcional* do `TaskAnalyzer`.
- **Deixar o agente ler tudo**: viola o princípio central.
- **BM25/TF-IDF**: melhora o casamento lexical mas ainda é determinístico;
  pode ser considerado se o léxico se mostrar insuficiente. O desenho atual não
  impede essa evolução.

## Referências

`CORE/personal_setup/task.py`, `CORE/personal_setup/discovery.py`,
`TESTS/test_discovery.py` (20 testes, incluindo ruído e escala).
