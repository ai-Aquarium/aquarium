# Adopting NVIDIA auto-ontology techniques into the Aquarium data dictionary

Plan date: 2026-12-01. Status: **proposed** — not yet implemented.

## Context

[NVIDIA/auto-ontology](https://github.com/NVIDIA/auto-ontology) (Apache 2.0,
~18k stars) auto-drafts a governed semantic layer over databases and serves it
to agents over MCP/CLI/REST. It leads the BEAVER and BIRD-Interact agentic
analytics leaderboards. It solves the same problem as our data dictionary
(`hermes_cli/data_dictionary*.py`, `tools/site_db_tool.py`), so it is a strong
reference for what to adopt — and what not to.

This plan proposes adopting their *techniques* inside our existing dictionary
rather than running their service. Theirs is a standalone multi-service product
(Next.js + FastAPI backend + ingestion service + FastMCP server + Postgres)
whose tool surface assumes a single org's analytics databases. Ours is embedded
in Aquarium with real multi-user grants, three source kinds (sites, app data,
user DB connections), and a draft→approve lifecycle. Running their service
alongside would duplicate the stack and lose our access model.

## What they do that we don't (evidence from `docs/architecture.md`)

Their pipeline has two halves we partially or fully lack.

**Compilation (ontology drafting)** — `auto_ontology/ingestion_service/` +
`auto_ontology/semantic/`:

- **Catalog-level embeddings.** Every table and *column* is embedded into
  pgvector at ingest — not just described entries. Undescribed tables are still
  semantically findable.
- **Evidence-confirmed semantic foreign keys** (`semantic/semantic_fk.py`). For
  a column with no declared FK: embedding search shortlists candidate target
  attributes → an LLM picks → the candidate is *confirmed by joining the two
  columns' distinct values and requiring the join to return a row* (retried
  with text casts). Only confirmed links are stored. Then one deterministic
  default join is chosen per group of alternatives.
- **Value grounding at scale.** Per-table pass samples ~1000 rows: uniqueness
  ratio (≥95% distinct → key candidate), distinct values of low-cardinality
  columns, date-format inference. Column attribute descriptions are written
  from term + samples + formats + FKs on both ends.
- **Query-history mining** (`semantic/sql_attribute_suggester.py`). Parses the
  source engine's query history (e.g. Snowflake `QUERY_HISTORY`) and saved
  analyses into reusable "SQL attributes" (metric expressions) attached to
  terms — up to 10 expressions per term.
- **Term families.** Tables that are copies of one schema told apart by a name
  prefix (`OLD_ROOMS`/`NEW_ROOMS`) are grouped so copy-specific answers don't
  bleed across.
- **Incremental compile.** Each compilation processes only tables that don't
  have a term yet — human edits are never overwritten.

**Answering** — `auto_ontology/retrieval/text_to_sql/react/`:

- **`retrieve`**: fused pgvector + substring search over terms/attributes/
  definitions/analyses; also searches the *raw catalog* for undescribed tables;
  returns `find_join_path` from new tables to already-shown ones; caps output
  (`MAX_TABLES_PER_RETRIEVE=6`, `MAX_COLUMNS_PER_TABLE=25`,
  `MAX_OBSERVATION_CHARS=8000`).
- **`run_sql`/`submit` name-grounding**: every identifier is validated against
  the catalog, with closest-name suggestions for unknowns; queries are rejected
  if they touch tables no `retrieve` result named. No separate "SQL judge"
  model — deterministic checks do the guardrailing.
- **Optional correctness checks** (off by default): fanout check (a join
  repeating aggregate rows is sent back once, only when profiling proves the
  join column repeats values) and empty-result check (runs filters separately,
  returns stored distinct values for non-matching ones).
- **`check_answerable` MCP tool**: pre-flight "can this be answered" before the
  agent spends tool calls.
- **Budgeted refusal**: tool-call/SQL-run/row caps; on the last turn only the
  answer tool is offered.

## What we already have (so adoption is incremental)

- `data_dictionary.py`: per-source versioned dictionaries (draft → approved →
  superseded), meaning/row/grain/columns/joins/metrics/examples/glossary per
  table, origin provenance, `schema_drift`, grants (`read`/`propose`/`manage`).
