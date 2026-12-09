# Code Analysis Tool (demonstration tool)

```personal-setup:metadata
spec_version: "1.0.0"
id: tool.engineering.code-analysis-tool
name: Code Analysis Tool
type: tool
category: engineering
description: "Analyzes a code snippet for common defects (bare excepts, mutable defaults, shadowed names) and returns findings with line numbers."
version: "0.1.0"
status: stable
capabilities: [code-review, debugging, static-analysis]
tags: [engineering, analysis, tool]
keywords: [análise, analise, lint, análise de código, analise de codigo, review, static]
dependencies: []
permissions:
  grants: [component:read, tools:execute, filesystem:read]
activation:
  mode: dependency
entrypoints:
  mcp:
    - name: code_analysis_tool
      description: "Analyze Python source text and return findings."
      input_schema:
        type: object
        additionalProperties: false
        required: [code]
        properties:
          code:
            type: string
            minLength: 1
            maxLength: 20000
          strict:
            type: boolean
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Demonstration tool with a **real but tiny** implementation: a line-based
heuristic analyzer for Python. Registered by `RUNTIME/handlers.py`.

## Usage

`code_analysis_tool(code="def f(x=[]):\n    pass\n")`

## Output

```json
{"findings": [{"line": 1, "rule": "mutable-default", "severity": "warning"}], "lines": 2}
```

## Limitations

Heuristic, line-based. It is a demonstration of the *controlled invocation*
mechanism, not a linter.
