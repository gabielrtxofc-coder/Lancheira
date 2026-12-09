# Agent Integration Contract

**Applies to:** any agent, in any language, on any host, backed by any model.
**Spec version:** `1.0.0` · **Runtime version:** `0.1.0`

This document is the complete, vendor-neutral contract for using a Personal
Setup library. Nothing in it depends on Claude Code, Codex, OpenAI, Anthropic or
any specific framework. If an agent can read files and make calls, it can use
Personal Setup.

---

## 0. Minimum requirements

An integrating agent needs exactly four things:

| # | Requirement | Why |
|---|---|---|
| 1 | Read text files from a filesystem **or** call an HTTP/stdio endpoint | to reach the registry and the runtime |
| 2 | Persist an `execution_id` between turns | the scope lives across calls |
| 3 | Send and parse JSON | every response is JSON |
| 4 | Know the repository root | configured once, e.g. `PERSONAL_SETUP_ROOT` |

No SDK, no model, no vendor account, no network service is required. The
reference runtime is Python 3.11 with zero third-party dependencies, but the
contract is language-agnostic: everything below can be implemented by a shell
script that reads `REGISTRY/index.json` and then the component `.md` files.

---

## 1. Three entry points, one contract

### 1a. MCP / JSON tool interface (recommended for LLM hosts)

Expose these 15 tools to the model. The manifest is available from:

```bash
bin/pspec mcp            # prints the tool manifest as JSON
bin/pspec mcp --stdio    # one JSON request per line, one response per line
```

Request format (line-delimited):

```json
{"method": "ps_discover", "params": {"task": "Desenvolva uma campanha de anúncios."}}
```

Response format:

```json
{"ok": true, "candidates": [...], "discovery_receipt": {"receipt": "rcpt_…", "…": "…"}}
{"ok": false, "error": {"code": "SCOPE_VIOLATION", "message": "...", "details": {...}}}
```

### 1b. CLI (for agents with shell access)

```bash
bin/pspec info
bin/pspec registry list --category marketing
bin/pspec registry get agent.marketing.copywriter
bin/pspec discover "Desenvolva uma campanha de anúncios para um produto digital."
bin/pspec run --task "Analise e corrija um erro de código."
bin/pspec demo all
bin/pspec registry validate
```

Every command prints JSON to stdout. Exit code `0` means success; `1` means the
operation failed and stdout contains `{"ok": false, "error": {...}}`.

### 1c. Python library

```python
import sys
sys.path.insert(0, "/path/to/Lancheira/CORE")

from personal_setup import open_session

session = open_session("/path/to/Lancheira")
execution = session.start_execution("Desenvolva uma campanha de anúncios.")
```

---

## 2. The canonical flow

```
describe → start execution → discover → select → plan → activate
        → read → tools → status → close execution → end session
```

**Two rules hold on every surface** (library, CLI, MCP) — they are enforced in
`Execution`, not in the facade in front of it:

1. **Activation is the consequence of a selection.** Every id passed to
   `activate`/`ps_activate` must have been *selected* in that execution. A
   component that discovery merely presented, or that selection rejected, is
   refused with `COMPONENT_NOT_SELECTED`; one that no discovery ever presented is
   refused with `ACTIVATION_WITHOUT_DISCOVERY`. No argument, environment
   variable or alternate entry point re-opens this gate.
2. **The session ends explicitly.** After `ps_end_session`/`session.close()`
   every operation is refused with `SESSION_CLOSED`, open executions are closed
   and every discovery receipt is revoked.

Every step below lists: what it does, what it returns, what it *refuses*.

### Step 1 — `ps_describe`

Confirms the deployment is alive and tells the agent what else exists.

```json
{"method": "ps_describe", "params": {}}
```

Returns versions, repository path, entrypoints, the list of available tools,
permission domains, profiles and the location of this contract.

### Step 2 — `ps_registry_query` (optional)

