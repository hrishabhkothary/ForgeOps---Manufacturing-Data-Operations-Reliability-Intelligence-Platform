# 00 — Project Overview

## Executive summary

Brand owners that outsource manufacturing depend on data they do not produce themselves. Every device built by a
contract manufacturer generates production events — kitting, placement, assembly, firmware flash, test, quality
check, packaging — that must reach the brand owner's systems completely, on time and in the agreed format. When that
data is missing, late, duplicated or malformed, inventory is wrong, traceability breaks, shipments cannot be trusted
and recalls cannot be scoped.

**ForgeOps** is a working platform for the team that keeps this data reliable — the *manufacturing data operations*
function. It combines three things that are usually spread across separate tools:

1. **ForgeOps Core** — operational dashboards, a manufacturing data explorer with full serial/batch/lot traceability,
   incident and support-request management with SLAs, structured root cause analysis and a data-quality engine.
2. **PartnerSync** — the integration layer: partner data arrives over REST polling, CSV/JSON files, signed webhooks,
   scheduled batch jobs and an event stream; every record is validated against a versioned schema, failures are
   quarantined in a dead-letter queue with retries, schema changes are detected and proposed automatically, and
   reconciliation proves whether partner and internal figures agree.
3. **ResolveIQ** — an investigation copilot that uses only approved, read-only tools (SQL diagnostics, integration
   logs, runbooks, health checks) and produces findings that each cite their evidence, plus hypotheses,
   recommendations, an RCA draft and a stakeholder update. It runs without any AI provider (deterministic offline
   engine) or with a live Claude model, and is also available to AI clients through the Model Context Protocol.

Everything runs locally on Windows with PostgreSQL, uses entirely synthetic data for fictional companies, and is
covered by automated unit, integration and end-to-end tests.

## The industry problem

A brand owner (here the fictional *Helioform Electronics*) works with several electronics manufacturing services
(EMS) partners. Each partner runs its own manufacturing execution system (MES) and sends data in its own way:

| Partner (fictional) | Facilities | How data arrives |
|---|---|---|
| Kestrel Assembly Group (KAG) | Penang, Ho Chi Minh City | REST API that ForgeOps polls |
| Altamira Circuit Works (ACW) | Guadalajara, Monterrey | Daily CSV export (drop folder / upload) |
| Nordhavn Device Systems (NDS) | Wroclaw, Brno | Signed webhooks (events, serial manifests, shipping notices) |
| Sundara Precision Assembly (SPA) | Chennai, Pune | Event stream plus daily JSON summaries |

Typical, recurring problems — all reproduced in the demo data:

- A partner changes its export layout without notice; every record is rejected and a facility "disappears".
- Partner APIs return bursts of errors; data arrives late or not at all.
- The same serial number is registered by two facilities because serial allocations overlap.
- Events are lost for part of a shift, so units appear unfinished.
- A shipping notice declares more units than were built.
- A station clock is wrong and test events are recorded before assembly.
- A stream connector stalls and data arrives hours late.

## Why it matters

- **Traceability** — regulators and quality teams must be able to answer "which units contain this component lot?"
  and "where is this serial number?" within minutes.
- **Inventory and finance** — completed and shipped quantities drive inventory, invoicing and planning.
- **Partner management** — disputes ("we sent it, you lost it") are settled with evidence, not opinions.
- **Speed of response** — an analyst who finds the cause in minutes instead of hours protects the downstream teams.

## Who uses ForgeOps

| Persona | Role in ForgeOps | Typical goals |
|---|---|---|
| Technical analyst (Manufacturing Data Operations) | `TECHNICAL_ANALYST` | Triage tickets, investigate with SQL and ResolveIQ, reprocess data, write RCAs |
| Operations lead / administrator | `ADMIN` | Approve RCAs and partner schema changes, manage users and SLAs, review the audit trail |
| Operations / planning stakeholder | `OPERATIONS_VIEWER` | Read dashboards and ticket status, run catalog SQL |
| Partner integration contact | `PARTNER_VIEWER` | See their own data quality and tickets, raise partner queries |
| AI client (for example Claude Code) | MCP service account | Call read-only investigation tools under audit |

## Operational challenges and how ForgeOps addresses them

| Challenge | ForgeOps approach |
|---|---|
| Heterogeneous partner interfaces | One pipeline for six channels, versioned schema registry per partner and record type, canonical data model |
| Silent data loss | Every inbound record is stored as received; invalid records are quarantined (never dropped) with the reason |
| Partner schema changes | Drift detection (missing/renamed/new fields, format changes), a schema version drafted from the drift on request, admin approval, bulk replay |
| Transient outages | Exponential backoff with jitter, `Retry-After`, dead-lettered pages, cursor not advanced, scheduled retries |
| Duplicates | Idempotency by event id and content hash; conflicting duplicates rejected; 13 data-quality rules |
| "Is the data complete?" | Four reconciliations with exception lists: partner totals, serial manifests, shipments, expected events |
| Slow investigations | 27 documented SQL investigations, ResolveIQ evidence gathering, runbooks, similar-ticket search |
| Accountability | SLA clocks with pause, escalation levels, RCA with evidence rules and approval, append-only audit log |
| AI risk | Read-only tools only, no autonomous writes, evidence validation, prompt-injection detection, full audit |

## The significance of each module

- **ForgeOps Core** is the *system of record* for operations: what was built, what is wrong, who is working on it
  and what was learned.
- **PartnerSync** is the *front door*: nothing enters the production tables without validation, and nothing that
  fails validation is lost.
- **ResolveIQ** is the *accelerator*: it performs the first hour of an investigation in seconds, but leaves every
  decision and every data change to a human with the right permissions.
- The **SQL Investigation Lab**, **data-quality engine**, **reconciliation** and **audit framework** connect the
  three: ResolveIQ calls the same SQL catalog, quality rules and reconciliation the analysts use; PartnerSync failures
  raise incidents in Core; every action in any module lands in one audit trail.

## Expected business value

Stated qualitatively — this is a demonstration platform, not a measured production deployment:

- Shorter time to understand a data problem, because evidence gathering is automated and repeatable.
- Fewer silent errors, because every rejected record is visible, explained and replayable.
- Faster, safer partner schema changes, through detection, proposal, approval and replay instead of manual fixes.
- Consistent, auditable incident handling with SLAs and structured RCAs.
- A safe pattern for adopting AI assistance in operations: evidence-cited, read-only, audited.

## What ForgeOps does not attempt to do

- It is **not** an MES or ERP: it does not plan or control production, and it never writes to partner systems.
- It does **not** use real company data; all organisations, products and people are fictional.
- It does **not** let AI change data, close tickets, approve schemas or run arbitrary SQL.
- It is **not** production-hardened for internet exposure: it is designed and tested for local operation
  (see [docs/13](13_Deployment_Guide.md) for what a production deployment would add). No cloud deployment has
  been performed.
- It does not include real-time streaming infrastructure (Kafka) or a log search engine; the event stream is
  simulated with a database-backed queue ([docs/14](14_Future_Roadmap.md) discusses extensions).

## Where to go next

- Install and run it: [12 — Beginner Installation and Setup Handbook](12_Beginner_Installation_and_Setup_Handbook.md)
- Understand the design: [02 — System Architecture](02_System_Architecture.md)
- See it solve problems: [Demonstration scenarios and sample RCAs](scenarios/Demonstration_Scenarios_and_Sample_RCAs.md)
