# 13 — Deployment Guide

> **Status, stated plainly:** ForgeOps has been deployed and verified **locally on Windows 11** (Python 3.12.10,
> PostgreSQL 19.0). The Docker files were written but **not built or run** (Docker was not available on the
> development machine). **No cloud deployment has been performed.** The production and cloud sections below are
> guidance for a future deployment, not a description of something that exists.

## 1. Local development deployment (tested)

| Step | Command | Notes |
|---|---|---|
| Prepare | `.\scripts\setup.ps1 -CreateDatabase` | venv, pinned dependencies, `.env`, roles and databases, migrations, folders, knowledge base |
| Demo data | `.\scripts\seed_demo_data.ps1` | Idempotent |
| Run | `.\scripts\start.ps1` | API on 127.0.0.1:8000, UI on 127.0.0.1:8501, background processes, logs in `logs\` |
| Check | `.\scripts\verify.ps1` | 15 checks incl. MCP stdio |
| Stop | `.\scripts\stop.ps1` | Stops only the processes `start.ps1` started |
| Upgrade | `stop.ps1` → update code → `python -m pip install -r requirements-dev.txt` → `python -m forgeops.cli migrate` → `start.ps1` → `verify.ps1` | See the release SOP |

Everything binds to `127.0.0.1`: the application is not reachable from other computers.

## 2. Production configuration considerations

| Area | Recommendation |
|---|---|
| Environment | `FORGEOPS_ENV=production` — demo seeding is refused, the default demo password is reported as a configuration problem, and the sign-in page stops showing demo hints |
| Users | Create real accounts (`/api/v1/admin/users` or *System Settings*), disable or remove demo users, use strong passwords; consider SSO (roadmap) |
| Secrets | Generate new values for every secret; keep them in a secret store (Azure Key Vault, AWS Secrets Manager, HashiCorp Vault) and inject them as environment variables — never commit `.env` |
| Token lifetime | Keep `FORGEOPS_JWT_EXPIRE_MINUTES` short (default 60); rotating `FORGEOPS_JWT_SECRET` signs everyone out |
| Partner credentials | All webhook secrets and API keys derive from `FORGEOPS_PARTNER_MASTER_SECRET`; rotating it rotates every partner at once — coordinate with partners (per-partner rotation is a roadmap item) |
| CORS | `FORGEOPS_CORS_ORIGINS` = the exact UI origin(s) |
| Logging | `FORGEOPS_LOG_FORMAT=json` for log shipping; `FORGEOPS_LOG_LEVEL=INFO`; logs are already secret-masked |
| AI | Decide explicitly whether live mode is allowed (`FORGEOPS_LLM_PROVIDER`), who pays for API usage, and whether data may be sent to the provider under your data-handling policy; keep `FORGEOPS_LLM_FALLBACK_TO_OFFLINE=true` for resilience |
| Scheduler | Run the batch job in one place only: either `FORGEOPS_SCHEDULER_ENABLED=true` in a single API instance, or a separate `python -m forgeops.cli batch-ingest --interval 300` process |

## 3. Environment variables

All settings are documented in `.env.example`. The most important groups:

| Group | Variables |
|---|---|
| Runtime | `FORGEOPS_ENV`, `FORGEOPS_LOG_LEVEL`, `FORGEOPS_LOG_FORMAT` |
| Database | `FORGEOPS_DB_HOST`, `_PORT`, `_NAME`, `_TEST_NAME`, `_OWNER_USER/_PASSWORD`, `_APP_USER/_PASSWORD`, `_READONLY_USER/_PASSWORD` |
| API / security | `FORGEOPS_API_HOST`, `_API_PORT`, `_API_BASE_URL`, `_UI_PORT`, `_CORS_ORIGINS`, `_JWT_SECRET`, `_JWT_EXPIRE_MINUTES`, `_MAX_FAILED_LOGINS`, `_LOCKOUT_MINUTES` |
| Demo data | `FORGEOPS_DEMO_USER_PASSWORD`, `FORGEOPS_SEED` |
| PartnerSync | `FORGEOPS_PARTNER_MASTER_SECRET`, `_INBOUND_DIR`, `_SCHEDULER_ENABLED`, `_SCHEDULER_INTERVAL_SECONDS`, `_PARTNER_SIMULATOR_ENABLED` |
| SQL Lab | `FORGEOPS_SQL_STATEMENT_TIMEOUT_MS`, `FORGEOPS_SQL_MAX_ROWS` |
| ResolveIQ | `FORGEOPS_LLM_PROVIDER`, `ANTHROPIC_API_KEY`, `FORGEOPS_ANTHROPIC_MODEL`, `_LLM_EFFORT`, `_LLM_MAX_TOKENS`, `_LLM_TIMEOUT_SECONDS`, `_LLM_MAX_TOOL_ROUNDS`, `_LLM_ENABLE_FALLBACKS`, `_LLM_FALLBACK_TO_OFFLINE` |
| MCP | `FORGEOPS_MCP_SERVICE_USERNAME`; `FORGEOPS_ENV_FILE` (alternative `.env` path) |

`python -m forgeops.cli check-config` validates them and prints a masked summary.

## 4. Database configuration

- Use a managed or dedicated PostgreSQL 15+ instance; create the roles with `scripts/sql/create_database.sql`
  (run by a DBA as superuser); run migrations only with the owner role.
- Network: allow only the application hosts in `pg_hba.conf` / firewall; require TLS (`sslmode=require` would be
  added to the connection URL — see roadmap).
- Keep the role settings from the bootstrap: read-only role `default_transaction_read_only=on`,
  `statement_timeout=20s`; app role `statement_timeout=60s`.
- Capacity at demo scale is trivial; for real volumes plan for `production_events` partitioning by month and
  routine `VACUUM (ANALYZE)` (autovacuum is sufficient initially).
- `SQL-26` (index usage statistics) helps confirm that indexes are used.

## 5. Application server setup

- **API:** Uvicorn behind a reverse proxy that terminates TLS (IIS with ARR, nginx, Caddy or a cloud load balancer).
  Run several workers for concurrency (`uvicorn forgeops.api.app:app --workers 4` on Linux, or several instances
  behind the proxy). Bind to localhost and let the proxy face the network.
- **UI:** Streamlit behind the same proxy (WebSocket support required), `FORGEOPS_API_BASE_URL` pointing to the API.
- **Process supervision:** a service manager (Windows service wrapper, systemd, container orchestrator) with restart
  on failure. Health probe: `GET /api/v1/health` (liveness) and `/api/v1/health/ready` (readiness).
- **MCP server:** runs on the AI user's workstation over stdio; do not expose it over a network without adding
  authentication (roadmap).

## 6. Security considerations

- TLS everywhere outside localhost; HSTS on the proxy.
- No rate limiting is implemented in the application (only login lockout): add it at the proxy for `/auth/login`,
  partner endpoints and ResolveIQ.
- Restrict `/docs` and `/redoc` in production if the API should not be self-documenting publicly.
- Audit log retention and export: the table is append-only; plan archival (for example monthly export to WORM
  storage) — deletion is intentionally impossible for the application roles.
- Review the MCP service account's scope: anyone who can run the MCP server with the `.env` file can read
  investigation data.
- Dependencies are pinned; refresh them deliberately and re-run the full test suite.

## 7. Containers (optional, untested)

```powershell
python -m forgeops.cli init-env                    # creates .env; also set POSTGRES_SUPERUSER_PASSWORD in it
docker compose up --build                          # PostgreSQL 17 + API (migrate, seed, serve) + UI
```

Ports are published on 127.0.0.1 only. The compose file overrides the database host and binds the services to all
interfaces inside their containers. **These files have not been executed**; expect to adjust them (for example the
PostgreSQL image version) on first use.

## 8. Cloud hosting options (not performed)

| Provider | API / UI | Database | Secrets |
|---|---|---|---|
| Microsoft Azure | Azure Container Apps or App Service (containers) | Azure Database for PostgreSQL – Flexible Server | Key Vault |
| AWS | ECS on Fargate or App Runner | Amazon RDS / Aurora PostgreSQL | Secrets Manager |
| Google Cloud | Cloud Run | Cloud SQL for PostgreSQL | Secret Manager |

Common requirements: private networking between app and database, TLS ingress, managed identities instead of static
keys where possible, log shipping, the bootstrap SQL run once by an administrator, migrations as a release step.

## 9. Backup and recovery

```powershell
# Logical backup (as the owner role; the password is asked for or read from PGPASSWORD / a pgpass file)
& "C:\Program Files\PostgreSQL\19\bin\pg_dump.exe" -h localhost -U forgeops_owner -d forgeops -F c -f forgeops_backup.dump

