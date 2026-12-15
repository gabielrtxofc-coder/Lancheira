# ADR-013 — Session lifecycle: explicit revocation and sealed journals

**Status:** substituída em parte pelo [ADR-014](ADR-014-scope-simplification.md) · **Date:** 2026-12-09 · **Related:** ADR-005, ADR-009

> **Nota histórica (2026-12-14):** o ciclo de vida de sessões conversacionais
> (`session.close()`, `ps_end_session`, `ps_session_info`, `SESSION_CLOSED`)
> deixou o produto (ADR-014); o escopo com ciclo de vida é a **execução**
> (`execution.close()`). O selo de integridade do journal (item 3) permanece
> válido e implementado.

## Context

The Phase 1 audit listed "no session revocation" as an open gap and the previous
report described it only as a limitation. The code confirmed it:

- `PersonalSetupSession` had a `session_id` and no `close()`;
- `open_session()` captured the **first** session in a module global and never
  released it;
- discovery receipts were revoked per *execution*, never per *session*;
- the journals were append-only by convention, with no evidence a reader could
  check — editing an old line was undetectable.

"Revoke the session" therefore meant "hope the process exits".

## Decision

**A session is an object with an explicit lifecycle, and closing it is a
revocation, not a cleanup.**

1. `PersonalSetupSession.close(reason)`:
   - marks the session closed (from here on `_require_open` refuses
     `start_execution`, `get_execution`, `grant`);
   - closes every open execution (unloads components, revokes their receipts);
   - sweeps any receipt that outlived its execution;
   - writes `session.closed` with what was revoked;
   - seals both journals.
   Idempotent; usable as a context manager.
2. `McpFacade` exposes it as **`ps_end_session`**, and a closed session refuses
   every operation with `SESSION_CLOSED` — including `ps_start_execution` and
   `ps_end_session`. Only **`ps_session_info`** (new, read-only) still answers,
   so the agent can see *why* it is being refused.
3. `Journal.digest()` folds each record into a SHA-256 chain; `Journal.seal()`
   writes a `journal.sealed` line carrying the record count, last sequence and
   the chain. The file stays plain JSONL (ADR-005 is not violated): the seal is
   evidence, not encryption.
4. `open_session()` no longer keeps the *first* session forever; it holds the
   most recent one, and a closed session stays in that slot (an explicit
   `SESSION_CLOSED` is better than silently opening a new session behind the
   caller's back).

## Consequences

- The CLI ends its session in a `finally`, so `pspec run` leaves nothing open.
- Hosts must call `close()`; the runtime still has no inactivity timer, because
  that is host policy, not runtime authority. Documented in `LIMITATIONS.md §5.1`.
- The seal detects edit/removal/reordering **when the sealed digest is kept
  elsewhere**. A local attacker who rewrites both the journal and the seal is not
  detected by comparison — that needs external collection or a WORM sink, and is
  declared as a residual risk rather than papered over.
- `test_phase1_hardening.TestSessionLifecycle` and
  `TestJournalIntegrity` fix each property; the `verify_phase1` gates
  "session revocation (H2)" and "journal integrity (H5)" fail if they regress.
