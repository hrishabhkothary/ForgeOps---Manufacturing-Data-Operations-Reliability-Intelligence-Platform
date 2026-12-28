# Module 1 — ForgeOps Core

## 1. Purpose

The operational system of record: what was produced, where every unit and component is, which problems are open,
who is working on them, how fast, and what was learned.

## 2. Problem it solves

Production data from several partners must be explorable as one consistent picture, and data problems must be
handled as accountable work items (with SLAs, evidence and root cause analysis) instead of e-mails and spreadsheets.

## 3. How it works

- **Manufacturing explorer** queries the canonical production model (facilities → lines → work orders → batches →
  devices → events; component lots and their genealogy; shipments) with partner scoping applied to every query.
- **Batch detail** compares *expected* stage events (7 per device, or 7 × partner-reported units when larger) with
  received events and lists missing stages and duplicate events.
- **Device trace** returns the device, its ordered events with a `sequence_ok` flag, its installed component lots
  and the recursive upstream lot genealogy (SQL-04 style `WITH RECURSIVE`).
- **Tickets** follow a validated state machine; every change writes a `ticket_activities` row and an audit entry.
  SLA due dates come from the ticket's severity policy; the SLA is *evaluated* (not stored) on every read, so states
  are always current.
- **RCA** documents are structured (ten sections, list sections validated as JSON), versioned on every save, and
  move through DRAFT → IN_REVIEW → APPROVED.

## 4. Internal components

| Component | File | Responsibility |
|---|---|---|
| Dashboard service | `forgeops/core/dashboard.py` | KPIs, trends, line performance, metric definitions |
| Manufacturing service | `forgeops/core/manufacturing.py` | Explorer queries, batch detail, device trace, lot trace |
| Incident service | `forgeops/core/incidents.py` | Ticket CRUD, state machine, assignment, notes, evidence, escalation, search, metrics |
| SLA rules | `forgeops/core/sla.py` | Default policies, severity suggestion, SLA evaluation with pause |
| RCA service | `forgeops/core/rca.py` | RCA document model, approval rules, workflow, Markdown rendering |
| UI pages | `forgeops/ui/views/overview.py`, `manufacturing.py`, `explorer.py`, `incidents.py`, `rca.py` | Screens |

## 5. Input and output

- **Input:** user actions (ticket forms, transitions, notes, RCA editor), events from other modules (auto incidents
  from PartnerSync and the data-quality engine), the canonical production data written by PartnerSync and the seeder.
- **Output:** dashboards and tables (CSV download), ticket detail with SLA status and history, RCA Markdown reports,
  audit entries, evidence links used by ResolveIQ.

## 6. Database dependencies

`regions`, `manufacturing_partners`, `facilities`, `production_lines`, `product_models`, `firmware_releases`,
`work_orders`, `production_batches`, `devices`, `production_events`, `component_lots`, `component_lot_genealogy`,
`device_components`, `shipments`, `shipment_lines`, `sla_policies`, `support_tickets` (FTS `search_vector`),
`incident_details`, `ticket_activities`, `ticket_evidence`, `rca_reports`; sequence `ticket_number_seq`.

## 7. API dependencies

`/api/v1/dashboard/*`, `/api/v1/manufacturing/*`, `/api/v1/incidents/*` (including `/rca`, `/rca/status`,
`/rca/report.md`). Full list: [API endpoint reference](../reference/api_endpoint_reference.md).

## 8. Interaction with other modules

- **PartnerSync** creates incidents (rejected runs) and supplies evidence (runs, DLQ entries, drift).
- **Data-quality engine** creates incidents for rules with *auto incident* (DQ-001, DQ-009) and links findings.
- **ResolveIQ** reads tickets (`search_incidents`, `get_incident_details`), drafts RCAs (`generate_rca_draft`) and,
  after human confirmation, saves a draft (`AuthoredBy.RESOLVEIQ_DRAFT`) or attaches itself as evidence.
- **SQL Lab** runs can be attached to tickets as evidence.
- **Audit** records every change.

## 9. Important business rules

