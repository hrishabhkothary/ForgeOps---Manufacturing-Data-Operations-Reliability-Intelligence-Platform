---
title: SOP - Escalating unresolved issues
category: Support
tags: escalation, sla, engineering, partner management
summary: When and how to escalate tickets, escalation levels and communication cadence.
---
# SOP - Escalating unresolved issues

## When to escalate
- The SLA *escalation threshold* has passed (SEV1 60 min, SEV2 4 h, SEV3 2 days, SEV4 7 days), or
- the fix needs another team (platform engineering, partner engineering, quality, serial planning), or
- the partner has not responded within the agreed time.

## How
1. Use **Escalate** on the ticket with a reason stating what is needed and from whom. The escalation level increases (max 3) and the event is recorded in the history.
2. Level 1: team lead / platform engineering. Level 2: partner integration manager / quality engineering. Level 3: operations management.
3. Send a stakeholder update (ResolveIQ can draft it) using the cadence for the severity: SEV1 every 30 min, SEV2 hourly, SEV3 every 4 h, SEV4 daily.

## Never
- Escalate without evidence attached.
- Close a ticket to "stop the clock" - use WAITING_FOR_PARTNER, which pauses the resolution SLA legitimately.
