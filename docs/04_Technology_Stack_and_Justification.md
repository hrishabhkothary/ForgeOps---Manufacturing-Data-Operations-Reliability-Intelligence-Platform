# 04 — Technology Stack and Justification

Exact versions are pinned in `requirements.txt` (runtime, 68 packages including transitive dependencies) and
`requirements-dev.txt` (+ test and lint tools), all verified together on Windows 11 with Python 3.12.10 and
PostgreSQL 19.0. Only technologies that are actually used are listed; Docker is marked as optional because its files
were written but never executed.

| Technology | Version | Role in ForgeOps |
|---|---|---|
| Python | 3.12.10 | Language for everything except the PowerShell scripts |
| FastAPI (+ Starlette) | 0.169.1 (1.11.2) | REST API, OpenAPI/Swagger, dependency injection |
| Uvicorn | 0.58.0 | ASGI server running the API |
| Pydantic / pydantic-settings | 2.14.4 / 2.16.4 | Validation of requests, documents, tool inputs; configuration |
| PostgreSQL | 19.0 (15+ supported) | Database |
| SQLAlchemy | 2.1.10 | ORM and SQL toolkit |
| Alembic | 1.20.1 | Schema migrations |
| psycopg (binary) | 3.3.11 | PostgreSQL driver |
| Streamlit | 1.69.0 | Web interface |
| Pandas (+ NumPy) | 3.1.2 (2.5.5) | Tabular data in the UI |
| Plotly | 7.3.0 | Charts |
| httpx | 0.29.0 | HTTP client (UI → API, REST polling, tests) |
| PyJWT | 2.15.1 | Access tokens |
| argon2-cffi | 25.1.0 | Password hashing |
| python-multipart | 0.0.37 | File uploads and the login form |
| anthropic (SDK) | 2.25.0 | Optional live LLM provider |
| mcp (official SDK) | 2.4.1 | Model Context Protocol server |
| pytest / pytest-cov | 9.2.0 / 7.1.0 | Tests and coverage |
| ruff | 0.17.8 | Lint and formatting |
| PowerShell 5.1 | Windows built-in | Automation scripts |
| Git | — | Version control |
| Docker / Compose | optional, **not executed** | Container packaging path |

---

### Python 3.12
- **What:** general-purpose programming language.
- **Why selected:** the strongest ecosystem for data engineering, APIs and AI SDKs; the target audience reads it.
- **Function / where:** all application code (`forgeops/`), tests, CLI.
- **Communication:** runs the API (Uvicorn), the UI (Streamlit) and the MCP server as separate processes.
- **Appropriateness:** typed (PEP 604 unions, `StrEnum`), fast enough for this workload, excellent PostgreSQL support.
- **Benefits:** one language end to end; type hints + ruff keep the code consistent.
- **Limitations:** CPU-bound work is single-core per process (not an issue at this scale).
- **Alternatives:** Java/Spring (heavier for a local demo), Node.js (weaker data tooling). 3.13/3.14 were not chosen
  because the pinned scientific packages were verified on 3.12.

### FastAPI (with Starlette)
- **What:** asynchronous-capable Python web framework built on Starlette and Pydantic.
- **Why:** typed request/response models, automatic OpenAPI and Swagger UI, dependency injection that expresses
  authentication and permissions declaratively (`Depends(require(Permission.X))`).
- **Function / where:** `forgeops/api/` — 13 routers, 101 operations, middleware, error handlers.
- **Communication:** receives HTTP from the UI, Postman and partners; calls the service layer in-process.
- **Appropriateness:** the API is the single enforcement point for every rule.
- **Benefits:** validation errors and documentation for free; easy testing with `TestClient`.
- **Limitations:** synchronous SQLAlchemy calls run in the thread pool (fine for local concurrency).
- **Alternatives:** Flask (no built-in validation/OpenAPI), Django REST Framework (heavier ORM coupling).

### Uvicorn
- **What:** ASGI server. **Why:** the standard production-grade server for FastAPI. **Where:** `python -m forgeops.cli
  serve-api`, `start.ps1`, and in-thread in the UI tests. **Communication:** HTTP on 127.0.0.1:8000.
  **Benefits:** fast, simple. **Limitations:** a single process here; production would run several workers behind a
  proxy. **Alternatives:** Hypercorn, Gunicorn with Uvicorn workers (Linux).

