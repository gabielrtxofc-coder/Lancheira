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

Expose these 13 tools to the model. The manifest is available from:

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
{"ok": true, "candidates": [...], "discovered_at": "..."}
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
describe → registry query (optional) → discover → start execution
        → select → plan → activate → read → tools → status → close
```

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

| Profile | Grants |
|---|---|
| `readonly` | `component:read`, `task:intent` |
| `default` | + `component:activate`, `execution:manage` |
| `analyst` | + `web:search`, `data:read` |
| `builder` | + `filesystem:read`, `filesystem:write`, `tools:execute`, `code:execute` |
| `operator` | + `network:http`, `shell:execute` |

Refuses: unknown profile, or a caller without `execution:manage`.

### Step 5 — `ps_select`

```json
{"method": "ps_select",
 "params": {
   "execution_id": "exec.1796499459843.1",
   "candidate_ids": ["agent.marketing.copywriter", "skill.marketing.direct-response-copywriting"],
   "max_components": 8
 }}
```

Returns `selection.selected[]` (with reasons and permissions), `selection.rejected[]`
(with `reason`), `selected_ids`.

The agent may pass a subset of candidates (its own judgement) or all of them.
Anything it omits is simply not selected. Selection never bypasses discovery.

Refuses: empty candidate list (`EMPTY_SELECTION`).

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
- `ACTIVATION_WITHOUT_DISCOVERY` — the id never appeared in `ps_select` this session;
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

Revokes every active component and seals the scope. After this, **every**
operation on that execution returns `EXECUTION_CLOSED`.

---

### 2.1 State across calls — important for CLI hosts

An execution lives **inside the runtime process**. Two ways to keep it alive:

| Host style | Requirement |
|---|---|
| MCP/stdio session (`bin/pspec mcp --stdio`) | one long-lived process; state survives every line. **Recommended.** |
| Library (`open_session()`) | one process per session; keep the object. |
| One process per command (e.g. `bin/pspec run`) | the runtime can only do the whole lifecycle in one command; an `execution_id` from a finished process is not reusable. |

If a host insists on spawning one process per call, it must either (a) run
`bin/pspec mcp --stdio` as a daemon and talk to it, or (b) set
`PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION=1`, which waives the activation
receipts. The waiver is logged (`contract.receipts_waived`) and is **not**
recommended: it removes the guarantee that a component was discovered before use.

## 3. Error contract

Every failure is a JSON object with a stable `code` and a `detail_code` in
`details` where relevant. An agent must be able to branch on these without
parsing prose.

| `code` | Meaning | Agent action |
|---|---|---|
| `SCOPE_VIOLATION` | operation outside the active scope | do not retry; the component is not active |
| `PERMISSION_DENIED` | permission missing or consent absent | ask the host for a wider profile, or pick another component |
| `DEPENDENCY_ERROR` | resolution failed | inspect `details.detail_code`; fix the declaration or the request |
| `EXECUTION_CLOSED` | scope is sealed | start a new execution |
| `UNKNOWN_COMPONENT` | id not registered | re-run `ps_registry_query` |
| `REGISTRY_ERROR` | index/filesystem mismatch | run `bin/pspec registry build` |
| `METADATA_INVALID` | a component file is malformed | fix the file; see `details.errors` |
| `INVALID_PARAMS` | arguments don't match the tool schema | correct the arguments |
| `UNKNOWN_METHOD` | wrong tool name | check `ps_describe` |

`detail_code` values: `COMPONENT_NOT_ACTIVE`, `UNKNOWN_COMPONENT`,
`MISSING_GRANTS`, `CONSENT_REQUIRED`, `PERMISSION_NOT_HELD`,
`ACTIVATION_WITHOUT_DISCOVERY`, `TOOL_NOT_AVAILABLE`, `TOOL_INVALID_ARGUMENTS`,
`TOOL_PERMISSION_UNDECLARED`, `TOOL_HANDLER_MISSING`, `TOOL_EXECUTION_FAILED`,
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
4. **Turn budget.** Close executions you no longer need; do not accumulate open
   scopes.

---

## 5. Worked example (complete session)

```json
{"method":"ps_describe","params":{}}
{"method":"ps_discover","params":{"task":"Desenvolva uma campanha de anúncios para um produto digital."}}
{"method":"ps_start_execution","params":{"task":"Desenvolva uma campanha de anúncios para um produto digital.","profile":"operator"}}
{"method":"ps_select","params":{"execution_id":"exec.1","candidate_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_plan","params":{"execution_id":"exec.1","component_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_activate","params":{"execution_id":"exec.1","component_ids":["agent.marketing.copywriter","skill.marketing.direct-response-copywriting","workflow.marketing.paid-traffic-campaign"]}}
{"method":"ps_read","params":{"execution_id":"exec.1","component_id":"agent.marketing.copywriter","section":"Instructions"}}
{"method":"ps_read","params":{"execution_id":"exec.1","component_id":"skill.marketing.direct-response-copywriting"}}
{"method":"ps_status","params":{"execution_id":"exec.1"}}
{"method":"ps_close","params":{"execution_id":"exec.1","reason":"completed"}}
```

Expected in this repository: 4 files read out of 14 components; zero engineering
files read; `agent.marketing.market-researcher`, `tool.marketing.market-research-tool`
and `rule.marketing.refund-policy` stay inactive.

---

## 6. What the agent must NOT do

- **Do not read component files directly** when the runtime is available. Doing
  so gets instructions without scope, permissions or audit — and defeats the
  whole point.
- **Do not activate without discovering.** `ps_activate` will refuse, and the
  refusal is logged.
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
