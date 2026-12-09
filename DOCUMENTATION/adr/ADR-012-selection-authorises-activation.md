# ADR-012 — Selection is the authorisation for activation

**Status:** accepted · **Date:** 2026-12-09 · **Supersedes:** nothing · **Related:** ADR-008, ADR-009

## Context

ADR-009 closed the "forgeable receipt" hole: activation required a discovery
receipt minted by the runtime. That was necessary but not sufficient, because the
check lived in the wrong layer:

- `McpFacade.ps_activate` checked that each id had been **presented** by a
  discovery (`execution.discovered_components`);
- `Execution.activate` checked nothing of the sort.

The consequences, all reproduced before this decision:

1. **Library and CLI bypass.** `execution.activate(["agent.marketing.copywriter"])`
   with *zero* discovery succeeded, loaded three components (including
   dependencies) and made their instructions readable — under the restrictive
   host policy.
2. **Rejected candidates were activatable.** Discovery presented a component,
   selection refused it for missing permissions, and activation then loaded it
   anyway: selection was advisory, not authoritative.
3. **Discovery was treated as consent.** Being *shown* a candidate was enough to
   obtain it, which collapses stage 3 (selection) and stage 4 (activation) — the
   separation the architecture is built on.

A security decision that only one of three entry points performs is not a
decision; it is a convention.

## Decision

**Activation is refused unless selection chose the component**, and the check
lives in `Execution`, below every surface:

- `Execution` keeps two runtime-owned sets:
  - `discovered_components` — presented by a discovery in this execution (audit
    and error-explanation only, authorises nothing);
  - `selected_components` — chosen by a `select()` in this execution (**the**
    authorisation set).
- `Execution.activate` calls `_require_selected` **before** availability and
  permission checks, so a refusal cannot be used as an oracle ("does this
  component exist / is it enabled / what does it need?").
- Two distinct codes, because they mean different things:
  - `ACTIVATION_WITHOUT_DISCOVERY` — no discovery ever presented the id;
  - `COMPONENT_NOT_SELECTED` — presented but not selected (including "selection
    rejected it").
- Required and conditional **dependencies** are still loaded by the resolver.
  That is the runtime widening the scope on its own authority, through the same
  atomic operation, and is journalled as `kinds` per node.
- `deactivate` removes the component from `selected_components`: re-activation
  is a new decision, never a reused one.
- There is no argument, no environment variable and no facade flag that widens
  the set. `test_the_gate_cannot_be_disabled_by_an_argument` and
  `test_no_environment_waiver_re_opens_the_gate` fix that.

## Consequences

- The MCP facade's own discovered-set check is now redundant as a *gate* (kept as
  a cheaper, earlier refusal with a better message).
- `ps_activate` and `execution.activate` now return the same code for the same
  attack; `test_mcp_gate_and_library_gate_agree` asserts it.
- Every caller must run `discover → select → activate`. Hosts that used the
  library as "load these files for me" lose that shortcut — deliberately: that
  shortcut was the bypass.
- Scenario C and D in the demo had to gain an explicit `select` step, which is
  itself the evidence that the previous demonstrations were exercising the
  bypassed path.
