# Implementation plan: auto-ontology techniques in the data dictionary

Companion to `plans/2026-12-01-auto-ontology-adoption.md` (the proposal; read it
for rationale). This doc is the build sequence: **4 PRs** + 1 optional.

## PR summary

| # | Scope | Size | Depends on |
|---|-------|------|------------|
| 1 | Catalog embedding index + `check_answerable` + join paths | Large | — |
| 2 | `study` profiling + `suggest_joins` (reranker + containment + confidence tiers) | Large | PR 1 (catalog index is the shortlist substrate) |
| 3 | `data_source_queries` log + `query` unknown-names warning | Medium | — (parallel with PR 2) |
| 4 | Query-history mining → `metrics`/`examples` proposals | Medium | PR 3 |
| 5 | Eval harness (optional) | Small | PR 3 |

PRs 2 and 3 can land in parallel after PR 1. Total: **4 required PRs**, one
optional follow-up.

## PR 1 — catalog embedding index + `check_answerable`

**Goal**: undescribed tables/columns become semantically findable; agent gets a
cheap pre-flight before spending `study`/`query` calls.

### Changes

`hermes_cli/data_dictionary_search.py`:
- DDL: `data_dictionary_index.kind` CHECK gains `'catalog_table'` and
  `'catalog_column'` — via constraint replace (`DROP CONSTRAINT IF EXISTS` +
  `ADD CONSTRAINT`), the pattern already used for `data_sources.kind` in the
  same file.
- New `catalog_units(schema) -> [(kind, key, text)]`: per table
  `catalog_table:<name>` → `name + (comment or '')`, per column
  `catalog_column:<table>.<col>` → `table col type (comment)`; cut to
  `EMBED_CHARS` — reuse `units()` conventions.
- New `sync_catalog_index(source, tables, *, db)`: same changed-only pattern as
  the entry index — hash `name+type+comment` per row keyed on
  `schema_fingerprint` (`data_engines.schema_fingerprint`); inserts/updates via
  the existing upsert path; deletes rows for dropped objects.
- `search()` gains a third arm: catalog cosine over the new kinds fused into
  `fuse()` alongside entry cosine + keyword (`_ARM_DEPTH`/`_RRF_K` unchanged).
  `rank_tables()` returns `[{name, described: bool, joins: [{to, on}]}]`
  instead of bare names — `joins` pulled from the hit's approved entry
  (single-hop, no traversal) so `describe`/`dictionary` results carry
  auto-ontology's `find_join_path` equivalent.
- New `catalog_rank(source, q, top_k)`: fused ranking over catalog kinds only —
  the substrate `suggest_joins` (PR 2) calls for its shortlist.

`hermes_cli/data_dictionary.py`:
- `sync_sources`/`sync_connection_sources`: after schema sync, call
  `dds.sync_catalog_index` (best-effort, try/except — same tolerance as the
  entry index rebuild).

`tools/site_db_tool.py`:
- `ACTIONS` += `"check_answerable"`; handler beside `dictionary` in
  `_dictionary_action`: `(source, q)` → `catalog_rank` + entry rank fused →
  return `{coverage: covered|partially|none, matches: [{name, described, joins}]}`
  — deterministic + one embedding call, no LLM. Update the tool description so
  the agent learns to call it before `study`/`query`.
- `dictionary` result entries gain `described`/`joins` fields per hit via the
  new `rank_tables` shape; `describe`'s `_ranked_tables`/`_ranked_source_tables`
  updated to the same shape (undescribed hits flagged, not dropped).

### Tests
- `tests/hermes_cli/test_data_dictionary_search.py`: catalog index sync
  (changed-only re-embed), 3-arm fusion ordering, undescribed hits flagged.
- `tests/tools/test_site_db_tool.py`: `check_answerable` coverage levels;
  `dictionary`/`describe` results carry `joins` + `described`.

### Acceptance
`dictionary q=` on a partially-described source surfaces a relevant
*undescribed* table with `described: false`; `check_answerable` agrees.

## PR 2 — `study` profiling + `suggest_joins`

**Goal**: evidence-confirmed join discovery, unattended by default.

### Changes

`hermes_cli/site_sources.py` + `hermes_cli/data_engines.py`
(`EngineAdapter.describe_table` implementations):
- Column profile gains `distinct_ratio` (`distinct/filled` from the existing
  stats query — it's already computed) and `date_format` (rule-based inference
  from sampled values — port the patterns from auto-ontology's
  `semantic/date_format.py`: ISO `%Y-%m-%d`, `%d/%m/%Y`, `%m%d%y`, unix epoch;
  deterministic, no LLM).

New `hermes_cli/dictionary_joins.py`:
- `suggest_joins(source, adapter, *, db) -> [{from_table, from_col, to_table,
  to_col, confidence}]`:
  1. Candidate columns: name matches `_NAME_RE` + suffix/key patterns
     (`*_id`, `*_key`, `*_no`, `*_code`) with no declared FK and no join in the
     approved dictionary.
  2. Shortlist: `dds.catalog_rank(source, col_name + " " + col_type)` top-10
     `catalog_column` hits (needs PR 1).
  3. **Rerank**: `rerank(query_text, candidates)` — new tiny module
     (`plugins/memory/supabase_pgvector/rerank.py` or `hermes_cli/` — wherever
     the local embedder service pattern lives; mirror `get_embedder`'s
     config-gated construction). Config: `memory.rerank` in config.yaml, same
     "absent → degrade" contract as `memory.embedding`; **fallback = LLM pick**
     over the shortlist (existing model config, single call).
  4. **Containment check**: for the top candidate, `SELECT DISTINCT` on both
     columns (sample-capped), require ≥0.9 of the source column's sampled
     values present in the target's. Retry once with `::text` casts. This is
     auto-ontology's "keys whose values hold the column's" check — the
     deterministic gate that carries the correctness.
