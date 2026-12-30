---
name: app-unit-system-testing
description: "Use as the dedicated unit and system testing QA step before human testing on any cloned or newly built Aquarium app. Verifies unit tests, migrations, live CRUD/API integration, server-side RBAC enforcement, and browser smoke flows."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [apps, testing, qa, unit-test, system-test, rbac, clone, nextjs, supabase]
    category: software-development
    related_skills: [clone-web-app, vibe-code-app, test-driven-development, systematic-debugging, promote-artifact]
---

# App Unit & System Testing Skill (Pre-Human QA)

Run structured **unit testing** and **system testing** against a built Aquarium
app (cloned or vibe-coded) **before** handing it to a human for review or
testing. The goal is to catch broken logic, bad migrations, 500s, RBAC bypasses,
base-path asset errors, and console/UI crashes automatically so human testing
focuses on business fit rather than basic defects.

## When to Use

- Executing the **`unit-and-system-test`** step in a **Clone a web app** Project
  (after `parity-check` and before `review-and-publish`).
- Qualifying any Aquarium `nextjs-supabase` app (`hosting=local` or
  `hosting=external`) before asking a person to test the dev preview or promote
  to production.

## Non-Negotiable Rules

1. **Test against the real dev instance and database.** Do not treat mocked unit
   tests as proof that migrations, SQL queries, Next.js routing, or `basePath`
   links work end-to-end.
2. **Clean up synthetic test data.** Any records created during system/API/UI
   testing must be deleted (or rolled back) when the test finishes so the dev
   database stays clean for human testing. Never leave junk rows behind.
3. **Verify zero leaked dynamic source data on clones.** Unless a data migration
   was explicitly requested, confirm business tables are empty and only
   structural definitions (permission catalogs, role templates, sequences) are
   seeded.
4. **Fix defects at the root cause, then re-run.** Never skip a failing gate,
   weaken assertions, or silence console/network errors to make a report look
   green.

## The 5 Mandatory QA Gates

Execute all 5 gates in order. Every gate must pass (or explicitly record N/A
with a concrete reason, e.g., Gate 4 only if the app has no in-app RBAC).

### Gate 1 — Unit & Static Quality (`npm run check`)

1. Ensure unit tests under `tests/` cover pure business logic:
   - Workflow state transitions (e.g., `Draft -> Pending Approval -> Approved / Cancelled`), validation rules, calculations, and formatters.
   - If the app has RBAC (`--rbac` or custom `lib/rbac.ts`), unit-test permission resolution, role defaults + per-user grant/deny overrides, inactive-user denial, scope/tenant filtering, protected-field stripping, and active super-user checks.
   - Ensure the automated route-coverage test (`tests/rbac.test.ts`) verifies that every non-public `app/**/page.tsx` and `app/api/**/route.ts` enforces server-side RBAC.
2. Run the full project check suite:
   ```bash
   npm run check
   ```
   Confirm `tsc --noEmit`, `eslint .`, `vitest run`, `node --test tests/mcp.test.mjs`, `npm audit --audit-level=high`, and `next build` all exit `0`.

### Gate 2 — Database & Migration Verification

1. Confirm all forward-only migrations in `supabase/migrations/` apply cleanly
   against the app's dev database (for `hosting=local`, via
   `hermes tool build <slug>` or `aquarium apps db migrate <slug> dev`; for
   `hosting=external`, against the provider's dev/preview database).
2. Verify schema integrity:
   - Required tables, foreign keys, indexes, and structural seed rows (e.g., role templates, permission catalog, document sequences) exist.
   - On clean-room clones without an explicit data migration request, confirm dynamic business tables (customers, orders, inventory, transactions, users) contain **0 rows** (excluding the current bootstrap admin if already signed in).

### Gate 3 — Live System & API Integration Tests

