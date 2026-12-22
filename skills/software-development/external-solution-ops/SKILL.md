---
name: external-solution-ops
description: Day-2 read-and-observe operations for any adopted external solution — check multi-component health, correlate live deployments with Git commits, inspect secret-redacted logs, and monitor spend vs cap.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [tools, hosting, external, ops, deployments, logs, spend]
    category: software-development
    related_skills: [external-solution-adopt, external-incident-triage, external-mcp-ops]
---

# External Solution Ops (Read & Observe)

Operate any adopted external solution across its composable components
(`vercel`, `railway`, `supabase`, `github`) using Aquarium's read-only hosting
API and Detail UI.

## Guardrails

- **Adopt-only contract:** Do not mutate production directly or shell out to
  vendor CLIs. Code and configuration changes go through Git PRs.
- **No raw secrets:** Provider tokens never enter terminal mounts or model
  context; log endpoints return bounded, secret-redacted lines only.
- **Supabase metadata only:** Use the Supabase Management adapter for project
  health and usage metadata — never dump raw application tables via a
  management token.

## Routine Checks

1. **Inspect cached component health & spend:**
   - UI: `/tools/<slug>` → **External Hosting Components** card.
   - API: `GET /api/tools/<slug>/hosting` — check `last_status.state`,
     per-component `last_status`, and `last_usage.monthly_spend_usd` vs
     `monthly_spend_cap_usd`.
2. **Correlate live deployments across providers:**
   - UI: click **Load deployments** / **Refresh deployments**.
   - API: `GET /api/tools/<slug>/hosting/deployments?limit=10` (optionally filter
     with `&component=<role>`).
   - Compare `commit_sha` across web, worker, and Git source components to spot
     drift or failed rollouts.
3. **Inspect bounded, redacted component logs:**
   - UI: select the target component in **Redacted Component Logs** and click
     **Load redacted logs**.
   - API: `GET /api/tools/<slug>/hosting/logs?component=<role>&limit=200`.
4. **Check spend-cap status:**
   If `last_usage.over_cap` is `true`, summarize which components drove the
   monthly spend and propose concrete cost reductions to the owner.
