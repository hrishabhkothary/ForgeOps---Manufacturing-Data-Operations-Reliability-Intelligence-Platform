# ForgeOps architecture (summary)

The complete architecture — diagrams, security model, data flows and module communication — is in
[docs/02_System_Architecture.md](docs/02_System_Architecture.md). This page is the one-screen summary for people
who open the repository.

```mermaid
flowchart LR
    Browser --> UI["Streamlit UI :8501"] --> API["FastAPI :8000"]
    Claude["MCP client"] --> MCP["ResolveIQ MCP server (stdio)"]
    Partners["Partners (simulated): REST, CSV, webhooks, stream"] --> API
    API --> S["Services: Core | PartnerSync | Data quality | SQL Lab | ResolveIQ | KB | Audit | Auth"]
    MCP --> S
    S --> DB[("PostgreSQL: owner / app / read-only roles")]
    S -. optional live mode .-> LLM["Anthropic API"]
```

| Decision | Choice | Why |
|---|---|---|
| Overall style | Modular monolith (one package, one API process, one UI process) | Simple local operation; clear module boundaries without distributed-system overhead |
| Backend | FastAPI + Pydantic | Typed request/response models, automatic OpenAPI/Swagger, dependency injection for auth |
| Data | PostgreSQL + SQLAlchemy 2 + Alembic | Strong SQL (window functions, ranges, JSONB, FTS), real constraints and roles, versioned migrations |
| Least privilege | Three database roles; read-only role for SQL Lab and AI | The database itself prevents writes and credential reads |
| UI | Streamlit, API client only | Fast to build data-heavy screens; no business logic or DB access in the UI |
| Integration | One validation pipeline for six channels; insert-only apply; DLQ | No record lost; idempotent; every failure explainable and replayable |
| AI | Approved read-only tools; offline engine; optional Anthropic provider with a manual tool loop; MCP server | Works without a key; every tool call audited; AI cannot change data |
| Audit | Append-only table protected by triggers | Tamper resistance independent of application code |
| Docs | Narrative docs + references generated from code | References cannot drift from the implementation (a test checks it) |

Directory map: `forgeops/` (application), `tests/` (unit, integration, e2e), `scripts/` (PowerShell automation),
`docs/` (documentation, `docs/reference` generated), `knowledge_base/` (runbooks loaded into the app),
`postman/` (API collection), `docker/` + `Dockerfile` + `docker-compose.yml` (optional, not executed).
