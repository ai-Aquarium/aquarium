---
name: external-solution-adopt
description: Adopt any externally hosted solution (Vercel, Railway Runner, Supabase, Git/GitHub, and optional external MCP) into Aquarium's tool registry in read-and-observe mode behind C6 owner approval.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [tools, hosting, external, vercel, railway, supabase, github, mcp, approval]
    category: software-development
    related_skills: [external-solution-ops, external-incident-triage, external-mcp-ops]
---

# Adopt External Solution

Register any externally hosted web app, worker, database, or repository into
Aquarium's tool registry (`kind='external'`, `hosting='external'`) using
composable components — without moving its production runtime, data, or vendor
accounts.

## When to Use

- The user wants Aquarium to observe and help maintain an existing external
  solution hosted on Vercel, Railway Runner, Supabase, GitHub, or any
  combination of those components.
- Deploys should remain git-driven (adopt-only mode: no provisioning, direct
  prod deploy, or teardown from Aquarium).

## Guardrails

- **Never shell out to vendor CLIs** (`vercel`, `railway`, `supabase`). All
  provider reads go through Aquarium's HTTP adapters in `hermes_cli/hosting/`.
- **Never materialize or print provider tokens.** Store credentials via
  Settings → In&Out → **Hosting** (`vercel-token`, `railway-token`,
  `supabase-management`, `github-token`, `external-mcp-token`), which keep
  `materialize=False`.
- **Single C6 approval required.** Never bypass `evaluate_approval()` or set
  `approved: true` without explicit owner confirmation.
- **Generic & composable.** Every component is optional; attach only the
  providers the solution actually uses.

## Steps

1. **Verify credentials in Settings → In&Out → Hosting:**
   Confirm the owner has connected each needed provider credential and note its
   `(provider, name)` reference (never request or read the raw token).
2. **Compose the component list:**
   Each component specifies `role`, `provider` (`vercel`, `railway`,
   `supabase`, `github`), `resource_ref`, and optional
   `@credential_provider/credential_name`.
3. **Adopt via UI or CLI (after C6 approval):**
   - **UI:** Tools → **Hosted elsewhere** → **+ Adopt external solution**,
     fill slug, public URL, optional monthly spend cap, composable components,
     optional `https://` MCP URL + `xa-<slug>` bearer ref, check **C6
     approval**, and submit.
   - **CLI:**
     ```bash
     hermes tool adopt <slug> \
       --url https://app.example.com \
       --spend-cap 50 \
       --component web:vercel:<project_id>@vercel/<cred_name> \
       --component worker:railway:<service_id>@railway/<cred_name> \
       --component database:supabase:<project_ref>@supabase/<cred_name> \
       --component source:github:<owner>/<repo>@github/<cred_name>
     ```
   - Optional generic MCP: add `--mcp-url https://app.example.com/api/ops-mcp --mcp-secret-ref xa-<slug>`.
4. **Verify adoption:**
   Open `/tools/<slug>` (or `GET /api/tools/<slug>/hosting`) and confirm all
   components, spend cap, and `Adopt-only (read & observe)` badge appear.
