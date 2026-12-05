# Paid Traffic Workflow (demonstration workflow)

```personal-setup:metadata
spec_version: "1.0.0"
id: workflow.marketing.paid-traffic-campaign
name: Paid Traffic Campaign
type: workflow
category: marketing
description: "Optional sequence for a paid campaign: research, copy, creative plan, launch checklist. A reference, not a mandatory pipeline."
version: "0.1.0"
status: stable
capabilities: [campaign-planning, advertising]
tags: [marketing, workflow, campaign]
keywords: [campanha, campaign, tráfego pago, trafego pago, paid traffic, anúncio]
agents: [agent.marketing.copywriter, agent.marketing.market-researcher]
skills: [skill.marketing.direct-response-copywriting]
dependencies:
  - id: agent.marketing.copywriter
    kind: required
    reason: "Campaigns need copy."
  - id: agent.marketing.market-researcher
    kind: optional
    reason: "Needed only if the brief has no audience definition yet."
permissions:
  grants: [component:read]
activation:
  mode: agent
owner: personal-setup
created: 2025-12-01
updated: 2025-12-05
```

## Overview

A workflow in Personal Setup is **optional documentation of a sequence an agent
may choose to follow**. Nothing in the runtime enforces it. It is a capability
like any other; an agent is free to compose its own path.

## Suggested steps

1. Market research (optional).
2. Copy per channel.
3. Creative plan: formats and dimensions.
4. Launch checklist: tracking, budget, guardrails.

## Note

This file exists to prove that `workflow` components participate in discovery
and dependency resolution exactly like agents and skills.
