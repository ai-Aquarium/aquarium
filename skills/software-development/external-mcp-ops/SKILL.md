---
name: external-mcp-ops
description: Safely operate an adopted external solution's optional xa-<slug> MCP server with explicit read-vs-write approval boundaries and staging/prod guardrails.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [tools, hosting, external, mcp, security, approval]
    category: software-development
    related_skills: [external-solution-adopt, external-solution-ops, external-incident-triage]
---

# External MCP Ops

Use any adopted external solution's optional `xa-<slug>` HTTP MCP server safely
for diagnostics and approved operations.

## Security & Registration Contract

- **Public HTTPS only:** External MCP endpoints must use `https://` on a
  globally routable public host (localhost, RFC1918, link-local, and internal
  suffixes are rejected at adoption time).
- **Scoped bearer reference:** Any bearer credential reference must be scoped
  to `xa-<slug>` (e.g. `xa-<slug>` or `xa-<slug>-token`) and stored as a
  non-materialized `external-mcp-token` credential.
- **Prod enablement is explicit:** Newly promoted production external MCP
  endpoints start disabled until explicitly enabled via `/api/tools/<slug>/mcp`.

## Operating Rules

1. **Read-first by default:** Prefer read/inspect MCP tools (health, status,
   queue depth, metrics) during routine ops and incident triage.
2. **Confirm before state-changing MCP calls:** Before invoking any write,
   replay, purge, or user-visible action on a production `xa-<slug>` MCP
   endpoint, clearly state the target environment (`dev` vs `prod`), exact
   parameters, and expected impact, and obtain explicit owner approval.
3. **Never leak tokens or PII:** Do not echo auth headers or sensitive customer
   records into logs, PRs, or unrelated channels.
4. **Keep MCP optional:** If an adopted solution has no `xa-<slug>` endpoint,
   fall back to `external-solution-ops` (provider status, deployments, and
   redacted logs).