- `data_dictionary_search.py`: `data_dictionary_index` — entries embedded via
  the **existing live-memory pgvector embedder**
  (`plugins/memory/supabase_pgvector/embedding.py`, `memory.embedding` in
  config.yaml), cosine arm fused with keyword score by RRF; changed-only
  re-embedding; `source=all` cross-source search.
- `site_sources.py`: `study` already profiles columns — filled count, distinct
  count, top common values (`_sample`, ~line 2253–2303).
- `tools/site_db_tool.py`: `dictionary`/`study`/`propose_dictionary`/`query`
  actions with per-principal access checks.
- Our approve-in-UI loop already equals their "edits are kept, compile only
  tables without a term" guarantee — drafts never clobber the approved version.

## Gaps (theirs → ours)

| Their capability | Our state | Verdict |
|---|---|---|
| Catalog embeddings (all tables+columns) | Only *approved dictionary entries* are embedded; undescribed tables are invisible to `dictionary q=` | Adopt |
| Evidence-confirmed FK discovery | `joins` come only from proposals/designs | Adopt |
| Query-history → metric/example mining | No query log exists at all | Adopt (log first, mine second) |
| Identifier grounding before running SQL | `query` runs whatever the agent writes | Adopt (validation, not restriction) |
| `check_answerable` pre-flight | None | Adopt (cheap version) |
| Value grounding (distinct values, formats, uniqueness) | `study` returns distinct+common values but not uniqueness ratio or date formats | Partial adopt (cheap additions) |
| Term families (schema copies) | No equivalent; multi-tenant copies exist in some sites | Defer — only if a real source needs it |
| ReAct text-to-SQL agent, `submit` gate, KumoRFM, Ossie YAML, MCP server, eval leaderboard | — | Non-goals (see below) |
| RERANK model for bridge tables | No reranker in stack | Partial adopt — small local reranker as a scoring stage in `suggest_joins` (LLM fallback); no new cloud role |

## Proposed changes

### Phase 1 — catalog embedding + `check_answerable` (embedding question: yes)

The embedding question resolves simply: **we already own the embedding
database** — `data_dictionary_index` on pgvector via the live-memory embedder.
What auto-ontology adds is indexing the *raw catalog*, not just approved
entries. Adopt exactly that:

- Extend `data_dictionary_index` with rows of `kind='catalog_table'` /
  `kind='catalog_column'` sourced from each source's synced schema
  (`schema_fingerprint` already tells us when to re-embed — reuse the
  changed-only path). Catalog rows carry `(source, schema, table, column, type)`
  and, when a dictionary entry exists, join it at read time rather than
  duplicating text.
- `rank_tables` (`data_dictionary_search.py`) fuses three arms: entry cosine,
  catalog cosine, keyword — so `dictionary q=` surfaces *undescribed* tables
  too, flagged `described: false` so the agent knows to `study` them.
- New `site_db` action `check_answerable` (source, q): returns the top fused
  matches + coverage flag (`covered | partially | none`) **without** generating
  SQL — the agent calls it before spending `study`/`query` calls. Deterministic
  + one embedding call; no LLM needed for v1.
- Match results (both `dictionary q=` and `check_answerable`) include each
  hit's **join path**: the approved `joins` entries linking the hit to the
  other tables in the same result — our equivalent of their `find_join_path`
  incremental reveal. Cheap because approved joins already live in the entry;
  no graph traversal needed for v1 (single-hop joins only).

### Phase 2 — evidence-confirmed join discovery

- `study` gains per-column `distinct_ratio` and inferred `date_format`
  (cheap SQL/rules additions to the existing column profile).
