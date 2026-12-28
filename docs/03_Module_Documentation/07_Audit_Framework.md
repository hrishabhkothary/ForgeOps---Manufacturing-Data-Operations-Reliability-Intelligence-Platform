# Module 7 — Audit Framework

## 1. Purpose

Keep a complete, tamper-resistant record of who did what, when, from where and with what result — for people,
background jobs, ResolveIQ and MCP clients alike.

## 2. Problem it solves

Operational and partner-facing decisions (schema approvals, data reprocessing, RCA approvals, access denials, AI tool
usage) must be explainable months later. Application logs rotate and can be edited; an audit trail must not.

## 3. How it works

- `record_audit(session, actor, action, …)` writes an audit row **in the same transaction** as the change it
  describes — if the change rolls back, so does its audit entry, so the log never claims something that did not
  happen.
- `record_audit_now(…)` writes in an **independent** transaction for events that must be kept even when the request
  fails: failed sign-ins, account lockouts, permission denials, failed batch files. It never raises.
- Details are passed through the masking function, so secrets that end up in details are replaced by `***MASKED***`.
  Corrected DLQ payloads are recorded by hash (before/after), not content.
- The database protects the table: `forgeops_app` has only INSERT and SELECT; triggers reject UPDATE, DELETE and
  TRUNCATE for **every** role, including the owner.

## 4. Internal components

`audit/service.py` (record, record-now, search), trigger function `forgeops_forbid_audit_mutation()` and triggers
`audit_logs_append_only` / `audit_logs_no_truncate` (migration 0001), `api/routers/audit.py`,
`ui/views/audit.py`.

## 5. Input and output

Input: calls from every service. Output: rows with `occurred_at`, `actor_user_id`, `actor_username`, `actor_role`,
`source` (UI, API, MCP, CLI, SYSTEM, RESOLVEIQ), `action`, `entity_type`, `entity_id`, `outcome` (SUCCESS, FAILURE,
DENIED), `request_id`, `client_ip`, `details` (JSONB); search results and summaries for administrators.

## 6. Database dependencies

`audit_logs` (indexes on time, actor, action, entity), the trigger function and two triggers.

## 7. API dependencies

`GET /api/v1/audit/logs` (filters: actor, action, entity type/id, outcome, source, date range; paging) and
`GET /api/v1/audit/summary` — both require `audit:read` (administrators).

## 8. Interaction with other modules

Every module calls it. The recorded actions are:

| Area | Actions |
|---|---|
| Identity | `auth.login`, `auth.logout`, `authz.denied`, `user.create`, `user.update` |
| Tickets and RCA | `ticket.create`, `ticket.update`, `ticket.assign`, `ticket.transition`, `ticket.note`, `ticket.evidence`, `rca.created`, `rca.updated`, `rca.status`, `sla.policy.update` |
| PartnerSync | `partnersync.ingest`, `partnersync.rest_push`, `partnersync.webhook`, `partnersync.webhook.test`, `partnersync.stream.simulate`, `partnersync.stream.process`, `partnersync.batch.run`, `partnersync.dlq.reprocess`, `partnersync.dlq.bulk_reprocess`, `partnersync.dlq.discard`, `partnersync.schema.propose`, `partnersync.schema.approve`, `partnersync.schema.reject`, `partnersync.simulator.update`, `partnersync.simulator.traffic`, `reconciliation.run`, `serial_allocation.create` |
| Data quality | `dq.run`, `dq.rule.update`, `dq.finding.update`, `dq.finding.verify` |
| SQL Lab and KB | `sqllab.execute`, `sqllab.adhoc.rejected`, `kb.reload` |
| ResolveIQ / MCP | `resolveiq.investigate`, `resolveiq.tool.<tool name>` (one per tool call) |

## 9. Important business rules

- Append-only for everyone; corrections are made by new entries, never by editing old ones.
- Every API request carries a request id (`X-Request-ID`), stored with the audit entry and present in error
  responses and log lines, so a user-reported error can be traced end to end.
- AI activity is attributable: web investigations run as the signed-in user with source RESOLVEIQ; MCP calls as
  `svc.resolveiq-mcp` with source MCP.
- Only administrators can read the audit log.
- The only way to remove audit rows is the explicitly confirmed full database reset (it drops every table).

## 10. How to use it

**Audit Logs** page (administrators): filter by actor, action, outcome, source and date; open a row to see its
details. API: `GET /api/v1/audit/logs?action=authz.denied&limit=50`.

## 11. Example workflows

- *Who approved this schema change?* Filter `action = partnersync.schema.approve`.
- *What did the AI look at?* Filter `source = RESOLVEIQ` (or MCP) — one entry per tool call with its arguments.
- *Suspicious access*: filter `outcome = DENIED` — every 403 is there with the endpoint and required permission.

## 12. Relevant implementation files

`forgeops/audit/service.py`, `forgeops/db/models/security.py` (`AuditLog`), migration
`forgeops/db/migrations/versions/0001_initial_schema.py` (triggers), `forgeops/db/privileges.py`,
`forgeops/api/routers/audit.py`, `forgeops/ui/views/audit.py`. Tests:
`tests/integration/test_database_integrity.py` (append-only for app and owner, no truncate),
`tests/integration/test_auth_rbac_audit.py::test_denied_access_is_audited`, ResolveIQ/MCP audit assertions.