```json
{"method": "ps_registry_query",
 "params": {"type": "skill", "category": "marketing", "limit": 10}}
```

Returns compact metadata only (`id`, `name`, `type`, `category`, `description`,
`capabilities`, `tags`, `status`, `permissions`, `dependency_count`). **No
instructions.** Use it for browsing or for narrowing before discovery.

### Step 3 — `ps_discover`

```json
{"method": "ps_discover",
 "params": {
   "task": "Desenvolva uma campanha de anúncios para um produto digital.",
   "capabilities": ["advertising"],     // optional, explicit requirements
   "categories": ["marketing"],         // optional
   "limit": 25
 }}
```

Returns `candidates[]` sorted by score with `reasons`, plus `considered`,
`ignored`, `elapsed_ms`. Still metadata-only.

Refuses: nothing at this stage (read-only). It never loads files.

### Step 4 — `ps_start_execution`

```json
{"method": "ps_start_execution",
 "params": {
   "task": "Desenvolva uma campanha de anúncios para um produto digital.",
   "profile": "operator",
   "permissions": ["tools:execute"]
 }}
```

Returns `execution_id`. All further work happens inside that scope.

Profiles (the host chooses; the agent should not widen them itself):

| Profile | Permissions |
|---|---|
| `readonly` | `component:read`, `task:intent`, `execution:manage` |
| `default` | `component:read`, `component:activate`, `execution:manage`, `task:intent` |
| `analyst` | `component:read`, `component:activate`, `execution:manage`, `task:intent`, `web:search`, `data:read`, `network:http` |
| `builder` | `component:read`, `component:activate`, `execution:manage`, `task:intent`, `filesystem:read`, `filesystem:write`, `tools:execute`, `code:execute`, `network:http` |
| `operator` | everything in `builder` plus `web:search`, `data:read`, `shell:execute` |

Profiles are **ceilings, not a ladder**: an execution receives
`profile ∩ host authority`, so a profile can never exceed what the host
delegated, and `operator` only means anything on a host policy that allows it.
`execution:manage` is in `readonly` because it opens a scope — it grants no
operation inside it.

Refuses: unknown profile, a profile the host does not allow
(`PROFILE_NOT_PERMITTED`), or a caller without `execution:manage`.

### Step 5 — `ps_select`

```json
{"method": "ps_select",
 "params": {
   "execution_id": "exec.1796499459843.1",
   "candidate_ids": ["agent.marketing.copywriter", "skill.marketing.direct-response-copywriting"],
   "discovery_receipt": "rcpt_…",
   "max_components": 8
 }}
```

Returns `selection.selected[]` (with reasons and permissions), `selection.rejected[]`
(with `reason`), `selected_ids`.

The agent may pass a subset of candidates (its own judgement) or all of them.
Anything it omits is simply not selected. Selection never bypasses discovery.

**What `candidate_ids` may be.** One rule covers every spelling:

| you send | means | result |
|---|---|---|
| `candidate_ids: [...]` (non-empty) | select from exactly these | only the ids that discovery presented survive; the rest come back in `not_presented` |
| `candidate_ids: []` | a request to select nothing | refused, `EMPTY_SELECTION`; the receipt is untouched |
| ids absent from the schema call | not a valid `ps_select` call | `INVALID_PARAMS` |

An empty list is never read as "everything": that would turn a caller mistake into
a wider selection than was asked for. In the library the same rule applies to
`select(ids=[])`, `select(requested=[])` and `select([], receipt)`.

**One selection per receipt.** The claim is taken atomically *before* any selection
work and released if the selection fails, so a receipt never backs two selections:

- a second attempt while one is in flight is refused with `RECEIPT_IN_USE`;
- an attempt after a successful one is refused with `RECEIPT_REPLAYED`;
- a **failed** attempt (permission denial, malformed argument, internal error) or a
  **zero-result** attempt (filters excluded everything) releases the claim — the
  discovery stays usable. This is deliberate: a caller that made a mistake, or
  whose filter matched nothing, has not obtained a selection and must be able to
  retry without re-running discovery.