- New `propose_joins` step inside `study` (opt-in, `suggest_joins?`): for
  columns named like keys with no declared FK — embed column name+type text →
  cosine shortlist across the source's catalog → **reranker orders the
  shortlist** (small local model, same service pattern as the memory embedder;
  LLM pick is the fallback when it isn't deployed) → **confirm by containment:
  the column's sampled distinct values must be ≥0.9 present in the candidate
  column's values** (this mirrors auto-ontology's "keys whose values hold the
  column's" check — strictly stronger than "the join returns a row") → emit as
  `propose_dictionary` `joins` entries with `origin: study`.
- **Confidence tiers, unattended by default**: proposals where containment
  ≥0.9 AND reranker/LLM agree on top-1 go **straight to `approved`**
  (decided 2026-12-01), `approved_by` recorded as `auto:suggest_joins`; the
  owner can revert a bad one via the existing version-restore path. Anything
  weaker queues in the draft for owner review. Design goal is unattended
  correctness — human approval is the last resort for ambiguous cases, not the
  routine path.

### Phase 3 — query log + metric mining + grounding

- New `data_source_queries` table (source_id, principal, sql, ok, ms, rows,
  created_at) appended by the `query` action — the substrate theirs gets free
  from engines like Snowflake. Cap retention (e.g. 90 days) and record only the
  SQL text, never row payloads.
- Periodic mining (cron or on dictionary re-approve): parse successful logged
  queries → extract aggregate expressions / WHERE patterns →
  `propose_dictionary` `metrics`/`examples` entries with `origin: study` (new
  origin `query_history`). First N per table, not "most used" — same
  simplification they ship.
- `query` gains a **warning** (not rejection) when identifiers can't be
  resolved against the catalog: return `unknown_names` suggestions with the
  closest real names. Their hard rejection of un-retrieved tables fits a
  semantic-layer-locked agent; our agent legitimately queries undescribed
  tables, so warn-don't-block preserves the feature while catching typos.

### Phase 4 — deferred / non-goals

- **Their answering agent (`ask_question`, `submit`, fanout/empty-result
  checks)**: our `query` deliberately leaves SQL authorship to the general
  agent; adopting their ReAct loop would mean shipping a second agent inside
  the tool. Revisit only if `check_answerable` + mined metrics don't close the
  accuracy gap measurably.
- **Term families**: add only when a real shared source shows schema-copy
  confusion.
- **Ossie YAML import/export, their MCP server, Vault, KumoRFM**: not our
  surface.
- **Eval harness**: worth doing lightweight — a per-source `eval_questions`
  list (question + expected SQL/answer substring) runnable via cron, reporting
  with/without-dictionary accuracy delta. Fold into Phase 3 once the query log
  gives real questions to seed it.

## Embedding adoption — direct answer

Yes, adopt it — and it's nearly free because the plumbing exists:

| Their use of embeddings | Our adoption |
|---|---|
| Embed tables+columns at ingest | Same `data_dictionary_index` pgvector table, new `catalog_*` kinds, same `memory.embedding` embedder, same changed-only re-embed keyed on `schema_fingerprint` |
| Embed terms for retrieval | Already have it (entry embeddings + RRF) |
| Embedding shortlist → semantic FKs | Same embedder → column-description vectors → shortlist for `suggest_joins` |
| `RERANK` model for bridge tables | Adopt at reduced scope — a small local reranker (bge-reranker-class, same service pattern as the memory embedder) scores `suggest_joins` shortlists; deterministic ranking earns its keep in the unattended pipeline where LLM picks vary and per-call cost adds up |

No new dependency: pgvector column type already exists in the Supabase project
(`data_dictionary_index` uses it; `_vector_schema` checks `pg_extension`).

## Risks

- **Embedding cost/latency**: catalog indexing multiplies index rows (~per
  column). Mitigation: changed-only re-embed (existing), cap at `_MAX_TABLES`
  tables per source, embed only `name+type+existing-description` text (~100
  chars/row).
- **Join-confirmation queries on big tables**: distinct-value joins can be
  expensive. Cap candidates per column, run only during `suggest_joins`
  (explicit), sample distinct values first (existing profile does this).
- **Query log privacy**: logged SQL may embed literals. Store SQL text only for
  `ok` queries, per-source retention, and surface it only to `manage` level.
- **Scope creep toward their answering agent**: the proposal deliberately stops
  at advisory-tools-plus-mining; do not pull in a second ReAct loop.

## Validation

- Phase 1: `dictionary q=` on a partially-described source returns an
  undescribed-but-relevant table; `check_answerable` agrees.
- Phase 2: on a source with real undeclared FKs, `suggest_joins` proposals
  appear in the draft and every emitted join passes the containment check
  (≥0.9 of sampled distinct values present in the candidate column); the
  pipeline emits high-confidence joins without owner action when the reranker
  is absent (LLM fallback path).
- Phase 3: mined `metrics`/`examples` reach owner approval; `unknown_names`
  catches a deliberately mistyped table in a `query` call.
