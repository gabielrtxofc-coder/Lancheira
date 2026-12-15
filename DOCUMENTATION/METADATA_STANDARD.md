# Component Metadata Standard — `1.0.0`

Every Personal Setup component (agent, skill, tool, workflow, rule) is a Markdown
file whose first fenced block is its metadata. The metadata is the **only**
surface discovery is allowed to read.

---

## 1. Location and format

```markdown
# Human-readable title

```personal-setup:metadata
spec_version: "1.0.0"
id: skill.marketing.example
name: Example
type: skill
category: marketing
description: "One sentence: what this component does, for whom."
version: "0.1.0"
status: stable
capabilities: [example-capability]
tags: [marketing]
keywords: [exemplo, example]
permissions:
  grants: [component:read]
```

## Overview
...
```

Rules:

- the fence is exactly `personal-setup:metadata` on its own line, at column 0;
- the block must be valid YAML from the **supported subset** (§5);
- the closing fence is ` ``` ` at column 0;
- everything outside the block is free-form Markdown and is never parsed by the
  registry — the runtime only splits it on `## ` headings for `read(section=…)`.

---

## 2. Field reference

| Field | Required | Type | Notes |
|---|---|---|---|
| `spec_version` | ✅ | string `1.x.y` | metadata spec version |
| `id` | ✅ | string | globally unique; prefix must equal `type` |
| `name` | ✅ | string 2–80 | display name |
| `type` | ✅ | enum | `agent`, `skill`, `tool`, `workflow`, `rule` |
| `category` | ✅ | slug | `marketing`, `engineering`, `global`, … |
| `description` | ✅ | string 10–600 | metadata-only summary; no instructions here |
| `version` | — | semver | component version (default `0.1.0`) |
| `status` | — | enum | `stable` (default), `beta`, `deprecated`, `disabled` |
| `capabilities` | ✅ | slug[] ≥1 | atomic capability tokens — the discovery surface |
| `tags` | — | slug[] | coarse grouping |
| `keywords` | — | string[] | natural-language terms (EN/PT) for scoring only |
| `path` | derived | string | written by the registry builder; ignored if present |
| `skills` / `agents` / `workflows` / `tools` / `rules` | — | id[] | declared relationships; dangling refs warn |
| `dependencies` | — | object[] | see §3 |
| `compatibility` | — | object | `spec`, `agent_class[]`, `runtime_features[]` |
| `permissions` | ✅ | object | `grants[]`, `requires[]` — see §4 |
| `activation` | — | object | `mode`: `agent`/`dependency`/`advisory`; `load_policy`: `on-demand`/`eager` |
| `entrypoints` | — | object | `tools[]` (name, description, input_schema, output_schema), `cli[]` |
| `owner` | — | string | maintainer |
| `created` / `updated` | — | date `YYYY-MM-DD` | bookkeeping |

**Prohibited fields are a feature.** The schema is an allowlist: an unknown key
(`typo_field: true`) is a validation error, not a silent no-op.

### Identifier format

```
<type>.<category>.<slug>            agent.marketing.copywriter
<type>.<category>.<slug>.<slug>     skill.engineering.code-review (ilustrativo)
```

- lowercase, digits, `-` inside segments, `.` between segments;
- the first segment must match `type` (`agent.` for type `agent`);
- ids are immutable once referenced; renaming an id breaks dependents and is
  caught as `MISSING_DEPENDENCY`.

---

## 3. Dependencies

```yaml
dependencies:
  - id: skill.marketing.direct-response-copywriting
    kind: required
    reason: "Copy must follow this structure."
  - id: skill.marketing.audience-research  # ilustrativo
    kind: conditional
    when: "tasks:capability=market-research"  # condicional ilustrativo
    reason: "Only when the brief asks for research."
  - id: tool.marketing.audience-insights  # ilustrativo
    kind: optional
    reason: "Useful, but not needed to write."
```

| `kind` | Loaded | Detection |
|---|---|---|
| `required` | always, recursively | missing → `DEPENDENCY_MISSING`; cycle → `DEPENDENCY_CYCLE` |
| `conditional` | when `when` is true | `when` is mandatory; evaluated against task/execution context |
| `optional` | never automatically; on explicit justification | proposed in `optional_available` |

Condition grammar (no `eval`, no expressions beyond `&` conjunction):