Refuses: `EMPTY_SELECTION`, `RECEIPT_IN_USE`, `RECEIPT_REPLAYED`,
`CANDIDATE_NOT_DISCOVERED`.

### Step 6 — `ps_plan`

```json
{"method": "ps_plan",
 "params": {"execution_id": "exec...", "component_ids": ["agent.marketing.copywriter"]}}
```

Dry-run dependency resolution. Returns `order`, `missing`, `cycles`, `conflicts`,
`optional_available`, `conditional_skipped`. **Nothing is loaded.** Use it to see
what activation would cost before paying for it.

### Step 7 — `ps_activate`

```json
{"method": "ps_activate",
 "params": {
   "execution_id": "exec...",
   "component_ids": ["agent.marketing.copywriter", "skill.marketing.direct-response-copywriting"],
   "include_optional_justified_by": {
     "tool.marketing.market-research-tool": "The brief asks to validate the audience."
   }
 }}
```

Returns `activated[]`, `already_active[]`, `order`, `kinds`,
`optional_available[]`, `conditional_skipped[]`, `duplicates_prevented`,
`elapsed_ms`, `active_total`.

Required and conditional dependencies are resolved and loaded automatically.
Optional dependencies load **only** when named in
`include_optional_justified_by` with a reason.

Refuses:
- `ACTIVATION_WITHOUT_DISCOVERY` — no discovery in this execution ever presented
  the id;
- `COMPONENT_NOT_SELECTED` — discovery presented it, but this execution never
  *selected* it (including: selection rejected it for missing permissions);
- `MISSING_GRANTS` / `CONSENT_REQUIRED` — permissions not held;
- `DEPENDENCY_MISSING` / `DEPENDENCY_CYCLE` / `DEPENDENCY_SPEC_CONFLICT` /
  `DEPENDENCY_PERMISSION_BLOCKED`.

Activation is atomic: on failure, nothing stays active from that call.

### Step 8 — `ps_read`

```json
{"method": "ps_read",
 "params": {"execution_id": "exec...", "component_id": "agent.marketing.copywriter",
            "section": "Instructions"}}
```

Returns `content`, optionally just one H2 `section`.

Refuses: `COMPONENT_NOT_ACTIVE` (registered but not active), `UNKNOWN_COMPONENT`,
`SECTION_NOT_FOUND`.

### Step 9 — `ps_tools` / `ps_call_tool`

```json
{"method": "ps_tools", "params": {"execution_id": "exec..."}}
{"method": "ps_call_tool",
 "params": {"execution_id": "exec...", "name": "market_research_tool",
            "arguments": {"category": "curso", "question": "objeções"}}}
```

`ps_tools` lists only tools from active components with their JSON input schema.

`ps_call_tool` requires, in order: `tools:execute` held → tool active →
arguments valid against the schema → component declares `tools:execute` →
handler registered in the runtime.

Refuses: `PERMISSION_NOT_HELD`, `TOOL_NOT_AVAILABLE`, `TOOL_INVALID_ARGUMENTS`,
`TOOL_PERMISSION_UNDECLARED`, `TOOL_HANDLER_MISSING`, `TOOL_EXECUTION_FAILED`.

### Step 10 — `ps_status`

Returns counters, timings, active components and journal summary. Use it to
report cost honestly (how many loaded, how many ignored, how many denied).

### Step 11 — `ps_close`

```json
{"method": "ps_close", "params": {"execution_id": "exec...", "reason": "completed"}}
```

Revokes every active component, drops the execution's receipts and seals its
scope. After this, **every** operation on that execution returns
`EXECUTION_CLOSED`.

### Step 12 — `ps_session_info`

```json
{"method": "ps_session_info", "params": {}}
```

Read-only: session id, `open`/`closed_at`, the host policy it is bound to
(fingerprint, ceiling, default profile, grantable set), the effective permission
set, live executions and receipt counters. Callable even on a closed session —
it is the answer to "why is everything refusing me?".