### Pydantic and pydantic-settings
- **What:** data validation using type hints; settings loaded from environment/.env.
- **Why:** one validation model for API requests, RCA documents, schema field specifications, ResolveIQ tool inputs
  and configuration; `SecretStr` keeps secrets out of logs and `repr`.
- **Where:** `api/schemas.py`, `core/rca.py`, `partnersync/schema_registry.py`, `resolveiq/tools.py`, `config.py`.
- **Benefits:** precise error messages; JSON Schema generation (used for the API docs and the LLM output schema).
- **Limitations:** validation cost on very large payloads (bounded by size limits).
- **Alternatives:** marshmallow, attrs + cattrs.

### PostgreSQL
- **What:** open-source relational database.
- **Why:** the investigation features need serious SQL: window functions, recursive CTEs, range types (`int8range`
  for serial allocations), JSONB (raw partner payloads), full-text search (tickets and runbooks), `date_bin`,
  `percentile_cont`, `FOR UPDATE SKIP LOCKED` (stream queue), `EXPLAIN (ANALYZE, BUFFERS)`, roles with column
  grants, triggers.
- **Where:** everything persistent; three roles (owner, app, read-only).
- **Communication:** psycopg over TCP (localhost:5432).
- **Appropriateness:** the database enforces least privilege, immutability and integrity independently of the code.
- **Benefits:** correctness guarantees (constraints), powerful analytics, free.
- **Limitations:** single-node here; no partitioning needed at demo scale.
- **Alternatives:** SQLite (no roles, weaker SQL), MySQL (weaker range/JSON/FTS features), SQL Server (licence, less
  portable).

### SQLAlchemy 2
- **What:** Python SQL toolkit and ORM.
- **Why:** typed declarative models (`Mapped[...]`), explicit sessions and transactions, raw SQL with `text()` where
  hand-written SQL is clearer (catalog, analytics), one engine per database role.
- **Where:** `db/models/` (44 tables), `db/session.py`, every service.
- **Benefits:** the models also drive Alembic autogeneration and the generated schema documentation.
- **Limitations:** ORM overhead for bulk loads — the seeder uses Core `insert()` in 5,000-row chunks instead.
- **Alternatives:** psycopg with hand-written SQL only (no migrations integration), Django ORM, SQLModel.

### Alembic
- **What:** migration tool for SQLAlchemy. **Why:** versioned, reviewable schema changes with upgrade/downgrade.
  **Where:** `forgeops/db/migrations/` — `0001` (initial schema, sequences, audit triggers), `0002` (RCA author for
  separation of duties); privileges re-applied after each migration (`env.py`). **Benefits:** a test proves models
  and migrations describe the same schema. **Limitations:** autogenerate needs review (triggers/sequences were added
  by hand). **Alternatives:** Flyway, Liquibase, raw SQL scripts.

### psycopg 3 (binary)
- **What:** PostgreSQL driver. **Why:** modern, maintained, supports server-side parameter binding and the binary
  wheel needs no compiler on Windows. **Limitations:** stricter typing of NULL parameters (handled with explicit
  `CAST(:x AS type)`). **Alternatives:** psycopg2 (legacy), asyncpg (async only).

### Streamlit
- **What:** Python framework for data applications.
- **Why:** data-heavy screens (tables, charts, forms) built quickly in the same language; role-aware multipage
  navigation (`st.navigation`); testable with `AppTest`.
- **Where:** `forgeops/ui/` (13 pages plus the sign-in page).
- **Communication:** pure HTTP client of the API (bearer token per user) — no database access.
- **Benefits:** fast iteration; good fit for an internal operations console.
- **Limitations:** re-runs the script on every interaction; less layout control than a SPA framework; not designed
  for very high concurrency.
- **Alternatives:** React/Next.js (more work, second language), Dash, server-rendered templates.

### Pandas (with NumPy)
- **What:** tabular data library. **Why:** convenient shaping of API results for Streamlit tables and Plotly charts.
  **Where:** UI views. **Limitations:** not used for heavy computation (that stays in SQL). **Alternatives:** Polars,
  plain lists of dicts.

### Plotly
- **What:** interactive charting library. **Why:** hover tooltips, zoom, consistent styling via one theme function
  (`ui/theme.py`), native Streamlit support. **Where:** Overview, Manufacturing, Integrations, Data Quality, SQL Lab.
  **Limitations:** large figures are heavy in the browser (data is aggregated first). **Alternatives:** Altair,
  Matplotlib (static).

