# 03 — Complete Module Documentation

One document per major module. Each follows the same twelve sections: purpose · problem · how it works · internal
components · input and output · database dependencies · API dependencies · interaction with other modules ·
business rules · how to use it · example workflows · implementation files.

| # | Module | One-line summary |
|---|---|---|
| 1 | [ForgeOps Core](01_ForgeOps_Core.md) | Dashboards, manufacturing explorer, incidents with SLAs, RCA |
| 2 | [PartnerSync](02_PartnerSync.md) | Partner ingestion, validation, DLQ, schema registry, monitoring, reconciliation |
| 3 | [ResolveIQ](03_ResolveIQ.md) | Evidence-based investigation copilot (offline or live LLM) and MCP server |
| 4 | [SQL Investigation Lab](04_SQL_Investigation_Lab.md) | 27 documented investigations and guarded ad-hoc SQL |
| 5 | [Authentication and RBAC](05_Authentication_and_RBAC.md) | Sign-in, tokens, 4 roles, 23 permissions, partner scoping |
| 6 | [Data Quality Engine](06_Data_Quality_Engine.md) | 13 rules, findings lifecycle, automatic incidents |
| 7 | [Audit Framework](07_Audit_Framework.md) | Append-only, tamper-resistant record of every action |
| 8 | [Reporting and Analytics](08_Reporting_and_Analytics.md) | KPIs, metric definitions, charts, exports, support analytics |

Deep-dive handbooks complement the module documents: [07 SQL Investigation Handbook](../07_SQL_Investigation_Handbook.md),
[08 PartnerSync Integration Handbook](../08_PartnerSync_Integration_Handbook.md),
[09 ResolveIQ and MCP Technical Handbook](../09_ResolveIQ_and_MCP_Technical_Handbook.md).