Ensure the dev/preview instance is running (for `hosting=local`,
`hermes tool start <slug>` / `hermes tool status <slug>`; for
`hosting=external`, use the provider's preview deployment URL).

1. **Health & page smoke sweep:** Fetch `/api/health` and every non-parameterized
   app route on the running dev/preview instance. Confirm HTTP `200`, no Next.js
   error boundary (`Application error`, `NEXT_HTTP_ERROR_FALLBACK`), and no
   server exceptions in the logs (`hermes tool logs <slug>` for local apps or
   provider deployment logs for external apps).
2. **CRUD & workflow round-trip:** Exercise the core API routes end-to-end
   against the live dev database:
   - Create a synthetic record (`POST`) -> verify persisted (`GET`) -> update (`PATCH`/`PUT`) -> exercise primary workflow transitions (e.g., approve/close/cancel) -> delete/cleanup (`DELETE` or transactional teardown).
3. **Negative & validation checks:**
   - Missing required fields or malformed payloads return `400` (never `500`).
   - Requests without valid authentication return `401` (never leak data).
   - Non-existent record IDs return `404`.
4. **MCP tool smoke check:** Confirm `/api/mcp` responds cleanly to `initialize`
   and `tools/list` with valid bearer auth and rejects missing/invalid tokens
   with `401`.

### Gate 4 — Server-Side RBAC & Security Verification (When RBAC Is Present)

Verify access control on the **server**, not just hidden sidebar links:

1. **Direct URL / API enforcement:** With a restricted role (or inactive /
   unassigned user), directly request unauthorized pages and API endpoints:
   - Unauthorized pages render `AccessDenied` (never data).
   - Unauthorized API routes return HTTP `403`.
2. **Data scoping & field stripping:** Confirm rows outside the user's allowed
   scopes (e.g., warehouse, department, tenant) are filtered server-side, and
   protected fields (e.g., prices/costs) are omitted from server responses when
   the user lacks the corresponding permission.
3. **Admin safety invariants:**
   - Non-super or deactivated super users receive `403` on `/api/rbac/*` and
     `AccessDenied` on `/admin/access`.
   - Attempting to demote or deactivate the last active super user is rejected
     with `400`.
4. Restore any temporary test user/role state after verification.

### Gate 5 — Browser & UI Smoke Tests

Drive the running dev preview (`/apps-dev/<slug>/` for local apps, preview URL
for external apps) in a real browser:

1. Navigate across the primary menu/modules and confirm every page renders
   cleanly with zero broken links, zero 404 assets (verifying `basePath` is
   respected), zero `console.error`, and zero uncaught page exceptions.
2. Exercise core interactive flows (search/filter, table pagination, modal or
   form validation/submission, and cleanup of any test records created).
3. Confirm role-gated UI controls (e.g., Export, New, Approve, Admin links)
   match the signed-in user's permissions.

## Human-Testing Readiness Report

Before completing the `unit-and-system-test` step and handing off to
`review-and-publish`, write a concise readiness summary (in the card output and
optionally `docs/test-report.md` if appropriate — do not commit screenshots or
raw logs):

| Gate | Status | Evidence |
|---|---|---|
| 1. Unit & Static (`npm run check`) | PASS / FAIL | `N` unit tests + `M` MCP tests, tsc/eslint/audit/build clean |
| 2. Migrations & Clean DB | PASS / FAIL | Migrations applied; 0 dynamic source rows leaked |
| 3. Live API & Workflow System Tests | PASS / FAIL | Routes checked, CRUD round-trip + 400/401/404 verified, test data cleaned |
| 4. Server-Side RBAC & Security | PASS / N/A | Multi-role page/API/scope/field-stripping/last-admin checks verified |
| 5. Browser UI Smoke | PASS / FAIL | Primary flows walked on dev preview; 0 console/network errors |

Also list:
- **Dev preview URL** ready for human testing.
- **How to test** (2–4 key flows or roles the human should try first).
- **Untested gaps / caveats** (anything requiring live external credentials, third-party webhooks, or manual visual judgment).