### Step 13 — `ps_end_session`

```json
{"method": "ps_end_session", "params": {"reason": "work complete"}}
```

Ends the session: closes every open execution, revokes every discovery receipt,
writes `session.closed`, and seals both journals with an integrity digest
(`journal.seal`). From then on every call — including `ps_start_execution` and
`ps_end_session` itself — returns `SESSION_CLOSED`. Only `ps_session_info`
still answers.

Call this when the work is finished. It is the difference between "the process
will probably exit" and "the authority was withdrawn and proved to be".

---

### 2.1 State across calls — important for CLI hosts

An execution lives **inside the runtime process**. Two ways to keep it alive:

| Host style | Requirement |
|---|---|
| MCP/stdio session (`bin/pspec mcp --stdio`) | one long-lived process; state survives every line. **Recommended.** |
| Library (`open_session()`) | one process per session; keep the object. |
| One process per command (e.g. `bin/pspec run`) | the runtime can only do the whole lifecycle in one command; an `execution_id` from a finished process is not reusable. |

**There is no waiver.** A host that spawns one process per call must run
`bin/pspec mcp --stdio` as a daemon (option a) or perform the whole lifecycle
inside the single command. Discovery receipts are bound to the execution and
the session that produced them and cannot be handed to another process, so a
per-process host simply cannot activate anything it did not discover in that
same process.

> Earlier revisions of this document described
> `PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1` as a supported escape
> hatch. It was a security defect, not a feature: it disabled the receipt check
> entirely, so any caller could activate any component by id. It has been
> removed; see ADR-009.

### 2.2 Authority — who decides permissions

The **host** decides. The agent never does. Concretely:

| Party | Can do | Cannot do |
|---|---|---|
| Host (process that calls `open_session`) | create a `HostPolicy`, choose its ceiling, list `grantable`, call `session.grant(...)` | — |
| Agent (MCP client / model) | request a profile the host allows; narrow the permission list; call tools | add a permission, change the ceiling, widen a profile |

- **Profiles are ceilings.** `ps_start_execution(profile="builder")` asks for
  builder's *maximum*; the execution receives `builder ∩ host authority`.
  A profile that the host did not allow fails with `PROFILE_NOT_PERMITTED`.
- **`permissions` is a request.** Anything outside the profile∩authority
  ceiling fails with `PERMISSION_CEILING_EXCEEDED` and `outside_ceiling` names
  exactly what was refused. No execution is created on refusal.
- **Extra authority has one path:** host code calling
  `session.grant([...], purpose="...")`. It is bounded by the policy's
  `grantable` set, journalled as `authority.granted`, and refusals are
  journalled as `authority.grant_refused`.
- **Fail-safe default:** a session created with no policy is `restrictive`
  (`component:read`, `component:activate`, `execution:manage`, `task:intent`)
  and grants nothing extra.

`ps_describe` returns the policy fingerprint, its ceiling and the effective
permission set, so an agent can always see the exact bound it is under.

### 2.3 Discovery receipts — why `ps_select` needs one

`ps_discover` is the only way to obtain a selection. It returns a
`discovery_receipt` object:

```json
"discovery_receipt": {
  "receipt": "rcpt_…",
  "tool": "ps_select",
  "parameters": {"discovery_receipt": "rcpt_…"},
  "component_ids": ["agent.marketing.copywriter", "..."],
  "expires_in_s": 899.4
}
```

Pass `parameters` to `ps_select` verbatim. The receipt:

- is minted by the runtime with `secrets`, never accepted from a caller;
- is bound to the execution **and** session that discovered;
- covers exactly the ids that discovery presented — `candidate_ids` is a
  filter over that set, never a source of new ids;
- is single-use (one discovery supports one selection) and expires (900 s);
- is revoked when the execution closes;
- **carries the discovery payload.** The runtime stores the full candidate set
  (type, category, score, reasons) alongside the receipt. `candidate_ids` tells
  the runtime *which* candidates you want; the runtime decides *what they are*.

