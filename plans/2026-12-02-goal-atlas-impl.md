# Goal Atlas — implementation plan (PR breakdown)

Plan for: `plans/2026-12-01-goal-atlas-correlation-ui.md` (v7 spec —
one goal at a time).
Date: 2026-12-02
Status: **planned, awaiting approval**

## Answer up front: 7 PRs

Two tracks that merge cleanly — backend evidence (1→5→6→7) and the
agent-home surface (2→3→4). Each PR is independently mergeable, tested,
and shippable dark.

```
PR1 ──▶ PR2 ──▶ PR3 ──▶ PR4
  └────▶ PR5 ──▶ PR6 ──▶ PR7
        (PR5 needs PR1's observed edges; PR2/3/4 only read them)
```

## Architecture constraint that shapes everything

The correlation data lives in **two stores**:

| Store | Holds |
|---|---|
| Postgres (`SupabaseAppStore`, goal schema) | `goals` (+`parent_goal_id`,`tier`,`primary_metric`), `goal_metrics`, `goal_progress`, `goal_asks`, `goal_publish_audit`, `goal_links` (RLS-scoped) |
| SQLite (per-board `kanban.db`, `projects.db`) | `project_links` (kind=goal), `task_goals`, `tasks.assignee`, `task_runs`, `skill_ledger`, `outputs`, `project_playbook` revs |

