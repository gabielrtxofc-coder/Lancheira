# Ponytail Skill — minimal-change debugging (demonstration skill)

```personal-setup:metadata
spec_version: "1.0.0"
id: skill.engineering.ponytail-debugging
name: Ponytail Skill
type: skill
category: engineering
description: "Minimal-change discipline: reproduce first, change one thing, verify, then stop. Ties diagnosis to the smallest possible patch."
version: "0.1.0"
status: stable
capabilities: [debugging, root-cause-analysis, refactoring]
tags: [engineering, debugging, minimal-change]
keywords: [debug, bug, erro, minimal, reproduzir, reproduce, corrigir, fix, ponytail]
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

The name is deliberate: a ponytail is the smallest thing you can tie. The
skill teaches nothing about debugging tools — it constrains scope.

## Instructions

1. **Reproduce** before changing anything. No reproduction, no patch.
2. **One variable** at a time. A patch that changes two things proves nothing.
3. **Verify** with the reproduction, then with the test that missed the bug.
4. **Stop** when the reproduction passes. Do not refactor while fixing.

## Checklist

- [ ] Reproduction exists and fails
- [ ] Patch touches the minimum number of lines
- [ ] Reproduction passes after the patch
- [ ] A regression test now covers the case
