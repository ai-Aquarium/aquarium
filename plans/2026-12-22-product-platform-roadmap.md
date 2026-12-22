# Aquarium product platform — infra & skills roadmap

Status: draft for Leo/Yan. 2026-12-22.
Companion to `2026-12-22-external-saas-app-hosting.md` (the hosting contract)
and `plans/proxyadvisor-aquarium-migration.md` in the proxy-advisor repo.

## Vision

Aquarium becomes a **commercial-friendly AI-harness platform**: the agent
doesn't just help write code — it *operates products*. A product on an
Aquarium box is agent-operable end to end: the agent can run its pipelines,
publish its content, manage its subscribers, answer its support mail, and
build the *next* product on the same components. ProxyAdvisor is the
forcing function and reference implementation.

## Design principles

- **Every product surface is agent-operable by default.** If a capability
  exists, it has an MCP tool or a CLI verb + skill — that is the "harness"
  differentiator vs a plain PaaS.
- **Commercial-in-a-box.** Billing, identity, legal, email, CMS are platform
  components, not per-app reinvention. ProxyAdvisor's legal layer alone is
  a flagship reusable asset.
- **Two trust tiers coexist.** Product apps are trusted first-party code
  (no member-app sandbox); FG-33 member apps keep their sandboxing.
- **Reuse the box.** Supabase stack, Caddy, systemd, `/etc/aquarium`
  secrets, journald, hermes cron/approvals — extend, don't duplicate.

## Infra components to create

### Tier 1 — required by ProxyAdvisor itself (build first)