### httpx
- **What:** HTTP client. **Why:** one client for the UI → API calls, the Kestrel REST poller (with
  `MockTransport` for the in-process partner simulator) and tests. **Benefits:** timeouts, transports, sync API.
  **Alternatives:** requests (no transport abstraction for the simulator).

### PyJWT and argon2-cffi
- **What:** JSON Web Tokens; Argon2 password hashing. **Why:** standard, auditable primitives — HS256 tokens with
  issuer, audience, expiry and `jti` (revocation), Argon2id (memory-hard, recommended for password storage).
  **Where:** `security/`. **Limitations:** symmetric signing key shared by the API only (fine for one service).
  **Alternatives:** OAuth2/OIDC provider (for SSO — see roadmap), bcrypt.

### python-multipart
- **What:** form/multipart parser required by FastAPI for file uploads and the OAuth2 password form.
  **Where:** `/partnersync/uploads`, `/auth/login`.

### Anthropic Python SDK (optional live mode)
- **What:** official client for the Claude API.
- **Why:** ResolveIQ's live engine uses the Messages API with tool use, adaptive thinking, a JSON-schema output
  format and server-side refusal fallbacks; typed exceptions allow precise error handling and an offline fallback.
- **Where:** `resolveiq/providers/anthropic_provider.py` (default model `claude-opus-5-5`).
- **Communication:** HTTPS to the Anthropic API — only when `FORGEOPS_LLM_PROVIDER=anthropic`.
- **Benefits:** the platform remains fully functional without it; credentials come from `ant auth login` or
  `ANTHROPIC_API_KEY`.
- **Limitations:** usage is billed separately (not included in Claude subscriptions); network dependency; output must
  be validated (it is).
- **Alternatives:** a hosted agent service (not chosen: tools must run locally against the database with ForgeOps'
  own audit and permission checks); other model providers (the provider interface allows adding one).

### Large language models (concept)
- **Why:** turning heterogeneous evidence into a coherent explanation is a language task. **How used safely:**
  read-only tools, evidence validation, no autonomous actions, injection defences, labelled output, offline
  equivalent. **Limitation:** models can be wrong — every finding must cite evidence and humans make every change.

### MCP — official Model Context Protocol Python SDK
- **What:** open protocol (and SDK) that lets AI clients discover and call tools.
- **Why:** makes ResolveIQ's tools available to Claude Code and other MCP clients without new code — the server
  wraps the same `execute_tool` implementation.
- **Where:** `resolveiq/mcp_server.py` (`MCPServer`, stdio transport, read-only tool annotations).
- **Limitations:** stdio only (local); runs as one service account.
- **Alternatives:** a bespoke HTTP tool API (non-standard), streamable HTTP MCP transport (future, needs auth).

### REST APIs (architectural style)
- **Why:** universal, tool-friendly (Swagger, Postman), stateless with bearer tokens. All ForgeOps functionality is
  available over REST under `/api/v1`; errors use one envelope. **Alternatives:** GraphQL (overkill for these
  task-oriented endpoints), gRPC (poor browser/tool support).

### pytest, pytest-cov and ruff
- **What:** test framework, coverage plugin, linter/formatter. **Why:** fixtures for a real PostgreSQL test database,
  parametrisation, AnyIO support for MCP tests; ruff replaces several tools (flake8, isort, pyupgrade, bandit
  subset, black-compatible formatting). **Where:** `tests/`, `pyproject.toml`. **Alternatives:** unittest, flake8 +
  black + isort.

### PowerShell scripts
- **What:** Windows-native automation. **Why:** the target platform is Windows; no extra tools required.
  **Where:** `scripts/` (setup, create_database, seed_demo_data, start, stop, verify, reset_database).
  **Design rules:** never delete data or files (except the separate, confirmed reset); clear `[OK]/[WARN]/[FAIL]`
  output; every script has a Python CLI equivalent.

### Git
- **What:** version control. **Where:** the repository history (local commits during development). Secrets and
  runtime data are excluded by `.gitignore`.

### Docker and Docker Compose (optional, not executed)
- **What:** container packaging. **Status:** `Dockerfile`, `docker-compose.yml` and `docker/initdb/` are provided
  for a containerised run (PostgreSQL 17 image, API and UI containers) but **were not built or run** because Docker
  was not installed on the development machine. They are documented in [docs/13](13_Deployment_Guide.md) as an
  untested path. **Alternatives:** native installation (the tested path).

### Mermaid (documentation only)
- Text-based diagrams in the Markdown documentation (rendered by GitHub, VS Code extensions and most Markdown
  viewers). Not part of the running product.