```
tasks:intent=fix
tasks:capability=debugging
tasks:category=engineering
execution:active=agent.marketing.copywriter
flag:<name>
no-capability:web-search
no-tool:tool.marketing.audience-insights
```

---

## 4. Permissions

Grammar: `domain:action`, optionally ending in `*`.

| Domain | Examples | Granted by |
|---|---|---|
| `component` | `component:read`, `component:activate` | default profile |
| `filesystem` | `filesystem:read`, `filesystem:write`, `filesystem:delete` | builder/operator |
| `code` | `code:execute` | builder |
| `tools` | `tools:execute` | builder/operator |
| `network` | `network:http`, `web:search` | analyst/operator |
| `browser` | `browser:automate` | explicit only |
| `shell` | `shell:execute` | operator |
| `secret` | `secret:read` | explicit consent only |
| `task` | `task:intent` | default |
| `execution` | `execution:manage` | default |

Semantics:

- `grants` — what the component may do **once active**. Activation is refused
  unless the caller holds every grant.
- `requires` — permissions that must already be held with **explicit user
  consent** before activation. The runtime never synthesises consent; it returns
  `CONSENT_REQUIRED`.
- `grants` and `requires` may not overlap (validation error).
- Wildcards: `filesystem:*` covers `filesystem:read`; `*` covers everything.

---

## 5. Supported YAML subset

The metadata block is parsed by a dependency-free parser. Supported:

- nested mappings with 2-space indentation;
- sequences of scalars and of mappings (`- key: value`);
- flow sequences `[a, b]` and flow mappings `{a: 1}`;
- quoted (`"…"`, `'…'`) and unquoted scalars;
- booleans `true`/`false`, `null`/`~`, integers, floats;
- `|` and `>` block scalars (folded to a single string);
- `#` comments at line start or after whitespace.

Not supported: anchors/aliases, multi-document streams, tags, complex keys,
tabs for indentation. Anything outside the subset raises a parse error — the
block never degrades silently into a partial mapping.

---

## 6. Validation

```python
from personal_setup.metadata import validate_metadata, load_component_file

metadata, warnings = validate_metadata(raw_dict)   # raises MetadataValidationError
component = load_component_file(Path("SKILLS/.../x.md"))
```

Structural validation (JSON Schema `REGISTRY/schema/component.v1.schema.json`)
plus semantic validation:

| Check | Error message fragment |
|---|---|
| id prefix matches type | `id prefix must match type` |
| conditional dependency has `when` | `requires 'when'` |
| `when` only on conditional deps | `'when' only allowed for conditional dependencies` |
| no self-dependency | `cannot depend on itself` |
| no self-reference in relations | `component lists itself` |
| relation ids carry the right prefix | `must start with 'tool.'` |
| grants ⊄ requires | `are also required` |
| unique entrypoint names | `duplicate entrypoint names` |

Warnings (non-blocking):

- tool without `tools:execute` grant;
- tool without a `tools` entrypoint (advisory-only);
- optional dependency without `reason`;
- dangling relationship id;
- component outside its conventional directory.

---

## 7. Journal record format

`.runtime/journal.jsonl` and `.runtime/security.log.jsonl` (generated at
execution time under the repository's `.runtime/` directory, not versioned) are
append-only, one
JSON object per line:

```json
{"seq":12,"ts":"2025-12-05T19:25:41.123Z","monotonic_ns":...,"event":"components.activated","execution_id":"exec.1","requested":["agent.marketing.copywriter"],"activated":[...],"duplicates_prevented":1,"elapsed_ms":3.4}
```

| Event | Meaning |
|---|---|
| `execution.started` / `execution.closed` | scope lifecycle |
| `task.discovered` / `task.selected` | discovery and selection, with ids |
| `dependencies.planned` | dry-run resolution |
| `components.activated` / `deactivated` | activation bookkeeping |
| `component.read` / `imported` / `unloaded` | instruction access |
| `receipt.issued` | activation receipt (the runtime enforces these) |
| `tool.called` / `tool.failed` | tool invocations |
| `operation.denied` | refused operation (also in journal) |
| `security.denied` | refused operation, security log |
| `security.activation_failed` | blocked activation |
| `registry.rebuilt` / `registry.built_offline` / `registry.integrity_failure` | index lifecycle |
| `journal.corrupt_line` | unparseable line encountered while reading |

Free-text fields are sanitized: secrets redacted, control characters removed,
length capped. The journal is **not** a place for secrets or personal data.
