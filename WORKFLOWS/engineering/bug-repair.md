# Bug Repair Workflow (demonstration workflow)

```personal-setup:metadata
spec_version: "1.0.0"
id: workflow.engineering.bug-repair
name: Bug Repair
type: workflow
category: engineering
description: "Optional sequence for fixing a defect: reproduce, diagnose, patch, verify, regress. Advisory only."
version: "0.1.0"
status: stable
capabilities: [debugging, code-review, testing]
tags: [engineering, workflow, bugfix]
keywords: [bug, correção, correcao, fix, reparo, workflow, debugging]
agents: [agent.engineering.debugger, agent.engineering.developer]
skills: [skill.engineering.ponytail-debugging]
rules: [rule.engineering.coding-standards]
dependencies:
  - id: agent.engineering.debugger
    kind: required
    reason: "Diagnosis comes first."
  - id: agent.engineering.developer
    kind: required
    reason: "The patch is applied by the developer."
  - id: rule.engineering.coding-standards
    kind: required
    reason: "Every fix ships with a test."
permissions:
  grants: [component:read]
activation:
  mode: agent
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Advisory workflow. The runtime does not execute it; it is discovered and
selected like any other capability.

## Suggested steps

1. Reproduce the failure.
2. Diagnose the root cause.
3. Apply the smallest patch.
4. Verify with the reproduction.
5. Add a regression test.
