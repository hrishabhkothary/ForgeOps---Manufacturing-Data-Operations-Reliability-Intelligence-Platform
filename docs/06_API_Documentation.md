# 06 — API Documentation

- **Every endpoint** (method, path, summary, required permission, request schema with field constraints) is listed
  in the generated [API endpoint reference](reference/api_endpoint_reference.md) — 101 operations in 14 groups.
- **Interactive documentation** is served by the running API: Swagger UI at http://127.0.0.1:8000/docs and ReDoc
  at http://127.0.0.1:8000/redoc; the OpenAPI document at http://127.0.0.1:8000/openapi.json.
- **Postman**: import `postman/ForgeOps.postman_collection.json` (all operations, example bodies, token capture,
  webhook signing script).

The examples below were captured from a running instance (identifiers and dates differ with your seed and anchor
date).

## 1. Conventions

| Topic | Convention |
|---|---|
| Base URL | `http://127.0.0.1:8000` (`FORGEOPS_API_BASE_URL`); all functional endpoints under `/api/v1` |
| Format | JSON in and out (`Content-Type: application/json`); uploads use `multipart/form-data`; sign-in uses the OAuth2 password form (`application/x-www-form-urlencoded`) |
| Time | ISO-8601 with UTC offset (`2026-12-26T09:00:00Z`); dates `YYYY-MM-DD` |
| Identifiers | Business identifiers in paths: `FOPS-INC-001025`, `DQF-001006`, `DLQ-001071`, `ING-001093`, `REC-…`, `SQLR-…`, `RIQ-…`, `B-04-261226-L01`, serials |
| Lists | `limit` (bounded per endpoint) and `offset`; many list endpoints return `{"total": n, "items": [...]}` |
| Request id | Every response has `X-Request-ID` (you may send your own, 6–64 safe characters); it appears in errors, logs and audit entries |
| Security headers | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` |
| CORS | Only the UI origins (`FORGEOPS_CORS_ORIGINS`) |

## 2. Authentication

### 2.1 Users (bearer tokens)

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/login `
         -ContentType 'application/x-www-form-urlencoded' `
         -Body @{ username = 'analyst'; password = 'ForgeOps-Demo-2026!' }
$h = @{ Authorization = "Bearer $($login.access_token)" }
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/auth/me -Headers $h
```

Equivalent with curl (from PowerShell use `curl.exe`):

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/api/v1/auth/login -d "username=analyst&password=ForgeOps-Demo-2026!"
```

Response `200`:

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5...(truncated)",
  "token_type": "bearer",
  "expires_at": "2026-12-28T07:48:00.979579Z",
  "user": {
    "username": "analyst", "full_name": "Priya Raman", "role": "TECHNICAL_ANALYST",
    "partner_id": null, "partner_code": null, "is_active": true, "is_service_account": false,
    "permissions": ["dashboard:read", "dq:manage", "dq:read", "dq:run", "incidents:read", "incidents:write",
                    "kb:read", "manufacturing:read", "partnersync:ingest", "partnersync:read",
                    "partnersync:reprocess", "rca:read", "rca:write", "reconciliation:read",
                    "reconciliation:run", "resolveiq:use", "sqllab:adhoc", "sqllab:catalog"]
  }
}
```

Tokens expire after `FORGEOPS_JWT_EXPIRE_MINUTES` (60). `POST /api/v1/auth/logout` revokes the token immediately.
Five failed sign-ins lock the account for 15 minutes (`401`, code `account_locked`). The permission each endpoint
needs is listed in the [endpoint reference](reference/api_endpoint_reference.md); the role matrix is in
[Authentication and RBAC](03_Module_Documentation/05_Authentication_and_RBAC.md).

In **Swagger UI**, click *Authorize*, enter username and password in the OAuth2 form, and every *Try it out* call is
sent with the token.

### 2.2 Partner REST push (API key)

```powershell
python -m forgeops.cli partner-credentials --partner KAG      # prints the derived api_key and webhook_secret
$body = @{ record_type = 'PRODUCTION_EVENT'; source_name = 'kag-push'; records = @(@{ eventId = 'KAG-EV-...'; site = 'FAC-01'; ... }) } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/partnersync/partners/KAG/records `
  -Headers @{ 'X-Partner-Api-Key' = '<api_key>' } -ContentType 'application/json' -Body $body
