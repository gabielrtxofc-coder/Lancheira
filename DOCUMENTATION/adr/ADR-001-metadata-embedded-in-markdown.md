# ADR-001 — Metadados embutidos no próprio Markdown do componente

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1

## Contexto

Cada componente precisa de metadados (id, tipo, capacidades, dependências,
permissões) e de instruções extensas. Duas opções:

1. **Arquivo separado** (`SKILLS/x.md` + `SKILLS/x.meta.yaml`);
2. **Bloco de metadados dentro do arquivo** de instruções.

Requisitos adicionais: o catálogo deve ser gerado varrendo o repositório; o
arquivo deve continuar legível como documento para humanos e agentes; a edição
deve ser atômica (metadado e instrução não podem divergir).

## Decisão

Metadados ficam em um bloco cercado ` ```personal-setup:metadata ` no topo do
próprio `.md`, contendo YAML de um subconjunto estrito.

O registry extrai o bloco, valida, e grava apenas o metadado no índice — nunca o
corpo. O corpo é lido somente por `ComponentLoader`, depois da ativação.

## Consequências

**Positivas**

- Um arquivo por componente: impossível ter metadado órfão ou instrução sem
  metadado; mover/renomear é uma operação só.
- O arquivo continua sendo um documento Markdown válido (renderiza no GitHub, é
  legível em diff, é editável por agentes com `write_file`).
- Descoberta pode ser feita em uma única passada de scan, sem pareamento de
  arquivos.
- O bloco é delimitado por uma fence nomeada, então `strip_metadata_block()` é
  determinístico e não depende de posição.

**Negativas**

- Ferramentas YAML genéricas não leem o arquivo diretamente; é preciso extrair o
  bloco (duas linhas de código, fornecido em `metadata.py`).
- Um YAML malformado derruba o componente inteiro no build, não apenas o
  metadado. Isso é aceitável e desejável: falha alta, não silenciosa.

## Alternativas rejeitadas

- **Arquivos separados**: risco de desalinhamento, mais arquivos, pairing
  manual na varredura, e a tentação de carregar `.meta` no lugar de `.md`.
- **Front-matter Markdown (`---`)**: colide com regras de front-matter de
  geradores de site e com blocos horizontais no corpo; a fence nomeada é
  inequívoca.
- **JSON puro**: ilegível em revisões, sem comentários, hostil a edição manual.

## Referências

`CORE/personal_setup/metadata.py`, `REGISTRY/schema/component.v1.schema.json`,
`DOCUMENTATION/METADATA_STANDARD.md`.
