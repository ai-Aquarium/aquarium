# External SaaS app hosting on Aquarium boxes — contract

Status: draft for Leo/Yan. 2026-12-22.
Driver: ProxyAdvisor migration (top priority) — it becomes the reference
implementation of this hosting class. Companion plan lives in the
proxy-advisor repo (`plans/proxyadvisor-aquarium-migration.md`).

## What this is

FG-33 defines two app classes:

- **Local app** — member-facing, path-routed `/apps/<slug>` under agent-home,
  Aquarium-principal ticket auth, per-app `lapp_*` DB, cgroup quotas,
  deny-all egress behind the allowlist proxy.
- **External app** — deployed to third-party providers (Vercel, Railway,
  AWS, Alibaba FC) with its database on supabase.com.

Neither fits a **production SaaS product hosted on the box itself** — own
public domain, own external end-user accounts, inbound third-party
webhooks, long-running sibling services. This doc defines that third class,
working name **`hosting='box'`** (a.k.a. "external SaaS app" / "product app").

## Contract

### 1. Registry

- `tools` row: `kind='external'` is taken (provider-hosted); use
  `hosting='box'` with `kind='in_house'` **or** a new `kind='product'` —
  decide in implementation; reserved-name check applies.
- New columns/fields needed: `external_domain` (prod hostname),
  `staging_domain`, `db_schema` (e.g. `pa`, `pa_dev`), `userbase='gotrue'`.
- Same C6 approval flow as `promote_tool` for prod activation; same
  `mcp_endpoints` row so agents see the app's MCP tools (`la-<slug>` → here
  `pa-<slug>` or reuse the app's existing MCP prefix).

### 2. Process model

- systemd unit per mode: `aquarium-extapp@<slug>-prod` +
  `aquarium-extapp@<slug>-staging` (staging = second Node unit on the same
  box — Leo-approved). Ports from a new range (e.g. 3200–3299) distinct from
  member-app 4300+.
- Trusted product code → **no member-app sandbox**: no DynamicUser 384 MB
  cap, no egress nftables (inbound webhooks and arbitrary outbound API calls
  are required). Still hardened sanely: dedicated user (or `hermes`),
  `ProtectSystem=full`, env via root-owned `/etc/aquarium/apps/<slug>/`
  secrets, `NoNewPrivileges`, loopback bind only (Caddy fronts it).
- Sibling workers allowed: a product app may ship additional services
  (e.g. ProxyAdvisor's pipeline-runner) as companion units or containers
  registered under the same slug.

### 3. Routing / edge

- **Own-domain vhost**, not path routing: Caddy site block written by a
  helper verb into `/etc/caddy/apps.d/<slug>-<mode>.caddy`, auto-TLS.
- **No `forward_auth`** — the app authenticates its own users (§4).
  agent-home's session/principal system is irrelevant to product end users.
- Pass `Host` through (app-level domain routing reads it). SSE/streaming
  paths get `flush_interval -1` and are excluded from `encode` (existing
  fleet trap).
- `/api/*` routes including webhook endpoints proxy straight through —
  Stripe/webhook signature verification is the app's job.

### 4. Identity — GoTrue as password store ONLY (decided 2026-12-22)

- Product end users are **GoTrue external users** in the box's shared
  `auth.users` — NOT Aquarium principals. The app talks to envoy `:8000`
  with anon+service-role keys like a stock Supabase app.
- **Hard rule: no GoTrue-sent email.** `SITE_URL`, mailer templates and
  sender identity are instance-global — they cannot be branded per product.
  Every product-owned email (signup verification, password recovery, magic
  links) is **app-sent** through the app's own email service: the app calls
  `auth.admin.generateLink({type})` to mint the action link, wraps it in its
  own domain/branding, and delivers it itself. Chassis `auth` package
  implements this pattern; products never call `resetPasswordForEmail`-style
  self-sending APIs.
- `DISABLE_SIGNUP=false` on the box GoTrue (public signup is a product
  feature). Mitigation for the global toggle: the app validates signups in
  its own flow (domain/captcha/consent gates) — a stray bare `auth.users`
  row grants nothing without the app's own subscription/entitlement rows.
- RLS stays `auth.uid()`-based through PostgREST — works identically on
  self-hosted GoTrue.
- **Unified identity — decided (2026-12-22, Leo):** one `auth.users` across
  Aquarium members and all product subscribers is INTENTIONAL — a single
  credential works across the whole product family. Chassis signup UX copy
  should reflect it ("one account for all products" framing) rather than
  pretending userbases are isolated. Access/entitlement still lives in each
  app's own tables (`cms_profiles`, `subscriptions`, …) — identity is
  shared, access is not.
- Ops/admin access to the app's admin console rides the app's own
  `cms_profiles`-style roles, not principals.

### 5. Database

- Dedicated **schema** per app on the shared `postgres` DB (`pa`, `pa_dev`
  for staging) rather than the member-app `lapp_*` clusters — product apps
  need PostgREST + GoTrue, which the box's Supabase already provides.
- `PGRST_DB_SCHEMAS` must list each product schema; supabase-js clients set
  `db: { schema: 'pa' }`. Chassis code wraps client creation (one config
  point).
- DDL: forward-only `supabase/migrations/*.sql` applied via a box-owner DSN
  (root-only, like `aquarium apps db` but schema-scoped:
  `pa_<slug>`-prefixed roles `*_owner`/`*_rw`/`*_ro` on the schema).
- Row-level security: app's own policies on `auth.uid()` + `request.jwt.*`
  claims, restored/maintained by the app's migrations — platform GUC RLS
  (`hermes.principal_*`) does not apply here.

### 6. Storage

- Per-app buckets on the box's Supabase Storage (`pa-<name>-media` public /
  `pa-<name>-private`), namespaced; objects addressed via the app's
  `SUPABASE_URL=http://127.0.0.1:8000` so URLs stay env-driven.