So `goal_correlations` cannot be one SQL join — a **writer** must read
the SQLite side and upsert evidence rows into a Postgres table beside
`goal_links` (inherits the goal schema's visibility/RLS story). Evidence
payloads reference SQLite rows by id (run_ids, ledger row ids) — they are
provenance pointers, not copied data.

## PR 1 — `goal_correlations` rollup + observed-edge writer (Tier 1)

**Backend only.** New `hermes_cli/goal_correlations.py`.

- Table (in goal schema, RLS like `goal_links`):
  `goal_correlations(goal_id, kind ∈ {project,playbook,skill,data,agent},
   ref, edge_source='observed', evidence_json,
   first_seen_at, last_seen_at, run_count, outcome_stats_json)`.
- Writer joins, per goal:
  - projects: `project_links(kind=goal)` + `goal_links(kind=project)`
  - runs: `task_goals ⋈ tasks ⋈ task_runs` (assignee → agent edges)
  - playbooks: `project_run.playbook_rev` under goal-linked runs
  - skills: `skill_ledger` rows under goal-linked runs/tasks
  - data: `project_links` file/sample/reference + accepted `outputs`
- Triggers: on-run-close hook + daily reconcile tick + CLI
  `hermes goals atlas refresh [--goal-id]` (dry-run + explain modes).
- `evidence_json` keeps run_ids, ledger row ids, per-agent breakdown
  (`{"growth": {"runs": 8, "delta": 2.1}}`) — this powers both agent
  chips and the AGENTS ON THIS GOAL card.
- Tests: fixture goal + project + runs + ledger rows → assert edges,
  counts, per-agent stats; idempotent re-write.

**Landed** (`hermes_cli/goal_correlations.py`): marks live in
`correlation_marks` (projects.db) written by `close_project_run`;
drain happens in the weekly `run_review_pass` step and
`hermes goal atlas [--all|--goal-id|--dry-run|--explain]`; upsert
preserves `first_seen_at`, stale observed edges are deleted per kind,
`suggested` rows untouched. Bonus edge source found: PG-side
`task_goals ⋈ task_skills ⋈ skills` (same-DB join).
`tests/hermes_cli/test_goal_correlations_e2e.py` covers collect →
refresh → idempotency → stale removal → marks drain → C2 negative
access.

## PR 2 — Atlas read API + BFF plumbing

**Backend + BFF.** New `hermes_cli/goals_atlas_api.py` router
(`/api/registry/goals/{goal_id}/atlas`), mounted by `web_server.py`
beside `goals_api.router`.

Response (v7 shape):
```json
{
  "goal": {"id","title","score","level","path","measurable","source"},
  "metrics": [{"name","value","target","unit","direction","primary","state"}],
  "tree": [{"id","title","score","depth","children_hint","pending_n"}],
  "edges": {"projects":[],"skills":[],"data":[],"agents":[]},
  "agents": [{"profile","runs","delta","share"}],
  "suggestions": [{"sid","type","status","attach_goal_id","attach_ref",
                   "label","evidence","confidence","level"}],
  "versions": [{"version","delta","score","at","current"}]
}
```
- `?agent=<profile>` query param scopes edges/agents (v5 Agent filter).
- Principal + `_require_goal_readable`-style check; private goals stay
  private (same visibility rules as `goal_management.list_links`).
- agent-home: `src/app/api/goals/[goalId]/atlas/route.ts` BFF +
  `route-roles.json` + `GoalAtlasPayload` types + `client.getGoalAtlas`.
- Tests: API shape test (fixture store), BFF route test, route-roles
  ratchet.

## PR 3 — agent-home page shell: hero + tree navigator + decision list

**Frontend.** Route `/goals/[goalId]/atlas` (new `src/app/goals/[goalId]/
atlas/page.tsx` + `AtlasClient`). Everything except the React Flow
canvas:

- Hero: title, MEASURABLE pill, source/eval-lock chips, metric rows
  (PRIMARY / NEEDS TARGET / ghost S5 box), 58%-style score ring.
- GOAL HIERARCHY navigator — `≡ tree|⬡ graph` toggle (graph mode renders
  a preview-disabled stub until PR4), expand/collapse, VIEWING row,
  pending-dot, ghost suggested rows, click-to-focus → `?goal=` re-scope
  (router.replace, server-refetched payload).
- Toolbar: breadcrumb, `↑ parent`, `Agent: all ▾`, `v14 · latest ▾`,
  `⇄ compare` (disabled until PR7).
- NEEDS YOUR DECISION list: typed chips, `at <target>` column, evidence
  line, GO/Activate/Decline buttons (Activate/Decline stub-disabled
  until PR6).
- Rails: JUMP TO SUGGESTIONS (GO ▸ sets `?goal=`), AGENTS ON THIS GOAL,
  GRAPH VERSIONS (stub).
- i18n en + zh-Hant, `data-appmcp-hint` on every control (ratchet),
  vitest for the tree re-scope + decision rendering.

## PR 4 — React Flow correlation graph

**Frontend.** `npm add @xyflow/react elkjs` (pin versions ≥7 days old).

- 4 columns `GOAL → PROJECTS → SKILLS → DATA`; ELK layered layout
  computes positions — no hand-placed nodes.
- Node components: focused-goal card, project/skill/data cards with
  agent chips, dashed-amber suggested variant, `S#` badge slot,
  filtered-out placeholder variant, NEW-in-vN tag.
- Edge types: solid observed / dashed suggested (with `S#` label),
  faint filtered.
- FILTER strip (`projects/skills/data/locked/suggested` toggles) +
  `showing N of M · K filtered` — client-side on the fetched payload.
- `⬡ graph` mode for the hierarchy navigator reuses the same canvas.
- vitest: node/edge mapping from payload, filter math.

## PR 5 — Suggestion engine (Tier 2)

**Backend.** New `goal_suggestions` table (goal schema):
`sid TEXT` (per-goal S# sequence), `type` (`new_sub_goal`, `new_metric`,
`link_project`, `bind_playbook`, `adopt_input`, `assign_agent`),
`status` (`suggested|active|declined`), `attach_goal_id`, `attach_ref`,
`payload_json`, `evidence_json`, `confidence`, `created_at`,
`resolved_at/by`.

Generators (post-run + daily cadence):
- **Coverage gaps** (cheap, deterministic): sub-goal with zero bound
  projects → LINK PROJECT; goal with <N measurable metrics → NEW METRIC;
  goal with unparented tasks but no children → NEW SUB-GOAL.
- **Outcome attribution**: per-edge avg metric Δ / human score from
  `goal_progress` ⋈ `goal_correlations.evidence_json` → BIND PLAYBOOK /
  promote-candidate rows.
- **Embedding matching** — reuse the `memory.embedding` embedder via
  `data_dictionary_search.get_embedder()` (pgvector column + model-version
  tracking + keyword fallback when embeddings are off):
  - LINK PROJECT: embed project name+description vs sub-goal titles +
    metric names → cosine rank picks `attach_goal_id`
  - NEW SUB-GOAL: cluster unlinked task titles under a goal → a
    coherent cluster not covered by an existing child = candidate
  - ASSIGN AGENT: embed profile capability cards vs. unassigned work
- **Semantic relevance** via the `profile_skill_suggestions` LLM seam
  (cached by hash) → BIND/ADOPT candidates.
- Writes needs-you entries (`source: goal_atlas`) for each pending row;
  declined rows tombstoned (never re-suggested).

## PR 6 — Activate / Decline endpoints + human gates

**Backend + frontend wiring.** `POST …/atlas/suggestions/{sid}/activate`
and `…/decline`, all behind the same session-less refusal as
outputs-accept / playbook-activate (human act, audited via
`_record_change`/`goal_publish_audit`).

Per-type executors:
- LINK PROJECT → `goal_management.link(kind=project)`
- BIND PLAYBOOK → playbook-goal link (user-authorized scope)
- ADOPT INPUT → `goal_metrics.source_query` update — **human gate same
  as locked eval method**; this is the C6 ask path landing
- NEW SUB-GOAL → `create_goal` under the suggested parent (authorized)
- NEW METRIC → `goal_metrics` insert + optional `primary_metric`
- ASSIGN AGENT → `tasks.assignee`/routing hint on the bound work
- Decline → `status=declined`, suppressed from future generators.

Frontend: Activate/Decline wired (ActionButton, confirm copy from
i18n), optimistic removal, error toast path.

## PR 7 — Graph versioning + compare

**Backend + frontend.** `goal_graph_versions(goal_id, version, scope,
snapshot_json, delta_json, actor, at)` — append-only; every successful
Activate appends a version of the *focused-goal scope*.

- Versions rail live (v14/v13/v12 rows, score-at-version).
- `⇄ compare` mode: delta overlay on the canvas (green NEW tags,
  removed = strike-through ghost, changed Δ labels).
- `view` opens prior version read-only (banner `viewing v13 — read
  only`); `restore` copies forward as a new version — never rewrites.
- Tests: version append on activate, compare delta math, restore =
  new row not mutation.

## Cross-cutting conventions (every PR)

- agent-home: i18n en + zh-Hant, `data-appmcp-hint` coverage (ratchet
  test stays green), `route-roles.json` for new routes, `ActionButton`
  for async actions, vitest + `tsc --noEmit` + eslint clean.
- backend: pytest fixtures on temp stores; E2E path exercised where
  it crosses stores (PR1 especially — real sqlite → real PG test).
- No new core model tools; the page is a read surface + two endpoints.

## Deliberately out of scope (mockup elements deferred)

- "Learned this week" strip — needs a promotion/sweep feed; revisit
  after PR7.
- Playbook semantic matching (embed playbook descriptions vs goals) —
  easy follow-on to the PR5 embedder work, deferred to keep PR5 bounded.
- Minimap/zoom chrome polish beyond React Flow defaults.
