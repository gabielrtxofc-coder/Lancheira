# Context Economy (global rule)

```personal-setup:metadata
spec_version: "1.0.0"
id: rule.global.context-economy
name: Context Economy
type: rule
category: global
description: "Load only components justified by the current step; unload what you no longer use; never activate a category wholesale."
version: "0.1.0"
status: stable
capabilities: [context-management, selective-loading]
tags: [global, discipline, context]
keywords: [contexto, context, economia, selective, carregar, loading, escopo, scope]
dependencies: []
permissions:
  grants: [component:read]
activation:
  mode: dependency
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Global rule, shared by every agent. It is required by several components; the
runtime loads it exactly once per execution.

## Instructions

1. Activate a component only for the step you are about to execute.
2. Deactivate components whose step has finished (`ps_deactivate`).
3. Never activate a whole category to "have it available".
4. If two components provide the same capability, prefer the one already active.
5. Report what you did not use; it is part of the result.

## Not a pipeline

This rule does not prescribe an order of work. It constrains resource usage
only. The agent still decides how to execute the task.