### 7. LLM

- Apps call the box **api_server** (`http://127.0.0.1:8642/v1`,
  OpenAI-compatible, `API_SERVER_KEY` credential in the app's secrets dir).
  The agent/provider pool owns model keys — apps hold no provider keys.
- Contract caveat: providers the api_server doesn't expose (e.g. Perplexity
  sonar-deep-research) either get added to the pool or ride a per-app secret
  (`PERPLEXITY_API_KEY`) — allowed escape hatch, recorded in the tool row's
  `config_json`.
- api_server is **not yet enabled** on the proxyadvisor box — enabling it is
  part of this workstream.

### 8. Scheduled jobs

- Per-app systemd timers (`aquarium-extapp-<slug>-<job>.timer`) →
  `curl -H "Authorization: Bearer $CRON_SECRET" http://127.0.0.1:<port>/api/cron/<job>`.
  Convention copied from the app's existing `vercel.json` schedule.

### 9. Modes (prod / staging)

- Each external SaaS app may run `staging` on the same box: separate unit,
  port, schema (`<schema>_dev`), subdomain, env, and provider test keys
  (Stripe test mode etc.). Staging is opt-in per app, C6-gated like dev
  instances.

### 10. Secrets/env

- `/etc/aquarium/apps/<slug>/<mode>/<NAME>` via a helper verb (same pattern
  as member-app `set-secret`), `LoadCredential=` → `$CREDENTIALS_DIRECTORY`.
- Env contract a chassis app expects:
  `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`,
  `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL`/`DATABASE_URL_RO` (schema-scoped
  role), `NEXT_PUBLIC_SITE_URL`, `AQUARIUM_LLM_BASE_URL`, `AQUARIUM_LLM_KEY`
  (api_server), `CRON_SECRET`, plus product SaaS keys (Stripe/Resend/…).

### 11. Observability & backups

- Units log to journald (`journalctl -u aquarium-extapp@…`); healthcheck
  endpoint `/api/health` convention from the chassis.
- Box-level backup timer dumps the app's schema + `auth` + storage volumes —
  PRODUCTION.md §6 gets a per-app section.

## Implementation sketch (repo deltas)

- `tools` registry: new hosting value + columns (§1).
- `deploy/aquarium-app-helper` (or sibling `aquarium-extapp-helper`): verbs
  `route`/`unroute` (Caddyfile.d), `set-secret`, `unit` install/remove,
  `db-schema` create/migrate. Reuses existing sudoers + JSON-stdin pattern.
- `deploy/install/` Caddy + units for the first app land with the
  ProxyAdvisor migration; generalize after.
- `app-quotas.yaml`: separate `extapp` policy section (heavier defaults).
- Docs: FG-33 gets a "third hosting class" note pointing here.

## Fleet safety — blast radius audit (2026-12-22)

