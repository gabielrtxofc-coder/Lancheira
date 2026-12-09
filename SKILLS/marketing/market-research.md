# Market Research (demonstration skill)

```personal-setup:metadata
spec_version: "1.0.0"
id: skill.marketing.market-research
name: Market Research
type: skill
category: marketing
description: "Framework for segmenting an audience, collecting objections and mapping competitors with cited sources."
version: "0.1.0"
status: stable
capabilities: [market-research, audience-analysis]
tags: [marketing, research]
keywords: [pesquisa, pesquisa de mercado, persona, público, publico, segmento, concorrência]
dependencies:
  - id: rule.global.context-economy
    kind: required
permissions:
  grants: [component:read]
activation:
  mode: dependency
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

Demonstration skill for the research branch.

## Instructions

1. Define the segment by problem, not demographics alone.
2. Collect at least three verbatim objections when sources allow.
3. Map two competitors on: promise, price positioning, proof.
4. Every factual line carries a source; anything else is `assumption:`.

## Checklist

- [ ] Segments defined by problem
- [ ] Objections are verbatim or labelled assumption
- [ ] Competitors compared on the same three axes
- [ ] Sources recorded