- Confidence: `high` iff containment ≥0.9 AND ranker+LLM agree → the propose
  call marks it auto-emit; else `low` → queued for owner review.

`hermes_cli/data_dictionary.py`:
- `propose()` join entries accept `confidence`; **high-confidence proposals go
  straight to `approved`** (decided 2026-12-01): after `propose()` creates the
  version, immediately call `approve()` (`data_dictionary.py:740`) with
  `approved_by` recorded as `auto:suggest_joins` so the audit trail shows it
  was machine-approved — the UI can badge these and the owner can still revert
  via the existing version-restore path. Low-confidence proposals stay in the
  draft queue as before.
- `study` tool description updated: mention `suggest_joins` availability.

`tools/site_db_tool.py`:
- `study` gains `suggest_joins?: bool` param; when set, after the table detail
  it calls `dictionary_joins.suggest_joins` and includes
  `suggested_joins: [...]` + calls `dd.propose(origin="study")` with the
  high-confidence ones so they land in the draft automatically.

### Tests
- `test_dictionary_joins.py`: shortlist → containment pass/fail (mocked
  adapter), confidence tiering, LLM-fallback path when no reranker configured.
- Study action returns `suggested_joins` when enabled.

### Acceptance
On a source with real undeclared FKs, `study suggest_joins=true` proposes
joins, every emitted one passes containment, and high-confidence joins reach
the draft without a second agent call.

## PR 3 — `data_source_queries` log + `query` unknown-names warning

**Goal**: the mining substrate + identifier grounding, in one change to the
query path.

### Changes

`hermes_cli/data_dictionary.py`:
- DDL: `public.data_source_queries (id uuid PK, source_id uuid FK CASCADE,
  profile text, principal text, sql text, ok bool, ms int, rows int,
  dictionary_version int, created_at timestamptz)`; index on
  `(source_id, ok, created_at)`. Retention: 90 days — prune in the same
  housekeeping pass that prunes other tables (or lazy-prune on write: delete
  rows older than 90d every Nth insert).
- `log_query(source, principal, sql, ok, ms, rows, dict_version, *, db)` —
  best-effort insert, never lets logging break the query.

`hermes_cli/data_engines.py`:
- `run_query` (the single choke point, ~line 1162): in the `finally` that
  already emits the logger line, also call `dd.log_query` — same fields,
  guarded try/except. One call site covers sites, app, and all connection
  engines.
- `validate_identifiers(sql, tables) -> [unknown, suggestions]`: parse the
  SELECT's table refs (sqlparse if vendored, else the `_NAME_RE` regex pass);
  unknown names → `difflib.get_close_matches` against `adapter.list_tables()`
  names.

`tools/site_db_tool.py`:
- `query` path (`_source_action` + site branch): on `ok`, attach
  `unknown_names: [{name, suggestion}]` when non-empty — warning only, never
  blocks the query.

### Tests
- `run_query` writes a log row on ok and error; logging failure can't break a
  query.
- `validate_identifiers` catches `usmixmarktpassdauction` → suggests the real
  name; clean queries add no field.

## PR 4 — query-history mining

**Goal**: successful past queries become proposed `metrics`/`examples`.

### Changes

New `hermes_cli/dictionary_mining.py`:
- `mine_source(source, *, db, limit=10)`: read `data_source_queries` where
  `ok`, group by normalized shape (strip literals → signature); extract
  aggregate SELECT expressions → `metrics` candidates (`name` from alias or
  `expr_1`), full query+question-ish title → `examples` candidates. First N per
  table (matches their "first 10, not most-used" simplification).
- `dd.propose(origin="query_history")` — `ORIGINS` += the value; tool param
  enum untouched (internal origin only).
- Entry point: `hermes data-dictionary mine [source]` CLI subcommand (Footprint
  Ladder rung 2 — cron runs it; no new core surface). On HSD/Leo's boxes,
  `hermes cron` schedules it daily per source.

### Tests
- Seeded query log → mining emits metric/example proposals with dedup on shape;
  `origin` recorded.

## PR 5 — eval harness (optional)

`hermes_cli/dictionary_eval.py` + `eval_questions` table (source_id, question,
expected_sql_or_substring): `hermes data-dictionary eval <source>` runs each
question through `check_answerable`+`query` twice — with and without dictionary
context — and reports an accuracy delta. Deferred until PR 3's log accumulates
real questions to seed from.

## Decisions (2026-12-01)

1. **Auto-emit target**: high-confidence proposals go **straight to
   `approved`**, recorded `approved_by: auto:suggest_joins` — the audit trail
   keeps who/what approved, UI badges machine-approvals, owner reverts via the
   existing version-restore path if one proves wrong.
2. **Reranker deployment**: extend the **existing local memory-embedding
   service** with a `/rerank` route — one model server, one `memory.*` config
   block, same absent→degrade contract as `memory.embedding`.
3. **Index CHECK migration**: **constraint replace** — the established pattern
   in this codebase (`access.py:252`, `goal_registry.py:110`,
   `data_dictionary.py:116` for `data_sources.kind`): `DROP CONSTRAINT IF
   EXISTS` + `ADD CONSTRAINT` with the widened set, no data movement.

## Risks (from the proposal doc — reproduced for PR owners)

- Catalog index row count: capped by `_MAX_TABLES`-style limits per source;
  changed-only re-embed keeps cost near zero after first sync.
- Containment queries on huge tables: `SELECT DISTINCT` is sample-capped and
  runs only in `suggest_joins` (explicit opt-in), never on the hot path.
- Query-log privacy: `ok` queries only for mining; SQL text visible to
  `manage`-level only; 90-day retention.
