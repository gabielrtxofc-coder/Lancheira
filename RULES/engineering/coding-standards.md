# Coding Standards (scoped rule)

```personal-setup:metadata
spec_version: "1.0.0"
id: rule.engineering.coding-standards
name: Coding Standards
type: rule
category: engineering
description: "Baseline code standards for demonstration engineering tasks: small diffs, explicit errors, no silent excepts, tests for every fix."
version: "0.1.0"
status: stable
capabilities: [coding-standards, code-review]
tags: [engineering, standards]
keywords: [padrão, padrao, standards, estilo, lint, testes, tests, diff]
skills: [skill.engineering.ponytail-debugging]
dependencies: []
permissions:
  grants: [component:read]
activation:
  mode: agent
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Demonstration of an engineering rule.

## Instructions

1. Every fix ships with a test that fails before and passes after.
2. No `except:` without a narrow exception type and a logged reason.
3. A diff should be readable in one screen or carry a written justification.
4. Public functions get a docstring stating inputs, outputs and failure modes.