```

A missing or wrong key → `401`. Only partners with a REST integration can push.

### 2.3 Partner webhooks (HMAC signature)

`POST /api/v1/partnersync/webhooks/{partner_code}` with header
`X-ForgeOps-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(webhook_secret, "<t>.<raw body>")>`.
The timestamp must be within 5 minutes (replay protection); a body that was already received is acknowledged and
ignored. The Postman collection contains a pre-request script that signs the request. Signature codes:
`signature_missing`, `signature_malformed`, `signature_expired`, `signature_invalid` (all `401`).

## 3. Error responses

All errors use one envelope; no stack traces or internal details are ever returned (they are in `logs\api.log`,
correlated by `request_id`).

| Status | `code` examples | When |
|---|---|---|
| 401 | `authentication_failed`, `invalid_token`, `token_expired`, `account_locked`, `signature_invalid` | Missing/invalid token or partner credential |
| 403 | `permission_denied` | Role lacks the permission (`details.required_permission`), or a human-only action |
| 404 | `not_found` | Unknown identifier — or an object outside a partner viewer's scope (existence is not revealed) |
| 409 | `invalid_transition`, `conflict` | State machine violation, approved RCA edited, duplicate schema version, already reprocessed |
| 422 | `request_validation_failed`, `validation_failed`, `query_rejected` | Invalid body/query, business validation, rejected ad-hoc SQL |
| 500 | `internal_error` | Unexpected error (generic message + request id) |
| 502 | `external_service_error` | Live AI provider failure when fallback is disabled |

Examples (captured):

```json
// 401 - no token
{"error": {"code": "authentication_failed", "message": "Not authenticated - sign in to obtain a bearer token",
           "details": {}, "request_id": "c92c30e3285d4262"}}

// 403 - operations viewer calling ad-hoc SQL
{"error": {"code": "permission_denied", "message": "Your role (OPERATIONS_VIEWER) is not allowed to perform this action",
           "details": {"required_permission": "sqllab:adhoc"}, "request_id": "69257900249f4b17"}}

// 409 - invalid ticket transition
{"error": {"code": "invalid_transition",
           "message": "Cannot move FOPS-INC-001000 from INVESTIGATING to NEW. Allowed: ESCALATED, RESOLVED, WAITING_FOR_PARTNER",
           "details": {}, "request_id": "8f339d8d17d0443a"}}

// 422 - body validation
{"error": {"code": "request_validation_failed", "message": "The request is invalid",
           "details": {"problems": [{"field": "title", "message": "String should have at least 5 characters"},
                                    {"field": "description", "message": "Field required"}]},
           "request_id": "ccbf560204484f08"}}

// 422 - SQL guard
{"error": {"code": "query_rejected", "message": "Only SELECT / WITH / EXPLAIN statements are allowed",
           "details": {}, "request_id": "8ef3061ce643454e"}}
```

## 4. Endpoint groups and typical calls

| Group | Base path | Highlights |
|---|---|---|
| Health | `/api/v1/health`, `/health/ready` | Public liveness; readiness reports database, schema revision, demo data, LLM provider |
| Authentication | `/api/v1/auth` | `login`, `logout`, `me` |
| Dashboard | `/api/v1/dashboard` | `overview?start=&end=&partner_code=&facility_code=`, `metric-definitions` |
| Manufacturing | `/api/v1/manufacturing` | partners, facilities, lines, products, work-orders, batches, `batches/{n}`, `devices/{serial}`, events, shipments, `component-lots/{lot}/trace` |
| Incidents & RCA | `/api/v1/incidents` | list/search, create, detail, patch, transition, assign, notes, evidence, escalate, metrics, sla-at-risk, sla-policies, `{n}/rca` GET/PUT, `{n}/rca/status`, `{n}/rca/report.md` |
| Data quality | `/api/v1/data-quality` | rules, runs, findings, verify, raise incident, trends |
| PartnerSync | `/api/v1/partnersync` | integrations + timeseries, runs, schema-drift, schemas (propose, from-drift, approve, reject), uploads, partner push, webhooks, pull, stream simulate/process, webhook test, batch run, DLQ (list, detail, reprocess, discard, reprocess-batch), simulator config |
| Reconciliation | `/api/v1/reconciliation` | types, runs (POST/GET), `runs/{uid}`, preview |
| SQL Lab | `/api/v1/sqllab` | queries, `queries/{id}`, `queries/{id}/execute`, adhoc, runs |
| ResolveIQ | `/api/v1/resolveiq` | status, tools, sample-questions, investigations (POST/GET), detail, save-rca-draft, attach |
| Knowledge base | `/api/v1/kb` | articles (search `q`), `articles/{slug}`, reload |
| Audit | `/api/v1/audit` | logs (filters), summary — administrators |
| Administration | `/api/v1/admin` | users, roles, SLA policies, system information — administrators |
| Partner API simulator | `/simulator/{partner}/v2/production-events` | The simulated Kestrel API (partner API key as bearer) |

### Example — run an SQL investigation

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/sqllab/queries/SQL-01/execute -Headers $h `
  -ContentType 'application/json' -Body '{"parameters": {}}'
