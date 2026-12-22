# P8-3 external adoption — implementation spec (ProxyAdvisor as first app)

Status: implementation-ready spec for the agent that builds this. 2026-12-22.
Spec source: FG-33 §4 (`docs/design/master-plan/feature-groups/
FG-33-vibe-coded-apps-local-and-external.md`) — decisions already answered by
Yan; this doc records the *additional* decisions from Leo and the file-level
work plan for adopting an EXISTING production app (the spec's unwritten path).

## Goal

Register and operate an existing production app — **ProxyAdvisor**
(Next.js on Vercel + Supabase Cloud) — as an external app (`kind='external'`,
`hosting='external'`, `xa-<slug>` MCP) managed by Leo's `hermes` box. The
app's production, data, and accounts do not move.

## Decisions recorded (Leo — binding)

- **Adopt, never provision.** All `ensure_project`/`deploy`/`promote` paths
  are unused for this app: deploys stay GitHub→Vercel git-driven; the agent
  works WITH git (branch/push/PR/merge = normal repo ops) and the adapter
  only *observes* deployments.
- **Own-account credentials.** ProxyAdvisor's own Vercel PAT + Supabase PAT
  stored in the credential store (`materialize=False`, owner principal).
  The dedicated-org default-account model is for apps Aquarium *creates*.
- **Read/manage scope in v1**: status, deployments list, logs (redacted),
  domains, usage. No suspend/teardown paths wired to the agent.
- **Two MCP surfaces on the app**: subscriber MCP stays untouched; the
  support agent uses a new ops endpoint `POST /api/ops-mcp` with a dedicated
  `PA_OPS_TOKEN` bearer. Surface spec: proxy-advisor repo
  `plans/pa-ops-mcp-surface.md` (~19 tools, masked PII, audited writes).
- **Gates**: adopting a live production app = one C6 approval (summary of
  what's being registered); teardown stays 2 approvals; everything read-only
  is ungated but C5/C8-recorded.

## Work items (file-level)

### W1 — `hermes_cli/hosting/` adapter package (new)
- `base.py`: `HostingAdapter` protocol per FG-33 §4.1 + `PROVIDERS` registry
  + `AdapterMode` enum (`provision`, `adopt`) — adopt mode makes
  `ensure_project`/`deploy`/`promote`/`teardown` raise `AdoptedResource`
  (read/manage only).
- `vercel.py`: `httpx` client, `?teamId=` support; implement `status`,
  `deployments`, `logs` (bounded + redact), `usage`, `domains` — all read
  verbs. Env-var writes NOT in v1.
- `supabase_mgmt.py`: `GET /v1/projects/{ref}` status, `GET …/api-keys`
  (metadata only — never return key values into the model context), auth
  config read. Write nothing.
- `railway.py`/`aws.py`/`alibaba.py`: stubs raising `ProviderNotBuilt`
  (P8-4 territory).

### W2 — credential kinds (extend `hermes_cli/credential_store.py`)
- `vercel-token` `{token, team_id}`, `supabase-management` `{pat, org_slug}`,
  `supabase-project` `{url, service_role_ref}`. All `materialize=False`,
  `keep_secrets_on_put=True`, new `service="hosting"` opt-in flag per §4.2.
- Settings → Connected accounts: new "Hosting" group
  (`agent-home/src/components/account/` — follow existing provider rows).

### W3 — adoption flow
- `ToolRegistry.adopt_external(principal, slug, provider_refs, credential_ref,
  spend_cap_usd)` — validates slug, writes `tools` row
  (`kind='external'`, `hosting='external'`, `status='enabled'`,
  `config_json.account_source='own'`), `tool_hosting` row with the refs +
  cap, and the `mcp_endpoints` row (`xa-<slug>`, `app_kind='external'`,
  `secret_ref`) — all inside one C6 approval via `evaluate_approval`.
- CLI/API: `hermes tool adopt <slug> --provider vercel --project <ref>
  --domain <host> --supabase <ref> --mcp <url> --cap <usd>`; BFF route
  mirroring `/api/tools/...` conventions; owner/admin only.

### W4 — status/spend sync
- `aquarium-hosting-poll.{service,timer}` (non-`hermes-*`, oneshot, ~10 min)
  → adapter `status`/`usage` per external tool row → `tool_hosting` status +
  C8 `cost` rows (`app=<slug>`); `error` → owner inbox item (spec §4.6 —
  reuse `notifications` store, reversible=False).
- Orphan sweep: provider resources tagged `aquarium:app` w/o registry row —
  report only.

### W5 — Tools-page tile + MCP
- `mcp_endpoints`: `xa-<slug>` row, `app_kind='external'` (column exists),
  `secret_ref` → `supabase-project`/ops token credential → agent tools
  `mcp_xa_<slug>_*` appear next chat.
- agent-home Tools page: outlined tile + provider badge + ↗ (FG-33 §9 spec);
  "not available" state when the credential/auth fails — never "down".

### W6 — skills
- `skills/devops/external-app-ops/SKILL.md`: adopt/manage/runbook (status,
  logs, cost lookups; git-driven deploy participation; NEVER vendor CLIs —
  adapters only).

## Tests (repo conventions: `tests/hermes_cli/`, `tests/deploy/`)

- `test_extapp_compat.py` — EXTEND with: `adopt` row lands `enabled`;
  adopt-mode adapter refuses mutating verbs; `xa-` endpoint row gets
  `app_kind='external'`; hosting credential kinds `materialize=False`.
- `tests/hermes_cli/test_hosting_adapters.py` — `httpx` mocked (respx or
  monkeypatched transport): Vercel status/logs mapping, redaction, `429`
  handling, supabase status; adopt-mode raises on deploy/promote/teardown.
- `test_tool_adopt.py` — registry row shape, approval_ref requirement,
  cap validation, idempotent re-adopt.
- `test_hosting_poll.py` — poll tick on a fake box (fixture pattern from
  `test_aquarium_cli`): status refresh, error→inbox, cost rows.
- Keep the R1–R6 guards green — new code must stay default-off for boxes
  with no external tool rows.

## PR plan (small, reviewable)

1. `hosting/base` + Vercel adapter + credential kinds (+tests)
2. Adoption flow: registry method + CLI/BFF + approval wiring (+tests)
3. Poll timer + Tools tile (+tests)
4. Supabase-mgmt adapter + skills doc + compat-test extensions

Acceptance (on Leo's box): `hermes tool adopt proxyadvisor --provider
vercel --project prj_xxx --domain proxyadvisor.joyaether.com --supabase
fexeqljhtrgoykwufifb --mcp https://…/api/ops-mcp --cap 60` → tile shows
READY + spend, agent lists `mcp_xa_proxyadvisor_ops_*` tools.

## Hard rules (from the fleet-compat contract — R1–R6)

- Additive DDL only (`tool_hosting` is a new table; `mcp_endpoints` gets no
  new required columns beyond existing `app_kind`).
- Default-off everywhere: no rows → no timers do work; adapters never run.
- Tokens never reach agent context: reads return redacted metadata only;
  `logs` output scrubbed for `*_KEY|*_TOKEN|Bearer` patterns.
- Nothing in the flow may shell out to `vercel`/`supabase` CLIs.
