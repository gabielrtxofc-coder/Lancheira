# ADR-003 — Zero dependências externas; validador de schema próprio

**Status:** aceita · **Data:** 2025-12-05 · **Fase:** 1

## Contexto

O runtime precisa rodar em qualquer host: conta de usuário, container mínimo,
máquina de agente sem permissão de instalar pacotes. Dependências típicas seriam
`PyYAML` (parsear metadados) e `jsonschema` (validar).

## Decisão

O runtime usa **apenas a biblioteca padrão** (Python 3.11). Implementamos:

1. `parse_simple_yaml()` — parser do subconjunto YAML usado nos metadados;
2. `SchemaValidator` — validador do subconjunto de JSON Schema 2020-12
   necessário (`type`, `properties`, `required`, `additionalProperties`,
   `items`, `enum`, `pattern`, comprimentos, `uniqueItems`, `$ref` para `$defs`,
   `allOf`/`anyOf`/`oneOf`).

## Consequências

**Positivas**

- `git clone` e o runtime funciona: sem `pip install`, sem lockfile, sem rede.
- Superfície de ataque mínima e auditável (todo o parser tem ~150 linhas).
- Determinismo: sem diferenças de versão de biblioteca entre ambientes.
- O parser aceita **estritamente** o subconjunto definido: recursos YAML
  perigosos (anchors, aliases, tags, multi-document) são rejeitados — inclusive
  mitiga o vetor clássico de "Billion Laughs".

**Negativas**

- Não é um YAML completo: quem escrever recurso fora do subconjunto recebe erro
  de parse. Documentado em `METADATA_STANDARD.md` §5 com o subconjunto exato.
- O validador não cobre todo o JSON Schema (ex.: `patternProperties`,
  `dependentSchemas`, `if/then`). O schema do projeto usa só o que é suportado,
  e o validador falha fechado se um schema usar algo que não entende.
- Manutenção da lógica de parsing é nossa. Mitigado por testes dedicados
  (`test_yaml_subset_parser_handles_nested_structures`, casos de erro).

## Alternativas rejeitadas

- **PyYAML + jsonschema**: robusto, mas exige instalação e traz C-extensions
  (PyYAML) — quebra em hosts mínimos e adiciona superfície.
- **TOML nativo (`tomllib`)**: stdlib e sem dependências, mas o bloco de
  metadados precisaria de outro delimitador e TOML é ruim para listas de
  objetos aninhados (dependências, entrypoints).
- **JSON no bloco**: parseável com stdlib, mas sem comentários e hostil à
  edição manual (ver ADR-001).

## Referências

`CORE/personal_setup/metadata.py` (`parse_simple_yaml`, `SchemaValidator`).