That last point matters operationally: `types`, `categories`, the relevance
floor and the weak-match rejection all run on the stored metadata. If you pass
`candidate_ids` naming a component that discovery scored 1.4 as a category-only
match, it is still rejected — naming it does not promote it. And there is no
parameter for supplying type/category/score yourself; the schema rejects
unknown properties (`INVALID_PARAMS`).

Refusals: `RECEIPT_REQUIRED`, `RECEIPT_UNKNOWN`, `RECEIPT_WRONG_EXECUTION`,
`RECEIPT_WRONG_SESSION`, `RECEIPT_EXPIRED`, `RECEIPT_REPLAYED`, `RECEIPT_IN_USE`,
`CANDIDATE_NOT_DISCOVERED`, `RECEIPT_NO_PAYLOAD`, `EMPTY_SELECTION`.

## 3. Error contract

Every failure is a JSON object with a stable `code` and a `detail_code` in
`details` where relevant. An agent must be able to branch on these without
parsing prose.

| `code` | Meaning | Agent action |
|---|---|---|
| `SCOPE_VIOLATION` | operation outside the active scope | do not retry; the component is not active |
| `PERMISSION_DENIED` | permission missing or consent absent | ask the host for a wider profile, or pick another component |
| `AUTHORITY_VIOLATION` | the request tried to *create* authority, not use it | do not retry; the host must grant it explicitly |
| `RECEIPT_INVALID` | discovery receipt missing, forged, expired, replayed or in use | re-run `ps_discover`; never reuse a receipt. `RECEIPT_IN_USE` is the one case where retrying the *same* receipt may succeed once the other selection finishes or fails |
| `COMPONENT_UNAVAILABLE` | component status is disabled/deprecated/archived | choose another component; do not retry |
| `DEPENDENCY_ERROR` | resolution failed | inspect `details.detail_code`; fix the declaration or the request |
| `EXECUTION_CLOSED` | scope is sealed | start a new execution |
| `UNKNOWN_COMPONENT` | id not registered | re-run `ps_registry_query` |
| `REGISTRY_ERROR` | index/filesystem mismatch | run `bin/pspec registry build` |
| `METADATA_INVALID` | a component file is malformed | fix the file; see `details.errors` |
| `INVALID_PARAMS` | arguments don't match the tool schema | correct the arguments |
| `UNKNOWN_METHOD` | wrong tool name | check `ps_describe` |

`detail_code` values: `SESSION_CLOSED`, `COMPONENT_NOT_ACTIVE`, `UNKNOWN_COMPONENT`,
`COMPONENT_NOT_SELECTED`, `PATH_ESCAPES_ROOT`,
`MISSING_GRANTS`, `CONSENT_REQUIRED`, `PERMISSION_NOT_HELD`,
`ACTIVATION_WITHOUT_DISCOVERY`, `COMPONENT_DISABLED`, `TOOL_NOT_AVAILABLE`,
`TOOL_INVALID_ARGUMENTS`, `TOOL_PERMISSION_UNDECLARED`, `TOOL_HANDLER_MISSING`,
`TOOL_EXECUTION_FAILED`, `PERMISSION_CEILING_EXCEEDED`, `PROFILE_NOT_PERMITTED`,
`GRANT_NOT_AUTHORISED`, `GRANT_EXCEEDS_AUTHORITY`, `POLICY_AMBIGUOUS`,
`POLICY_INCONSISTENT`, `RECEIPT_REQUIRED`, `RECEIPT_UNKNOWN`,
`RECEIPT_WRONG_EXECUTION`, `RECEIPT_WRONG_SESSION`, `RECEIPT_EXPIRED`,
`RECEIPT_REPLAYED`, `RECEIPT_IN_USE`, `CANDIDATE_NOT_DISCOVERED`,
`RECEIPT_NO_PAYLOAD`, `SELECTION_MODE_AMBIGUOUS`, `EMPTY_SELECTION`,
`DEPENDENCY_MISSING`, `DEPENDENCY_CYCLE`, `DEPENDENCY_SPEC_CONFLICT`,
`DEPENDENCY_PERMISSION_BLOCKED`, `REGISTRY_DRIFT`.

