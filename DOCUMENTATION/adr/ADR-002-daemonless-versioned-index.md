# ADR-002 — Índice daemonless, versionado e fail-closed em drift

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1

## Contexto

O registry precisa ser consultável em milissegundos por agentes que não devem
varrer o repositório inteiro. Havia três desenhos possíveis:

1. **Serviço/RPC** sempre no ar, dono do estado;
2. **Índice calculado em memória** a cada inicialização;
3. **Índice persistido em arquivo**, regenerável por um build.

O projeto é uma biblioteca importável, sem processo de longa duração, e será
usada por agentes diversos, inclusive em máquinas onde subir serviço não é
viável.

## Decisão

`REGISTRY/index.json` é um **artefato derivado, versionado no Git**, gerado por
`bin/pspec registry build` a partir dos arquivos de componente.

- A fonte da verdade é sempre o `.md` do componente.
- Cada registro carrega `file_sha256` e `metadata_hash`.
- Ao abrir a sessão, o runtime valida o índice contra o filesystem; se houver
  drift, **falha fechado** com instrução de rebuild.
- O loader reconfere o hash do arquivo antes de cada leitura.

## Consequências

**Positivas**

- Zero serviços e zero rede: um agente só precisa do repositório.
- Consumidores read-only (um agente que só quer descobrir) podem ler um único
  JSON, sem Python.
- O índice versionado é auditável em PR: adicionar componente muda o índice de
  forma revisável.
- Falhar fechado torna obsoleto-o-índice um erro visível, não um comportamento
  silencioso (nunca se carrega instrução de um arquivo que mudou desde a
  indexação).
- O build é idempotente e determinístico: o `fingerprint` de dois builds sobre
  o mesmo conteúdo é igual.

**Negativas**

- Editar um componente exige `registry build` antes de usá-lo (custo de um
  comando, detectado automaticamente com mensagem clara).
- O índice duplica metadados no Git; com centenas de componentes são dezenas
  de KB, aceitável.
- Merge conflicts no índice são possíveis se dois PRs adicionarem componentes;
  como o índice é regenerável, a resolução é `registry build` (documentado).

## Alternativas rejeitadas

- **Serviço/RPC**: incompatível com biblioteca importável; adiciona operação e
  single point of failure; viola "não transforme em SaaS".
- **Só em memória**: obriga todo host a implementar o parser e a varredura, e
  impede consumidores read-only que só leem JSON.
- **Cache local opaco (sqlite/tmp)**: não versionável nem auditável; drift
  invisível.

## Referências

`CORE/personal_setup/registry.py` (`rebuild`, `validate`, `_fingerprint`),
ADR-004 (descoberta sobre metadados), `bin/pspec registry validate`.