Fleet: `hermes` (Leo's box, git/develop), `hsd` (Alibaba, git/develop),
`proxyadvisor` (release layout, `aquarium update`). **The one propagation
vector that matters: every merge to `develop` lands on `hermes` + `hsd` at
their next `deploy-hermes.sh`, and on release boxes at next release.** This
contract is written so no planned change touches them:

**Zero-blast-radius (box-local, verified):**
- Caddy install + `/etc/caddy/**` — proxyadvisor box only; Caddy is not a
  release-managed component (not in `ROOT_COPIES`), and `/etc/caddy/apps.d/`
  follows the documented fleet convention so it coexists if a future release
  ships member-app Caddy management.
- Supabase stack `.env` + `docker-compose.override.yml` edits
  (`PGRST_DB_SCHEMAS`, `DISABLE_SIGNUP`, `SITE_URL`, redirect URLs) — these
  are box state: `aquarium update` never rewrites them, and
  `aquarium-base-backup` already archives them.
- `pa`/`pa_dev` schemas, roles, migrated `auth.users`, storage buckets —
  local `postgres` container only.
- `aquarium-extapp@*` / `proxyadvisor-*` units + timers — updater only
  replaces copies a release ships ("never installs a missing one"), and we
  never ship these names.
- `/etc/aquarium/apps/<slug>/` + `/etc/aquarium/proxyadvisor.env` — new
  filenames, no release collision.
- api_server enable — per-box `config.yaml` flag, stays OFF by default in
  code and on every other box.
- fleet.json — read-only; no fleet membership/topology changes.

**Repo changes (lands fleet-wide via develop — must stay additive + opt-in):**
- plans/docs — inert.
- chassis packages + `external-saas` template — new dirs only; never wired
  into existing builds (`agent-home`, Python) or the release payload.
- registry/helper code (`tools` columns, extapp verbs): additive columns
  (nullable/defaulted), new verbs only — never change behavior of existing
  verbs, units, or `validate_tool_config` for existing kinds. `hermes db
  migrate` runs on every git-box deploy → new tables must be additive and
  harmless on boxes with no products.
- **Forbidden changes** (each hits every install): `install-aquarium.sh`
  defaults, supabase `docker-compose.yml` template / `.env` template,
  `supabase-images.lock`, existing `aquarium-app-*` units/sudoers, api_server
  default-on, `ROOT_COPIES` entries for product-app files, HomeKit-style
  auto-enable of Caddy.

**External/shared (product-scoped, no Aquarium blast radius):**
- Stripe webhook repoint, Resend, LLM keys — ProxyAdvisor's own accounts.
- DNS — add records on `y-cg.hk`/`joyaether.com` zones only; never modify
  `ai-and-i.io` (leolau/home records serve `hermes`).
- Supabase Cloud project + Vercel + Railway — ProxyAdvisor's own; kept until
  decommission.

**Open safety note:** `aquarium-base-backup.timer` is installed but
**disabled** on proxyadvisor — enabling it covers `pa`/`auth`/`app_*`
automatically (it `pg_dump`s the whole cluster + env files); schedule it as
part of cutover.

## Backward-compatibility contract (decided 2026-12-22)

The product-platform code lives in the same repo that `hsd` and `hermes`
deploy from `develop`, and that release boxes upgrade via `aquarium update`.
These rules are the contract the work must keep — they make every new
capability *inert unless invoked*:

- **R1 — Additive-only DB evolution.** Product-platform tables/columns go
  through the normal `initialize()`/`ADD COLUMN IF NOT EXISTS` path only;
  never drop, rename, or tighten something existing code reads. Product-app
  runtime state (units, Caddy files, app secrets, `pa` schemas) is
  provisioned lazily by extapp verbs on the box that needs it — NOT created
  by global `hermes db migrate`, so `hsd`/Leo's boxes never even see the
  product tables. The only fleet-visible DDL is additive `tools` columns
  (`hosting`, `external_domain`, `db_schema`, `userbase`), which are inert
  where no product rows exist.
- **R2 — Default-off.** Every new capability reads missing config as OFF:
  no `extapp` rows → nothing runs; api_server stays disabled unless a box's
  `config.yaml` enables it; chassis packages are never imported by
  agent-home, the Python core, or the gateway.
- **R3 — No behavior change to existing paths.** Existing `aquarium-app-*`
  helper verbs, `hermes tool` verbs, `promote_tool`, `validate_tool_config`,
  the deploy script, the updater (`deploy/aquarium.py`), and
  `hermes db migrate` semantics keep their current contracts. New extapp
  operations are new verbs/files, not edits to old call sites.
- **R4 — Release payload untouched.** Product-app units, Caddy fragments,
  chassis artifacts are installed on-demand by verbs — never added to
  `ROOT_COPIES`, the release tarball manifest, `install-aquarium.sh`
  defaults, or the supabase compose/env templates (each of those changes
  would land on every install).
- **R5 — Independent versioning.** The chassis ships its own package-lock +
  pinned runtime versions (like the FG-33 template pins agent-home's Next).
  It does not share `agent-home`'s `node_modules`/versions, so upgrading the
  chassis can't move any existing surface.
- **R6 — Regression gate.** `tests/deploy/test_extapp_compat.py` codifies
  R1–R6 as 12 guard tests that pass with zero product code and trip the
  moment a change violates a rule (frozen NOT-NULL column baseline, kind/
  hosting CHECK values, ROOT_COPIES + installer defaults, sudoers grantee
  scope, agent-home dependency isolation). Extapp PRs must extend the file,
  not weaken it.

## Open items for implementation

1. `kind` value: extend `in_house` vs new `kind='product'` (registry +
   promote flow touch points).
2. Port range + port allocator for extapps (helper-owned, like member apps).
3. Whether extapp lifecycle goes through `hermes tool …` CLI verbs or a
   dedicated `aquarium extapp` command (member-app verbs assume dev/prod
   pair + ticket auth — likely needs parallel verbs anyway).
4. Staging domain convention (`staging-<slug>.<domain>` vs path).
5. api_server enablement on the target box + provider pool coverage for the
   app's model list.
