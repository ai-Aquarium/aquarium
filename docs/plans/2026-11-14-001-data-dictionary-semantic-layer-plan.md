# Data dictionary (semantic layer) for Supabase data — plan

Status: **planning** · Owner: Yan · Started 2026-11-14

Let the agent answer questions from the data in Aquarium's own Supabase
(site schemas and app data) correctly and safely, using a reviewed **data
dictionary** per data source instead of one skill per table.

## Progress

| Phase | What | Status |
|---|---|---|
| 0 | Evaluation of the "MCP + skills" proposal, decisions, UI mockups | Done (mockups approved) |
| 1 | Safe access and richer discovery | Merged (#921) |
| 2 | Dictionary store, versions, sharing, API | Merged (#921) |
| 3 | Study → propose, and the `data-questions` skill | Merged (#921) |
| 4 | agent-home UI (`/data`) | Merged (#921); browser-tested at 390/768/1440 px |
| 5 | Improve over time: chat suggestions, answer feedback, Needs You | Merged (#921, #924); browser-tested locally |
| 6 | Schema change check (no model) | Merged (#921); backend tests pass |
| 7 | Search over large dictionaries (embeddings + keywords) | Built; unit + real Postgres/pgvector tests pass |

Log:
- 2026-11-14 — Evaluated the hybrid "MCP for access, skills for semantics"
  proposal against the code (below). Scope and approval rules decided by Yan.
  Figma mockups created on page "Inner — Data dictionary" of the agent-home
  design file (`34Afz0PSb8yqWX8DIkjF32`): 5 desktop screens, 4 phone screens
  and interaction notes.
- 2026-11-14 — Mockups approved; Data lives at `/data` (linked from the System
  hub). Phase 1 started: `site_db` action `describe` (tables with row counts,
  or one table's columns with fill, distinct counts and common values).
- 2026-11-14 — Security finding (verified on Postgres 16): a read-only SELECT
  can call `set_config('hermes.principal_role','owner',true)` and then read
  every row under the `hermes_scope_read` rules, because those rules trust
  client-settable settings. Many app tables (projects, runs, …) have no row
  rules, and some hold credentials. So agent-written SQL must never run against
  app tables directly. Site schemas are not affected (own login, own schema).
- 2026-11-14 — D7 decided (private copy). Built `hermes_cli/app_data.py` and
  `site_db` actions `app_describe` / `app_query`; `hermes db migrate` creates
  the sandbox login. Before every question the sandbox login is checked: if it
  can read any table or run a SECURITY DEFINER/dblink function, the question is
  refused. Each area copies at most 50,000 rows. Projects and runs are not
  areas yet: they live in the box's SQLite `projects.db`, not Supabase.
- 2026-12-07 — Knowledge base areas `knowledge_documents` (`rag_documents`) and
  `knowledge_chunks` (`rag_chunks`), read with the knowledge base's own rule
  (C2 + document grants + project rows; role elevation stays off, as for every
  area). Chunk `text` is copied as its first 300 characters only (a whole chunk
  is ~2-3 KB, so a full copy could reach 100+ MB). `inbox` gains `metadata`,
  sender/account ids and attention columns; `files` gains `storage_bucket`,
  `storage_path`, `sha256` and `inbound_item_id`. With these, chat answers
  inbox, files and ingestion questions without `DATABASE_URL`.
- 2026-11-14 — Phase 1 done: `describe` takes `q` keywords (name, reason,
  column names). Site tables have no `COMMENT ON` text; the design's reasons
  serve instead. App-data tests also pass on Supabase's Postgres image.
- 2026-11-14 — Phase 2 done: `hermes_cli/data_dictionary.py` (tables
  `data_sources`, `data_source_grants`, `data_dictionary_versions`; one open
  draft and one approved version per source) and `/api/data/*`. One app source
  per profile plus one per site; a new site source starts from its approved
  design's reasons as v1. Approve names the draft version and may reject
  tables, which keep their approved text. Restore copies an old version into a
  new approved one. Access: manage (profile owner/admin, source owner, site
  admin), propose and read by grant; site readers read their site's dictionary.
- 2026-11-14 — Phase 3 done: `site_db` actions `dictionary`, `study` and
  `propose_dictionary` (source = site slug or `app`), and the `data-questions`
  skill. Decided with Yan: the app source's dictionary is visible only to the
  instance owner and admins until shared. The "Build dictionary" button
  (Phase 4) will start a chat that runs `study`.
- 2026-11-14 — Phase 4 done in agent-home: `/data` (source list),
  `/data/[id]` (version bar, table list / phone picker, entry, history with
  Restore, Edit sheet, Share sheet, Build dictionary opens `/chat?new=1&draft=`
  unsent), `/data/[id]/review` (current vs proposed per table, accept/reject,
  Approve pinned on phones, Discard). `/api/data/*` BFF proxies, a Data card
  in the System hub, en + zh-Hant strings. Edit covers meaning, row, grain and
  columns; joins, metrics and examples come from chat/study for now.
- 2026-11-14 — Phase 4 browser test (local backend + real Postgres, test
  users) found and fixed: phone Approve bar covered by the launchers, ⓘ hint
  overflowing on phones, and Share saying "Everyone already has access" when
  the people list failed to load. Root `.gitignore` rule `data/` hid
  `agent-home/src/**/data/` from Tailwind's source scan, so their classes were
  never generated; fixed with `!agent-home/src/**/data/`. Known, not fixed:
  not-found pages return HTTP 200 (Next.js streaming), breadcrumbs stay
  English in zh-Hant (as on every page), the source list uses stacked rows,
  not Figma's searchable table. CI green.
- 2026-11-14 — Phase 5 built (details under Phase 5 below). Backend tests incl.
  real Postgres, agent-home tsc, ESLint and Vitest pass. Not deployed.

- 2026-11-14 — Phase 5 browser test (local backend + real Postgres, answers
  injected into session storage) passed after two fixes: an answer that is only
  a `data-answer` block vanished (`MessageBubble.tsx`), and draft cards showed
  "20771 d" because `needs_you._ts` didn't parse ISO times. Not tested: a
  live model writing the block.
- 2026-11-14 — Needs You in zh-Hant: every entry now carries `i18n` parts
  (`needsYou.<key>` + vars) and agent-home renders them from
  `messages/*/needsYou.json`, with the server's English as fallback. The panel,
  badge, banner, strip, ages, severities and action labels are translated.
  Free-text notification titles from other features stay as written.
- 2026-11-15 — Phase 6 built (details under Phase 6 below). Unit + real
  Postgres tests, agent-home tsc and Vitest pass. Not deployed.

- 2026-11-15 — #921 (phases 1–6) and #924 merged into `develop`. #924: the
  Needs You drawer title and Sheet ✕ are translated, and `Sheet` portals to
  `<body>` with a focus trap that returns focus to its opener (a Sheet opened
  from the sticky top bar was under the review page's Approve bar).
  Browser-tested locally. Nothing deployed yet.

- 2026-11-16 — Phase 7 built (details under Phase 7 below): large
  dictionaries are searched instead of loaded whole. Unit tests and real
  Postgres 16 + pgvector tests pass (index on approve/restore, only changed
  entries re-embedded, model switch rebuilds, keyword fallback, `source=all`
  only reads shared sources). Not deployed; on deploy run `hermes db migrate`
  (new tables) — without it the app login creates them only if it may.

- 2026-11-16 — Phase 8 built: one engine-adapter interface for Supabase
  (unchanged behaviour), SQL Server, MySQL and SQLite; Settings connections
  are data sources with dictionaries, grants and drift checks; MySQL / SQLite
  connections API; `site_db` `list_sources` + `source=` describe/query.
  Tests: SQLite in CI; MySQL 8.4, SQL Server 2022 and Postgres 16 real-engine
  tests (env-gated) pass locally in Docker. Backend + API only; not deployed.

- 2026-11-17 — Phase 8 access follow-up, per Leo's decisions (generic name
  "data source"): admins and the owner read every data source; people a
  source is shared with query it through its owner's saved read-only login
  (never shown; "Allow changes" never shared); anyone may add one (SQLite
  still only under `data_sources.sqlite_roots`), private until shared; the
  hourly schema check is the health check and keep-alive for every Settings
  data source and raises a Needs You card on failure; a big source's first
  study covers its chosen schemas and any undescribed table is studied the
  first time it is asked about. Sites › Sharing and Data › Access stay
  separate lists. External PostgreSQL connections join MySQL / SQLite on
  `/api/db/connections/postgres/{name}` (pg8000, `postgres` extra; read-only
  session + statement timeout + server-side `LIMIT`; VPN routing; same
  health / keep-alive). Backend + API only; not deployed.

## Deploy (next step — not started)

Nothing below has run on production. Get Yan's go-ahead first, then read
`production/PRODUCTION.md` in `ai-Aquarium/aquarium-ops` for the host, access and
deploy procedure. Do not use the old Alibaba box.

1. **Ship `develop`** (it includes #921 and #924) to production the way
   PRODUCTION.md describes: backend and agent-home together, since agent-home
   calls the new `/api/data/*` routes.
2. **Migrate as the schema owner**, once, before (or right after) the new
   backend starts serving:
   `hermes db migrate --dsn-stdin < /etc/aquarium/db-admin.env`
   (`hermes_cli/db_migrate.py`). It's idempotent and prints one line per step.
   The prod store runs the `site_sources` steps, which this plan needs:
   - `data dictionary` — `data_dictionary.migrate`: `data_sources`,
     dictionary versions, entries and grants, plus the Phase 6 columns
     `schema_checked_at` / `schema_drift`.
   - `app data sandbox login` — `app_data.ensure_sandbox_role`: creates
     `aquarium_data_sandbox` (LOGIN, no superuser/BYPASSRLS, NOINHERIT) with
     `CONNECT, TEMPORARY` on the database only. Its password is generated and
     stored in `<hermes root>/site-sources/roles.json` (0600) next to the site
     role passwords, so run migrate as, or readable by, the hermes service user.
   - Check that every step reports OK. A "schema owner" error means the
     admin address wasn't used.
   - **Close pg_net** (`deploy/hermes-lock-pg-net`, as root). Supabase's
     pg_net extension grants PUBLIC usage on schema `net` and every right on
     `net.http_request_queue` / `net._http_response`, so on a stock install the
     sandbox login can reach those two tables and every app-data question is
     refused. Only `supabase_admin` owns them, so the script runs
     `docker exec supabase-db psql -U supabase_admin`: it revokes every grant
     on `net` and its tables, sequences and functions from PUBLIC and any role
     but `postgres`, `service_role` and `supabase_functions_admin` (database
     webhooks run as it), then re-grants those three. `install-aquarium.sh`,
     `hermes-deploy.sh` and `aquarium update` run it after migrating (a pg_net
     upgrade re-adds the PUBLIC grants); it does nothing without pg_net or the
     container.
3. **Restart the web server.** The hourly schema-change sweep
   (`schema_check_loop`) starts in its lifespan when
   `site_sources.scheduler_enabled` is true (the site database is configured
   and `sites.scheduler` isn't `false` in config.yaml).
4. **Smoke-test on production:**
   - Sign in as the owner and open `/data`. Aquarium data plus one source per
     site appear, and each site source has its approved design as v1.
   - In chat, ask an app-data question, e.g. "how many open to-dos do I
     have?". The answer shows the "Based on … dictionary vN" line. If it says
     the sandbox login can reach real tables, stop: the grants are wrong.
   - Sign in as a member: they see only their own rows, and Aquarium data isn't
     listed until the owner shares it.
   - Re-run the `/data` browser checks at 390/768/1440 px (Back, single-click
     buttons, Approve bar, Share, Needs You cards in en and zh-Hant).
5. **Rollback:** the migration only adds tables, columns and a role (no
   drops or renames), so redeploying the previous release shouldn't need a
   down-migration.

Known gaps after deploy: not-found pages return HTTP 200, breadcrumbs stay in
English in zh-Hant, the source list isn't Figma's searchable table, and a live
model writing the `data-answer` block hasn't been tested yet.

## 1. Decisions

| # | Decision | By |
|---|---|---|
| D1 | Scope: Aquarium's own Supabase — site schemas (`site_<slug>`) and app data. Other engines (SQL Server, MySQL, …) are out of scope for now. | Yan |
| D2 | The data source's owner approves its dictionary. The owner can share the source with other users. Owner and admin roles always have access. | Yan |
| D3 | No skill per table. One procedure skill; meaning lives in the dictionary (data), next to its data source, with the same access rules. | plan |
| D4 | No new MCP server: access goes through built-in, service-gated code that runs as the signed-in person. | plan |
| D5 | Only approved dictionary versions are used for answers. Everything the agent or a user suggests goes into a draft. | plan |
| D6 | New UI is mocked up in Figma first and approved before code. | Yan |

| D7 | Agent SQL reaches app data through a per-question private copy: app code copies the rows the person may see from approved areas (todos, goals, files, inbox) into temporary tables, and the SQL runs as `aquarium_data_sandbox`, a login that can read no real table. | Yan |
| D8 | The UI lives at `/data`, linked from the System hub. | Yan |

## 2. Evaluation of the "MCP + skills" proposal

| Proposal | What Aquarium already has | Verdict |
|---|---|---|
| MCP server for `list_tables` / `describe_table` / `execute_query` | `site_db` (per-site restricted role, propose/approve design, query) and `mssql_query` (list, describe, bounded read-only query) are built-in, service-gated tools. App data has RLS (`hermes_cli/access.py`) bound to the requesting principal. | Extend built-in code (Footprint Ladder rungs 1–3) |
| Semantics in skills | Skills are shared by everyone on a profile, but data access is per person / per grant | Store the dictionary as data with the source's visibility |
| Generated skills via `skill_manage` | Agent-created skills are guarded and profile-wide | Use propose → approve on the dictionary instead |
| MCP servers publishing skills | Not supported; the MCP client handles tools, resources and prompts | Not used |

Why not a generic database MCP: it holds one database login that reaches
every schema, so per-person and per-site isolation would rest on the model.
The site-to-schema plan rejected a skill-only design for the same reason.

## 3. Security rules (all phases)

- Agent-written SQL never runs against app tables directly: the `hermes.*`
  principal settings are client-settable, so a SELECT can rebind itself as
  owner (see log). App data goes through the D7 mechanism.
- Site schemas keep their per-site read role and `site_source_grants`.
- Read-only transaction, one statement (`SELECT`/`WITH`), parameters instead of
  pasted values, statement timeout, row and byte caps.
- Each query is logged with person, source, dictionary version and row count.
- Credentials never reach the agent terminal.

## 4. Phases

### Phase 1 — Safe access and richer discovery
- A data-source registry covering site schemas and app-data areas, with owner,
  grants and visibility.
- Principal-bound, read-only query path for app data (site schemas reuse
  `site_db`).
- Better `describe`: primary/foreign keys, `COMMENT ON` text, row estimates,
  a few distinct sample values; `list_tables` with search.
- Delivered by extending existing tools, not a new core tool. Tests for RLS
  scoping, unbound refusal, caps and timeouts against a real Postgres.

### Phase 2 — Dictionary store and API
- Tables for dictionaries, versions (draft / approved / superseded), entries
  (table meaning, grain, columns, joins, metrics, verified examples, glossary)
  and source grants (`read` / `propose`).
- Owner approves; owner/admin always have access; grantees by level.
- `/api/data/*` endpoints for list, read, draft edits, approve, restore,
  sharing.

### Phase 3 — Study → propose, and the procedure skill
- When the study runs: at schema creation (the approved site design seeds v1),
  on demand ("Build dictionary"), or when the agent meets an undescribed table
  (it answers from structure, says so, and drafts an entry).
- Tool actions `dictionary` and `propose_dictionary`.
- One `data-questions` skill: read the dictionary, describe, write
  parameterised SQL, check caps, show the query, say which version was used,
  ask when unclear.

### Phase 4 — agent-home UI
- Screens as mocked: Data list, Dictionary, Review draft, Share; phone layouts.
- Back button and breadcrumb on every screen, busy/disabled buttons, ⓘ hints,
  no sideways scrolling at 320 px.

### Phase 5 — Improve over time
- Chat suggestions ("revenue excludes refunds") become draft changes.
- "Was this right?" on answers: Yes saves a suggested verified example; No
  asks for the correction and drafts a fix.
- Needs You cards for drafts ready, schema changes and suggestions.
- Built: answers from data end with a hidden `data-answer` block; agent-home
  shows "Based on … dictionary vN · tables", Show SQL, an undescribed-table
  warning and "Was this right?". Yes calls `POST /api/data/sources/{id}/feedback`
  (propose access), which adds the question and SQL to the table's examples in
  the draft with `origin=feedback`. No asks for the correction in chat. Each open
  draft on a source the caller manages is one `data_draft` Needs You card
  ("N changes · from a chat") linking to its review page; schema-change cards
  come with Phase 6.

### Phase 6 — Schema change check
- Scheduled backend job (no model) compares each schema with its approved
  dictionary, marks changed entries stale, and raises a Needs You item; the
  agent can then propose the update.
- Built: `data_sources` gains `schema_checked_at` / `schema_drift` (idempotent
  ALTERs in `_ensure` and `hermes db migrate`). `schema_diff` compares the
  schema a dictionary should describe — a site's approved design, or the app
  areas the code exposes (`app_data.schema()`) — with the approved entries:
  `added` / `removed` tables and `columns` diffs. `check_source` stores the
  result; `schema_check_tick` re-checks any approved source whose check is
  missing or older than 24 h, and `schema_check_loop` runs the sweep hourly
  alongside the site refresh scheduler (same `scheduler_enabled` gate) in the
  web server lifespan. Drift is also detected instantly: `apply_design`
  re-checks its site after a new design is approved, and `approve`/`restore`
  re-check best-effort so a fixed dictionary clears its own flag. Served
  dictionaries mark drifted entries `stale`; `list_sources` and the `site_db`
  `dictionary`/`study` actions expose the drift (`stale` tables listed for the
  agent, which the `data-questions` skill tells to re-study and re-propose).
  Each drifted source a caller manages raises one `data_schema` Needs You card
  (`/data/<id>`); agent-home shows a "Schema changed" pill on the source list,
  a warn banner naming the drifted tables on the dictionary page, and a
  `stale` pill on affected entries — en + zh-Hant strings throughout.

### Phase 7 — Search over large dictionaries
- Why: a dictionary with hundreds of tables is too big to load into a chat;
  the agent should read only the entries a question needs.
- Built: `hermes_cli/data_dictionary_search.py`. `hermes db migrate` adds
  `data_dictionary_index` (one row per approved table entry or glossary term:
  its text, a hash, the embedding model and a pgvector `embedding`) and
  `data_dictionary_index_state` (indexed version and model per source). The
  embedder is live memory's (`memory.embedding`, FG-21): local HTTP model or
  the hashing fallback. `approve`/`restore` re-index best-effort; a search
  whose index is behind the approved version or built by another model
  rebuilds it first; only changed entries are re-embedded.
- Ranking: cosine nearest neighbours fused with a keyword score (table name ×3,
  column names ×2, other text ×1, rarer words weigh more; CJK characters and
  bigrams) by reciprocal rank, like the RAG tier. No pgvector, no embedder or a
  failing embedding service → keywords alone (`search.mode: keyword`).
- `site_db dictionary`: dictionaries up to 12,000 characters come back whole
  as before; larger ones return the top `top_k` (default 8, max 20) entries for
  `q` within 12,000 characters, glossary terms included (an oversized entry drops examples, then
  metrics and joins, then column notes and columns, marked `trimmed`), with `search.more` naming matches that
  didn't fit; without `q`, an `index` of table names and short meanings;
  `entity` returns one entry. `source=all q=…` lists the best tables in every
  source `list_sources` lets the person read. `describe q=…` adds the tables
  the site's dictionary ranks highest (only when the person can read it).
  The tool schema is static, so prompt caching is unaffected.
- The `data-questions` skill searches first on large dictionaries.

### Phase 8 — Other engines behind one interface
- `hermes_cli/data_engines.py`: one `EngineAdapter` ABC — `list_tables(q)`,
  `describe_table` (columns, primary/foreign keys, comments, row estimates,
  sample values), `query(sql, params, max_rows)` (one read-only statement,
  `:name` parameters bound by the driver, 30 s timeout, 500 rows, 200 KB),
  `schema()` and `fingerprint()` (SHA-256 of `{table: sorted columns}`).
  Adapters: `SiteAdapter` / `AppAdapter` wrap the existing Supabase paths
  unchanged; `MssqlAdapter` (Settings SQL Server connections, VPN routing,
  python-tds), `MysqlAdapter` (PyMySQL, `mysql` extra, read-only transaction +
  `MAX_EXECUTION_TIME`), `SqliteAdapter` (stdlib, `mode=ro`, `query_only`,
  progress-handler timeout). Every query is logged (person, source, engine,
  dictionary version, rows, status, ms).
- Settings connections are data sources: `data_sources.kind = 'connection'`
  with `engine`, `connection_name`, `schema_fingerprint` (migrated by
  `hermes db migrate`). Listing sources syncs the caller's own SQL Server /
  MySQL / SQLite connections; deleting a connection drops its source.
  Access (Leo, 2026-11-17): private to the person who added it until they
  share it; only they manage it. Admins and the profile owner read every one
  (tables, dictionary and data); `read`/`propose` grants share it. Everyone
  reads through the owner's saved login, server-side; queries are always one
  read-only statement, so "Allow changes" (SQL Server writes) is never shared.
  Saving a connection records its source so admins see it straight away.
- Health: the hourly sweep checks every Settings data source (dictionary or
  not) with the owner's login — `health_status` / `health_error` /
  `health_checked_at` — which also keeps the connection and its VPN route
  alive; a failure is a blocking Needs You card (`data_health`) for the owner.
- Big sources: `study_schemas` (`GET`/`PUT /api/data/sources/{id}/study-schemas`)
  picks the schemas a first `study` covers (`study schemas=` / `entities=`
  override); undescribed tables are studied first, and `dictionary entity=`
  on a table not yet described returns its live structure to propose
  (studied on demand). Row values (sample/common values, counts) appear only
  for people with row access: for a site that is Sites › Sharing, so a
  Data › Access grantee gets structure only (on-demand study and `study`).
- External PostgreSQL connections (not Aquarium's own Supabase): the same
  store and API as MySQL (`engine = postgres`, ref `postgres:<name>`, port
  5432, TLS `verify`/`on`/`off`, optional VPN). `PostgresAdapter` (pg8000,
  `postgres` extra) opens a read-only session (`default_transaction_read_only`
  + `START TRANSACTION READ ONLY`, 30 s `statement_timeout`) and wraps each
  query in `LIMIT max_rows + 1`; tables are `schema.table` like SQL Server.
- MySQL / SQLite connections: `hermes_cli/db_connections.py` +
  `/api/db/connections` (owner-only, passwords write-only, never
  materialized to agent terminals). SQLite files only under
  `data_sources.sqlite_roots` — members only from their own
  `<root>/<user_id>/` folder, so nobody registers a file someone else keeps
  private; admins from any root (default `<HERMES_HOME>/data-sources`).
- `site_db`: `list_sources`; `describe` / `query` take `source=` (slug, `app`,
  `<engine>:<connection>` ref or id) and `params`; `study` / dictionary
  actions work on connection sources. `/api/data/sources/{id}/tables`,
  `/tables/{table}` and `/check` (re-run the drift check). No UI yet (the
  unified Sites + Settings UI is designed separately).
- Dictionary search (Phase 7) is source-generic: connection sources are
  indexed on approve/restore and searched by `dictionary q=`, `source=all`
  and `describe q=` like site and app sources.

## 5. Testing
- Unit and real-Postgres tests per phase (scoping, grants, caps, versioning).
- Browser test of the UI at 390, 768 and 1440 px against a faked backend, then
  on production after deploy.
