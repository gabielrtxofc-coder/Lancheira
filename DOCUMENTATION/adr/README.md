# Architecture Decision Records

Decisões técnicas do Personal Setup. Cada ADR registra contexto, decisão,
consequências e alternativas rejeitadas — para que o raciocínio não fique
escondido no código ou em conversas.

| ADR | Título | Status |
|---|---|---|
| [001](ADR-001-metadata-embedded-in-markdown.md) | Metadados embutidos no Markdown do componente | aceita |
| [002](ADR-002-daemonless-versioned-index.md) | Índice daemonless, versionado, fail-closed em drift | aceita |
| [003](ADR-003-zero-dependencies.md) | Zero dependências externas; validador próprio | aceita |
| [004](ADR-004-deterministic-pluggable-discovery.md) | Descoberta determinística e plugável | aceita |
| [005](ADR-005-jsonl-append-only-journal.md) | Journal JSONL append-only com redação | aceita |
| [006](ADR-006-logical-isolation-boundary.md) | Isolamento lógico com fronteira declarada | aceita, refinada pelo ADR-014 |
| [007](ADR-007-mcp-facade-as-contract.md) | Fachada MCP como contrato independente de fornecedor | substituída pelo ADR-014 |
| [008](ADR-008-host-authority-policy.md) | Autoridade de permissão pertence ao host | aceita |
| [009](ADR-009-discovery-receipts.md) | Recibos de descoberta com identidade verificável | aceita |
| [010](ADR-010-discovery-payload-ownership.md) | O payload da descoberta pertence ao runtime | aceita |
| [011](ADR-011-atomic-receipt-claim.md) | Recibo reivindicado atomicamente, antes da seleção | aceita |
| [012](ADR-012-selection-authorises-activation.md) | Seleção é a autorização da ativação (imposta em `Execution`) | aceita |
| [013](ADR-013-session-lifecycle-and-journal-seal.md) | Ciclo de vida da sessão, revogação explícita e selo do journal | substituída em parte pelo ADR-014 |
| [014](ADR-014-scope-simplification.md) | Simplificação de escopo: biblioteca de capacidades, sem infraestrutura | aceita |

## Convenção

- Um ADR é imutável depois de aceito. Mudança de rumo gera um novo ADR que
  substitui o anterior (`Status: substitui ADR-00X`).
- Toda decisão que afeta a forma de uso (formato de metadados, contrato, modelo
  de permissões, isolamento) exige ADR.
- ADR não é tutorial: para uso, ver `../AGENT_CONTRACT.md` e
  `../Personal_Setup_Manual_Arquitetura_e_Operacao.md`.
