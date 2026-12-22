---
name: external-incident-triage
description: Diagnose incidents across any adopted external solution's web, worker, database, and Git components — distinguishing expired provider credentials from real outages and proposing a PR fix.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [tools, hosting, external, incident, triage, debugging, logs]
    category: software-development
    related_skills: [external-solution-ops, external-solution-adopt, external-mcp-ops]
---

# External Incident Triage

Systematically triage alerts or user-reported issues for any adopted external
solution without touching production state directly.

## Step 1 — Separate Auth Expiry from Real Outages

Check `GET /api/tools/<slug>/hosting` (or `/tools/<slug>`):
- If a component reports **`auth_required`** (`Not available (reconnect)`), the
  live app may still be healthy — the stored provider token expired or lost
  scope. Ask the owner to reconnect that credential in Settings → In&Out →
  **Hosting** before assuming downtime.
- If a component reports **`down`**, **`error`**, or **`degraded`**, continue
  to Step 2.

## Step 2 — Check Recent Deployments & Git Correlation

1. Call `GET /api/tools/<slug>/hosting/deployments?limit=10` across all
   components (`web`, `worker`, `source`, etc.).
2. Identify whether the failure started right after a specific `commit_sha` or
   only affects one component (e.g., Railway worker failed while Vercel web is
   `ready`).

## Step 3 — Inspect Bounded Redacted Logs

1. Pull logs for the failing component first:
   `GET /api/tools/<slug>/hosting/logs?component=<role>&limit=200`.
2. Look for stack traces, unhandled exceptions, upstream timeouts, or missing
   env/config errors. Never ask the user to paste raw secrets into chat.

## Step 4 — Propose a Git-Driven Fix

1. Summarize the root cause, affected component(s), and triggering commit.
2. Propose a targeted code/config fix as a **PR** in the solution's Git
   repository (or a rollback PR if a recent deploy caused the regression) so
   normal git-driven CI/CD deploys the fix safely.
