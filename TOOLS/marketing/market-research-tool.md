# Market Research Tool (demonstration tool)

```personal-setup:metadata
spec_version: "1.0.0"
id: tool.marketing.market-research-tool
name: Market Research Tool
type: tool
category: marketing
description: "Returns audience signals (segment hints, common objections) for a product category. Offline demonstration implementation."
version: "0.1.0"
status: stable
capabilities: [market-research, web-search]
tags: [marketing, research, tool]
keywords: [pesquisa, audience, público, publico, sinais, signals, mercado]
dependencies: []
permissions:
  grants: [component:read, tools:execute, network:http]
activation:
  mode: dependency
entrypoints:
  mcp:
    - name: market_research_tool
      description: "Return audience signals for a category and question."
      input_schema:
        type: object
        additionalProperties: false
        required: [category, question]
        properties:
          category:
            type: string
            minLength: 2
            maxLength: 60
          question:
            type: string
            minLength: 3
            maxLength: 200
          depth:
            type: integer
            minimum: 1
            maximum: 3
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Demonstration tool. Its handler is registered by the runtime test harness
(`RUNTIME/handlers.py`) and returns a **fixed, offline fixture**. It does not
touch the network — that is honest: this is a fixture, not a research engine.

## Usage

`market_research_tool(category="curso online de violão", question="principais objeções")`

## Output

```json
{
  "category": "...",
  "segments": ["..."],
  "objections": ["..."],
  "sources": ["fixture://demo"]
}
```

## Limitations

Offline fixture. Replace with a real implementation before relying on it.
