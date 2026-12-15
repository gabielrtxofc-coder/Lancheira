# ADR-006 — Isolamento lógico com fronteira de execução declarada

**Status:** aceita, refinada pelo [ADR-014](ADR-014-scope-simplification.md) · **Data:** 2025-12-05 · **Fase:** 1

> **Nota histórica (2026-12-14):** a "camada 2 — sandbox do hospedeiro" deixou
> de ser uma exigência ou recomendação do produto (ADR-014). A Lancheira não
> impõe obrigações operacionais ao hospedeiro; a camada 1 (fronteira controlada
> pelo `Execution`) permanece integralmente.

## Contexto

A especificação exige isolamento de execução **e** alerta explicitamente:

> Não confunda isolamento lógico com isolamento de segurança do sistema
> operacional. (...) Identifique essas limitações e implemente uma fronteira de
> execução apropriada para as capacidades que o runtime controla. Documente
> explicitamente o que é tecnicamente imposto e o que ainda depende do ambiente
> hospedeiro.

Um runtime em processo não pode impedir que o processo leia arquivos com
`open()`. Prometer "isolamento" nesse caso seria mentira.

## Decisão

Duas camadas, com papéis explícitos:

**Camada 1 — fronteira controlada (implementada e testada):** todo acesso a
capacidade passa por um objeto `Execution` com escopo. A fachada MCP/CLI não
expõe o filesystem: expõe 15 operações, cada uma verificando escopo, permissão e
estado. As garantias valem para tudo que cruza essa fronteira — e isso é testado
com 20 testes de recusa. O loader não é parte da API pública da execução.

**Camada 2 — sandbox do hospedeiro (declarada, não implementada):** para que a
leitura direta de arquivos também respeite o escopo, o host deve rodar o agente
numa visão de filesystem contendo apenas:

```
REGISTRY/index.json
REGISTRY/schema/
DOCUMENTATION/AGENT_CONTRACT.md
<arquivos dos componentes ativos>
```

Qualquer outro caminho falha com `ENOENT`. O mecanismo (container, overlayfs,
mount namespace, VM) depende da plataforma e não pertence a este repositório.

## Consequências

**Positivas**

- Honestidade: o que é imposto está testado; o que não é está documentado.
- A fronteira controlada já entrega valor real: um agente que usa a API não
  consegue (nem por engano) ler instruções fora do escopo, e toda tentativa é
  registrada.
- Um host que quer garantia total sabe exatamente o que montar.

**Negativas**

- "Isolamento" no sentido forte não é uma propriedade do repositório isolado;
  exige trabalho do host. Isso é uma limitação real, declarada em
  `LIMITATIONS.md` §1 e §9.
- Sem o sandbox, a garantia depende de disciplina do agente (usar a API, não
  `cat`). O contrato (§6) proíbe leitura direta, e o receipt de ativação impede
  pular a descoberta — mas nenhum dos dois é barreira de SO.

## Alternativas rejeitadas

- **Subprocesso por componente com seccomp**: não resolve o acesso ao
  filesystem sem namespaces, e introduz custo e complexidade desproporcionais à
  Fase 1.
- **Criptografar arquivos de componentes e decifrar na ativação**: fantasia de
  segurança — a chave estaria no mesmo processo; e destruiria a legibilidade
  que é o ponto do repositório.
- **Declarar que "a instrução no prompt basta"**: explicitamente proibido pelo
  escopo ("não considero uma instrução textual dizendo 'ignore os outros
  arquivos' como implementação suficiente").

## Referências

`CORE/personal_setup/execution.py`, `CORE/personal_setup/loader.py`,
`TESTS/test_isolation.py`, `DOCUMENTATION/LIMITATIONS.md` §1 e §9.