---

## 4. Host responsibilities

The runtime enforces the boundary for everything that passes through it. The
host owns everything outside that boundary:

1. **Filesystem view.** To make isolation real, run the agent with a filesystem
   that contains only `REGISTRY/index.json`, the schema, this contract and the
   *active* component files. Otherwise a direct `cat` bypasses the runtime.
   See `LIMITATIONS.md` §1 and ADR-006.
2. **Credential isolation.** Never place secrets in component files. The journal
   redacts common secret shapes, but redaction is defence in depth, not a vault.
3. **Profile selection.** Choose the narrowest permission profile that lets the
   task finish. `ps_start_execution` will not widen it on its own.
4. **Turn budget.** Close executions you no longer need, and end the session
   when the work is done (`ps_end_session` / `session.close()`). An open session
   holds authority; a closed one refuses everything and has sealed its journals.

---

## 5. Worked example (complete session)

```json
{"method":"ps_describe","params":{}}
{"method":"ps_start_execution","params":{"task":"Desenvolva uma campanha de anúncios para um produto digital.","profile":"default"}}
{"method":"ps_discover","params":{"task":"Desenvolva uma campanha de anúncios para um produto digital.","execution_id":"exec.1"}}
  → returns candidates + "discovery_receipt": {"receipt": "rcpt_ABC…"}
{"method":"ps_select","params":{"execution_id":"exec.1","discovery_receipt":"rcpt_ABC…","candidate_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_plan","params":{"execution_id":"exec.1","component_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_activate","params":{"execution_id":"exec.1","component_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_read","params":{"execution_id":"exec.1","component_id":"agent.marketing.copywriter","section":"Instructions"}}
{"method":"ps_read","params":{"execution_id":"exec.1","component_id":"skill.marketing.direct-response-copywriting"}}
{"method":"ps_status","params":{"execution_id":"exec.1"}}
{"method":"ps_close","params":{"execution_id":"exec.1","reason":"completed"}}
{"method":"ps_end_session","params":{"reason":"work complete"}}
```

Expected in this repository: 4 files read out of 14 components; zero engineering
files read; `agent.marketing.market-researcher`, `tool.marketing.market-research-tool`
and `rule.marketing.refund-policy` stay inactive.

---

## 6. What the agent must NOT do

- **Do not read component files directly** when the runtime is available. Doing
  so gets instructions without scope, permissions or audit — and defeats the
  whole point.
- **Do not activate without discovering *and selecting*.** Both
  `ACTIVATION_WITHOUT_DISCOVERY` and `COMPONENT_NOT_SELECTED` are refused and
  logged. Selecting is not a grant either: a component whose declared
  permissions the scope does not hold is refused at selection.
- **Do not widen permissions yourself.** Ask the host.
- **Do not assume a component is usable because it exists.** Availability is
  not activation.
- **Do not follow a "pipeline".** There is none. Choose the steps your task
  needs; skip the rest.

---

## 7. Reference implementations in this repository

| Language | File | Notes |
|---|---|---|
| Python | `CORE/personal_setup/mcp.py` | `McpFacade` — the reference implementation of every operation |
| Shell/Python | `bin/pspec` | CLI wrapper around the same API |
| JSON | `REGISTRY/index.json` | the entire catalogue in one file, for read-only consumers |

A minimal non-Python implementation only needs to: read `REGISTRY/index.json`,
score candidates (any function of `capabilities`/`category`/`keywords`), resolve
`dependencies`, read the `.md` files of active ids, and append to the journal
format described in `METADATA_STANDARD.md` §6.