| # | Component | What it is | Reuses / new |
|---|-----------|-----------|--------------|
| I1 | **aquarium-edge** | Caddy install + vhost registry under `/etc/caddy/apps.d/` + auto-TLS + per-host health endpoint; the single public ingress for all box products | NEW on box (nothing on 80/443 today); helper verbs `route`/`unroute` extend existing helper pattern |
| I2 | **tenant/product registry** | A product = {slug, domain(s), schema, userbase, buckets, secrets dir, units}. Box-level table + helper verbs `extapp {create,migrate,start,stop,status,secret}` | NEW; mirrors `tools` row + `aquarium apps db` shape |
| I3 | **product identity pattern** | GoTrue as password store + app's own profile/entitlement tables. ⚠️ GoTrue `SITE_URL`/mailer templates are **instance-global** — product emails MUST be app-sent (custom verify/recovery links through the app's own routes + email service), not GoTrue-sent. This also fixes the multi-product conflict (two products can't share one SITE_URL) | NEW pattern; reuses stock GoTrue |
| I4 | **billing adapter** | Stripe: plan catalog in DB, checkout/portal sessions, webhook ingest + normalization, subscription state machine, entitlement check, trial reminders, (later) usage metering | NEW platform lib — extracted from `src/lib/billing/*` + `/api/stripe/webhook` |
| I5 | **email service** | Transactional templates, send queue, signed unsubscribe/verify tokens, provider-pluggable (Resend first, box SMTP later) | NEW — Aquarium's per-principal mailboxes don't cover product mail |
| I6 | **saas-chassis packages** | npm workspace of reusable modules: `auth` (signup/login/reset via GoTrue), `entitlement`, `cms` (pages/sections/nav/footer/media + admin console), `legal` (docs/notices/acceptance/consent/corrections/retention), `notify`, `cron-client`, `supabase-client` (schema-pinned) | NEW packages extracted from proxy-advisor `src/lib/*` — the "chassis" |
| I7 | **job-runner pattern** | Long-running workload service: HTTP dispatch, run records, resume/cancel, artifact storage. ProxyAdvisor's pipeline-runner becomes instance #1; generalized interface documented | NEW pattern (service, not framework) |
| I8 | **product MCP surface** | Every product exposes `/api/mcp`; registered in `mcp_endpoints` → agent tools auto-appear next chat | Reuses existing MCP registry; thin |
| I9 | **product scheduler** | Per-product cron jobs: systemd timers → `curl localhost:<port>/api/cron/*` (v1) → optionally hermes cron scheduler integration later (agent-visible jobs) | Reuses systemd; hermes cron optional |
| I10 | **pa-schema DDL path** | Forward-only `supabase/migrations` applied via schema-owner DSN; `PGRST_DB_SCHEMAS` includes `pa`; `pa_<slug>_{owner,rw,ro}` roles | Extends `aquarium apps db` provisioning shape |

### Tier 2 — platform hardening (with/before cutover)

| # | Component | What it is |
|---|-----------|-----------|
| I11 | **backups** | Box timer: `pg_dump` of `pa`+`auth`+`app_*` + storage volume sync → `/opt/data/backups` (local v1, externalize later) |
| I12 | **staging mode** | Second unit + `<schema>_dev` + staging vhost + test-mode provider keys (contract §9) |
| I13 | **product status surface** | Dashboard/agent-home tile showing product units, health, crons — reuses Tools-page pattern (nice-to-have; manual `systemctl` until then) |
| I14 | **LLM adapter** | `aquarium-llm` chassis module: OpenAI-compatible client → api_server `:8642`; provider pool owns keys; per-app secret escape hatch for unexposed providers (Perplexity) |
| I15 | **api_server enablement** | Turn on `gateway/platforms/api_server` on the product box + configure provider pool (DeepSeek etc.) — prerequisite for I14 |

### Tier 3 — the "next app" leverage

| # | Component | What it is |
|---|-----------|-----------|
| I16 | **`external-saas` app template** | `hermes tool new --template external-saas --hosting box` scaffolds chassis app: auth, billing, CMS, legal, cron wired |
| I17 | **UI kit** | Shared marketing/desk/checkout/auth/legal component theme (Tailwind preset + layout primitives) |
| I18 | **admin console generator** | Sections-registered admin pattern (like `/admin` + `admin_section_visibility`) as chassis feature |

## Skills to create (ai-Aquarium skills tree)

| Skill | Purpose |
|---|---|
| `vibe-product-app` | Intake → scaffold external-saas app → kanban build → promote. Parallel to `vibe-code-app`, commercial tier |
| `saas-billing-setup` | Wire Stripe products/prices/webhooks + entitlement for a product |
| `legal-layer-pack` | Generate + seed a jurisdiction legal pack (docs, notices, acceptance, consent, retention) — generalizes the HK-1.0 build we just did |
| `product-data-migration` | pg_dump/restore + storage sync + count-verify runbooks (this migration codified) |
| `product-deploy-ops` | DNS records, Caddy vhost, TLS, cutover/rollback checklist |
| `report-pipeline-engine` | fetch → LLM analysis → docx render → publish-gate → storage pattern (GovScan generalized) |
| `subscriber-ops` | Provision/grant/extend subscribers, resend recovery, entitlement audit — agent-run support ops |
| `llm-via-aquarium` | How apps call the api_server; provider-pool extension procedure |

## Honest tensions to resolve

- **GoTrue is instance-global.** One `auth.users`, one SITE_URL, one mailer
  template set. Multi-product means: product emails app-sent (I3) — accepted;
  and `DISABLE_SIGNUP=false` opens signup box-wide (mitigate: in-app signup
  gates by domain, or later a per-product GoTrue container).
- **Shared `postgres` DB** = single point for platform + products. Backups
  (I11) stop being optional the moment product data lands.
- **api_server provider coverage** — pool must carry every model the app
  needs, or per-app keys leak back in (allowed escape hatch, recorded).
- **Next.js drift** — chassis pins versions like the FG-33 template does
  (package-lock pinned to a resolved set).

## Revised phase map

- **Phase 0** — hosting contract (PR #1434) ✓ drafted
- **Phase 1** — **standalone chassis build** (Leo: clean separation first,
  ProxyAdvisor as the consumer, not the extraction source). Chassis ships
  as product-agnostic npm workspace packages + the `external-saas` template:
  `auth` (GoTrue-as-password-store incl. app-sent email pattern I3),
  `supabase-client` (schema-pinned), `entitlement`, `billing` (Stripe, I4),
  `email` (I5), `cms`, `legal`, `notify`, `cron-client`, `ui-kit` (I17),
  `aquarium-llm` (I14). Zero ProxyAdvisor imports — generalized interfaces
  only; package-lock pinned like the FG-33 template.
- **Phase 2** — box infra: I1 edge, I2 registry verbs, I10 schema path,
  I15 api_server, I9 cron timers, I11 backups, I12 staging.
- **Phase 3** — rebuild ProxyAdvisor on the chassis in `leolau/proxy-advisor`
  (UI/UX carried verbatim; data/auth/billing rewire to chassis imports).
  This is the chassis acceptance test.
- **Phase 4** — data migration + DNS cutover (`y-cg.hk`) + Stripe repoint;
  decommission Vercel/Railway.
- **Phase 5** — productize: I16–I18, skills table, second-app validation.
