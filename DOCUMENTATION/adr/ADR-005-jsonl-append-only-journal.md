# ADR-005 — Journal JSONL append-only com redação

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1

## Contexto

O registro de ativações e operações relevantes precisa ser:

- verificável (ordem, integridade, quem fez o quê);
- barato (sem banco, sem serviço);
- legível por qualquer linguagem (um agente pode auditar seu próprio trabalho);
- seguro (não pode virar um depósito de segredos).

## Decisão

Dois arquivos JSON Lines: `journal.jsonl` (ciclo de vida e operações) e
`security.log.jsonl` (recusas).

- **Append-only**: nunca se reescreve nem apaga linha.
- **Sequência explícita**: cada registro tem `seq` monotônica por processo e
  `ts` ISO-8601 UTC + `monotonic_ns`.
- **fsync por registro**: durabilidade sobre throughput (o volume é baixo).
- **Sanitização na escrita**: segredos conhecidos (sk-, AKIA, ghp_, JWT,
  password/token) são redigidos; caracteres de controle removidos; campos
  longos truncados.
- **Tolerância a corrupção**: ler um arquivo com linha inválida retorna
  `journal.corrupt_line` e continua, em vez de derrubar a auditoria.

## Consequências

**Positivas**

- Zero infraestrutura; funciona em qualquer host; o arquivo pode ser versionado,
  arquivado ou enviado a qualquer coletor.
- Cada linha é autocontida: grep/jq resolvem auditoria básica.
- Redação na escrita significa que o segredo nunca chega ao disco.
- Sequência monotônica permite detectar truncamento/intercalação.

**Negativas**

- Sem rotação automática: cresce indefinidamente (volume é baixo, mas em
  produção o host deve rotacionar).
- Concorrência entre processos intercala linhas; a garantia de ordem é por
  processo, não global.
- Redação por padrões não é exaustiva: um segredo em formato desconhecido pode
  passar. A regra é não escrever segredos em campos livres.
- Um leitor que precisa de ordem global terá de ordenar por `ts`.

## Alternativas rejeitadas

- **SQLite**: transacional e consultável, mas binário, não append-only de fato,
  incomoda auditoria por `diff`, e adiciona etapa de migração.
- **Log estruturado em memória + flush no close**: perderia eventos em caso de
  crash — inaceitável para auditoria de segurança.
- **Charset aberto para texto livre**: permitiria injeção de nova linha falsa
  em JSONL; por isso todo texto é JSON-escapado e sanitizado.

## Referências

`CORE/personal_setup/journal.py`, `DOCUMENTATION/METADATA_STANDARD.md` §7,
`TESTS/test_journal.py` (13 testes).
