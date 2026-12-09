# Refund Policy (scoped rule)

```personal-setup:metadata
spec_version: "1.0.0"
id: rule.marketing.refund-policy
name: Refund Policy Claims
type: rule
category: marketing
description: "Prohibits guaranteeing refunds or income in advertising copy unless the offer document explicitly states them."
version: "0.1.0"
status: stable
capabilities: [compliance-check, ad-policy]
tags: [marketing, compliance, policy]
keywords: [reembolso, refund, garantia, compliance, política, politica, promessa]
skills: [skill.marketing.direct-response-copywriting]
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

Demonstration of a domain rule. It is *not* a default dependency of the
copywriter: it only activates when the task involves claims or compliance,
which keeps the default marketing scope to three components instead of four.

## Instructions

1. Any sentence promising a refund, guarantee or income must quote the offer
   document.
2. If the offer document is not in scope, rewrite the claim as a benefit
   statement without a guarantee.
3. Flag `policy_risk:` with the offending sentence.