# Restore into an empty database created by the bootstrap script
& "C:\Program Files\PostgreSQL\19\bin\pg_restore.exe" -h localhost -U forgeops_owner -d forgeops --no-owner forgeops_backup.dump
```

For production use point-in-time recovery (WAL archiving / managed service backups), test restores regularly, and
back up `.env` (or the secret store) separately — without the secrets, partner signatures and tokens cannot be
validated. The demo data itself can always be regenerated deterministically (`seed` with the same seed and anchor).

## 10. Monitoring

- **Probes:** `/api/v1/health` and `/api/v1/health/ready` (database, schema revision, demo data, configuration
  problems).
- **Logs:** structured, secret-masked, one access line per request with duration and request id (`logs\api.log`).
- **Business monitoring is built in:** integration health (DOWN/STALE/DEGRADED), DLQ size, data-quality findings,
  SLA at risk — all on the Overview page and available through the API for external alerting.
- **To add for production:** metrics export (request rate, latency, error rate, DB pool), alerting on
  DOWN/STALE integrations and SLA breaches, log aggregation.

## 11. Future scaling strategy

1. Separate the ingestion workers (stream processor, batch job, DLQ retries) from the API process — the queue already
   uses `FOR UPDATE SKIP LOCKED`, so several workers can consume concurrently.
2. Replace the database-backed stream queue with a message broker (Kafka or similar) when volumes require it
   ([docs/14](14_Future_Roadmap.md)).
3. Partition `production_events` (and `api_request_logs`) by month; archive old partitions.
4. Add a read replica for the SQL Lab, dashboards and ResolveIQ (they already use a separate read-only engine, so
   pointing it to a replica is a configuration change).
5. Horizontal API scaling behind a load balancer (stateless JWT; the token denylist is in the database).