```

```json
{
  "query_id": "SQL-01",
  "title": "Completed and scrapped units by partner and facility",
  "columns": ["partner_code", "partner_name", "facility_code", "city", "completed_units", "scrapped_units", "scrap_rate_pct"],
  "rows": [["SPA", "Sundara Precision Assembly", "FAC-08", "Pune", 59, 0, 0.0],
           ["ACW", "Altamira Circuit Works", "FAC-04", "Monterrey", 53, 0, 0.0]],
  "row_count": 8, "truncated": false, "duration_ms": 57, "run_uid": "SQLR-001061",
  "parameters": {"start_date": "2026-11-16", "end_date": "2026-11-29"},
  "plan": null, "plan_summary": null, "notes": []
}
```

Omitted parameters take their documented defaults (relative to the data reference date). Add `"explain": true` to
receive the `EXPLAIN (ANALYZE, BUFFERS)` plan and its summary; add `"ticket_number"` to attach the run to a ticket.

### Example — create, move and resolve a ticket

```powershell
$t = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/incidents -Headers $h -ContentType 'application/json' -Body (@{
  title = 'Kestrel events for FAC-01 arriving late'; description = 'Events arrive about two hours after production.'
  ticket_type = 'INCIDENT'; category = 'DATA_SYNC'; severity = 'SEV2'; partner_code = 'KAG'; facility_code = 'FAC-01' } | ConvertTo-Json)
$n = $t.ticket_number      # e.g. FOPS-INC-001031, status NEW, SLA due dates set
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/incidents/$n/transition" -Headers $h -ContentType 'application/json' -Body '{"to_status":"INVESTIGATING"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/incidents/$n/transition" -Headers $h -ContentType 'application/json' `
  -Body '{"to_status":"RESOLVED","resolution_code":"PARTNER_FIXED","resolution_notes":"Connector restarted by the partner."}'
```

A ticket in the list response (abridged):

```json
{
  "ticket_number": "FOPS-PQY-001025", "ticket_type": "PARTNER_QUERY",
  "title": "Facility 04 production data from 29 Nov missing in ForgeOps",
  "category": "DATA_SYNC", "severity": "SEV3", "priority": "P2", "status": "NEW", "source": "PARTNER_PORTAL",
  "partner_code": "ACW", "facility_code": "FAC-04", "escalation_level": 0,
  "response_due_at": "...", "resolution_due_at": "...",
  "sla": {"response": "MET", "resolution": "ON_TRACK", "remaining_minutes": 4316.3, "paused_minutes": 0.0,
          "escalation_due": false}
}
```

### Example — investigate with ResolveIQ

```powershell
$inv = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/resolveiq/investigations -Headers $h `
  -ContentType 'application/json' -Body (@{ question = 'Facility 04 production data from yesterday is missing. Investigate.'; ticket_number = 'FOPS-PQY-001026'; mode = 'offline' } | ConvertTo-Json)
$inv.report.findings | Select-Object confidence, evidence_refs, statement
```

The response contains `investigation_uid`, `mode`, `tool_calls` (one per tool, with evidence reference) and
`report` (`summary`, `findings`, `hypotheses`, `recommendations`, `evidence`, `rca_draft`, `stakeholder_update`,
`warnings`, `injection_flags`, `disclaimer`). `GET /api/v1/resolveiq/status` tells you which engine is active
(no secrets are returned):

```json
{"configured_provider": "offline", "live_available": false, "model": null, "effort": null, "api_key_in_env": false,
 "credential_note": "Offline deterministic engine active - no external calls, no API key needed.",
 "fallback_to_offline": true, "server_side_fallbacks": true, "max_tool_rounds": 10}
```

### Example — upload a partner file

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/api/v1/partnersync/uploads -H "Authorization: Bearer $($login.access_token)" `
  -F "partner_code=ACW" -F "file=@data\demo\ACW_FAC-03_20261224_replay_events.csv"
```

Response: the ingestion outcome — `run_uid`, `status` (`COMPLETED`, `COMPLETED_WITH_ERRORS`, `FAILED`, `DUPLICATE`),
`received`, `accepted`, `rejected`, `duplicate`, `dlq_uids`, `drift`, `error_counts`, `incident_number`, `message`.

## 5. Readiness probe

```json
GET /api/v1/health/ready
{"status": "ready",
 "checks": {"database": "ok", "schema_revision": "0002", "demo_data_loaded": true, "llm_provider": "offline",
            "configuration_problems": 0},
 "version": "1.0.0"}
```