| Rule | Detail |
|---|---|
| Ticket types | INCIDENT, SERVICE_REQUEST, DATA_CORRECTION, PARTNER_QUERY; numbers `FOPS-INC/REQ/DCR/PQY-NNNNNN` |
| Transitions | NEW → ASSIGNED/INVESTIGATING/ESCALATED/RESOLVED; ASSIGNED → INVESTIGATING/WAITING_FOR_PARTNER/ESCALATED/RESOLVED; INVESTIGATING → WAITING_FOR_PARTNER/ESCALATED/RESOLVED; WAITING_FOR_PARTNER → INVESTIGATING/ESCALATED/RESOLVED; ESCALATED → INVESTIGATING/WAITING_FOR_PARTNER/RESOLVED (and higher escalation levels); RESOLVED → CLOSED/INVESTIGATING (re-open); CLOSED is final |
| Human-only outcomes | RESOLVED and CLOSED are refused for automated sources (ResolveIQ, MCP, system jobs) |
| Resolution | Requires a resolution code (FIXED, DATA_CORRECTED, PARTNER_FIXED, CONFIGURATION_CHANGE, NO_FAULT_FOUND, DUPLICATE, WONT_FIX) and notes |
| SLA (defaults) | SEV1 15 min response / 4 h resolution / escalate after 1 h; SEV2 30 min / 8 h / 4 h; SEV3 4 h / 3 days / 2 days; SEV4 1 day / 10 days / 7 days (editable by administrators) |
| SLA states | MET / BREACHED (finished), ON_TRACK / AT_RISK (< 25 % of the window left) / PAUSED (waiting for partner, due time extended) |
| Escalation | Reason required; levels 1–3 |
| First response | Recorded on the first human action (assignment, note, transition) |
| Partner viewers | May create only PARTNER_QUERY tickets, always for their own partner; never see internal notes or evidence |
| RCA evidence rules | A CONFIRMED finding must cite evidence; cited references must exist; a CONFIRMED root cause needs a confirmed finding; a suspected/unresolved root cause needs an open preventive action; resolution required |
| RCA approval | IN_REVIEW → APPROVED only with `rca:approve` (administrators); approved RCAs are immutable (re-open creates a new version) |

## 10. How to use it

- **Overview** (all roles): KPIs and charts with filters for period, partner and facility.
- **Manufacturing Operations**: line performance and drill-down facility → batch → batch detail.
- **Production Data Explorer**: tabs *Device traceability*, *Production events*, *Batches*, *Work orders*,
  *Shipments*, *Component lot impact*.
- **Incident Management**: *Queue* (filters, full-text search, SLA badges) → select a ticket → *Change status*,
  *Assign*, *Add note* (internal or partner-visible), *Attach* evidence, *Escalate*; *Create ticket*;
  *SLA & performance*.
- **Root Cause Analysis**: choose a ticket, edit the sections, *Save draft*, *Submit for review*, (admin) *Approve
  RCA*, download Markdown.

## 11. Example workflows

1. *Trace a suspect component lot*: Explorer → *Component lot impact* → enter a lot → every downstream lot and the
   devices built with it, with their shipment status.
2. *Handle a partner query*: partner raises a PARTNER_QUERY → analyst assigns, investigates, sets
   WAITING_FOR_PARTNER while waiting (SLA paused), resolves with code and notes, adds a partner-visible note, closes.
3. *Major incident*: SEV1 created → escalated (levels 1–3 with reasons) → RCA drafted (by ResolveIQ or by hand) →
   reviewed and approved by an administrator → ticket closed.

## 12. Relevant implementation files

`forgeops/core/*.py`, `forgeops/api/routers/{dashboard,manufacturing,incidents}.py`, `forgeops/api/serializers.py`,
`forgeops/ui/views/{overview,manufacturing,explorer,incidents,rca}.py`, models in
`forgeops/db/models/{reference,production,support}.py`. Tests: `tests/unit/test_sla_rules.py`,
`tests/unit/test_business_rules.py`, `tests/integration/test_incident_rca_workflow.py`,
`tests/e2e/test_partner_data_incident_journey.py`.
