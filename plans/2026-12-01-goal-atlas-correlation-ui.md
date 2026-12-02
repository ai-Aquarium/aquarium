# Goal Atlas — auto-correlation surface for Goals ↔ Playbooks ↔ Skills ↔ Data

Status: **mockup phase** — UI mockups produced (Figma + Canva), feature not implemented.

Date: 2026-12-01

## Context

Conversation analysis compared the two organizational axes already in the
codebase — GTS (Goal → Task → Skills, FG-18/C9, `hermes_cli/gts.py`,
`goal_registry.py`, `task_registry.py`) and the profile-centric execution axis
(Agent → Projects → Skills, FG-29/FG-32, `projects_db.py`, `projects_run.py`).
They interlock today at `project_links` (`kind=goal`), `goal_progress_hook`,
shared kanban tasks, and the shared skill library.

The identified gap: the system accumulates rich evidence about *which agents ran
which projects, with which playbook revisions and skills, producing which
outputs* — but nothing joins that evidence back to goals. Today a goal page
cannot answer "what actually moved this score?" or "which playbook/skill/data
correlates with progress?"

## Proposed feature: three-tier correlation graph

### Tier 1 — Observed edges (fully autonomous, bookkeeping only)

Everything below is already recorded; it needs joining, not inference:

| Correlation | Existing source of truth |
|---|---|
| Goal → Projects | `project_links` (`kind=goal`), `projects create --goal-id` |
| Goal → Tasks → Runs | `task_goals` M:N + kanban `task_runs` (profile, outcome) |
| Goal → Playbooks | `project_run.playbook_rev` → `project_playbook` revisions |
| Goal → Skills | `skill_ledger` per-use rows (`project_slug`, `kanban_task_id`, `version_id`, outcome) |
| Goal → Data (inputs) | `project_links` (file/sample/reference/memory/conversation/url) |
| Goal → Data (outputs) | `outputs` rows — declared → delivered (`--ref`) → accepted |
| Agent → work | FG-34 `profile_capabilities.capability_card` |

A rollup writes these into one additive table, e.g.
`goal_correlations(goal_id, kind ∈ {project,playbook,skill,data}, ref,
edge_source='observed', evidence_json{run_ids, ledger_rows})`. No model calls.

### Tier 2 — Inferred edges (autonomous computation, suggested not activated)

- **Outcome attribution** — correlate playbook-rev/skill usage under
  goal-linked runs against `observed_state` history + run verdicts + human
  scores: `playbook v3 → goal: n=8 runs, avg metric Δ +2.1, human 4.2/5`.
- **Semantic relevance** — reuse the `profile_skill_suggestions` seam
  (LLM-score description vs. goal text + SOUL, cached by hash) for unlinked
  playbooks/skills/data vs. goals; FG-21 embeddings for vector similarity.

All Tier-2 output lands as `status=suggested` rows with confidence + evidence.

### Tier 3 — Activated edges (human-gated, existing "propose, never cross" rule)

```
observed ──(facts)──▶ recorded automatically
inferred ──(scored)─▶ needs-you item / digest row → human activates
grants/methods ─────▶ never autonomous (hard boundary)
```

## Autonomy boundary

Never autonomous (already encoded in the codebase):
1. Binding a data source to a goal's locked evaluation method (`observation.ref`)
   — system may *propose* via the C6 ask path; only the user sets it.
2. Skill/tool grants (narrow-never-grant rule).
3. Activating playbook revisions/directives.
4. Accepting outputs as evidence — only `outputs accept` counts.

Autonomous-with-review:
5. Link-type edges (data→goal, playbook→goal) at high confidence → weekly
   correlation digest the user prunes (declined = never re-suggest).
6. Skill→task links under an authorized parent (already permitted in GTS).
7. Profile/track-record routing (FG-34 capability cards, evidence improves
   "strong fit" reasons).

## The UI this mockup explores

One page per goal — the "Goal Atlas". v4 (current) is **level-scoped,
library-rendered** — v3 was graph-first + tree-scoped:

**v4 additions**
- **Graph library, not hand-drawn** — `@xyflow/react` (React Flow) +
  ELK.js layered (Sugiyama) auto-layout: custom node components, solid/
  dashed edge types, pan/zoom + minimap built in. agent-home is
  Next.js 15 / React 19 — no graph lib currently installed.
- **One level at a time** — the graph shows the focused goal's direct
  children only, each aligned to its project→skill→data columns; deeper
  descendants collapse to a `▸ N deeper` affordance on the node.
  Breadcrumb chips (`Revenue › Sourcing cost`) + "level N of M" caption
  keep position; clicking a node drills in.
- **Jump-to-suggestions** — JUMP TO SUGGESTIONS rail card lists each
  pending suggestion with its level path (e.g. "Level 1 · jump up");
  `GO ▸` re-scopes the graph to the level where it lives. Works with
  the S# parity model: badge on graph = row in decision list = same
  action.

**v3 additions**
- **Projects bind to sub-goals, not the root** — the graph's left column
  IS the goal tree (root → children → ghost grandchild, elbow
  connectors); project/skill/data columns align to the goal row they
  belong to. Deep trees are handled by a **scope control**: Focus
  (any goal node) × `node | subtree | full tree`.
- **Suggestion parity** — every suggestion is one object with an S# id
  and one color (purple = structural, amber = edge). The same S# badge
  appears on the graph element and on the decision-list row; clicking
  the badge or the button performs the same action.
- **Graph versioning** — every Activate writes a new graph version.
  Version rail lists v14/v13/v12 with deltas (+edges, Δ, score at that
  version), `view` opens a read-only snapshot, `Compare v13 ↔ v14`
  overlays deltas (new edges tagged "NEW in v14"), and restore copies a
  version forward — history is never rewritten.

**v2 elements retained**
- Metrics strip: one rolled-up score ring + per-metric rows
  (raw value/target, ↑/↓ direction, PRIMARY chip, NEEDS TARGET state).
- Edge legend: solid = observed, dashed = suggested, grey = locked.
- Decision list with typed suggestion rows: NEW SUB-GOAL / NEW METRIC
  (purple — structural), LINK PROJECT / BIND PLAYBOOK / ADOPT INPUT
  (amber — edges), covering the three gap cases: no goal↔project link,
  insufficient measurements, no sub-goal breakdown.
- "Learned this week" strip.

### Metric model grounding (verified in `hermes_cli/goals.py`)

- `goal_metrics` supports N named metrics per goal; `primary_metric`
  column names the headline; score = weighted mean of
  `progress_fraction` × 100 (`score_from_metrics`, gts.py).
- Directions: `at_least` / `at_most` — both normalize to 0–1 progress.
- States: unmeasured (`target NULL` → monitor asks via `goal_asks`),
  stale (cadence missed), achieved (`metrics_all_achieved` → goal done).
- Who sets what: eval method + targets = user-owned (agent refused,
  audited); metric *values* are agent-recordable (`advance_metric`,
  `set_metric_value` under writable goal) or `source_query`-refreshed.
- UI gap: `/graph` is read-only, `/settings` has entity-goal text only —
  no metric-management UI exists in agent-home; today it's chat/CLI.

## Deliverables so far

- **Figma** (editable layers, dark agent-home visual language):
  file `E8EJT3ndMEpircPB0z08nR` "Aquarium — Goal Atlas mockup",
  https://www.figma.com/design/E8EJT3ndMEpircPB0z08nR — three iterations
  stacked vertically: v1 list-first (`2:2`), v2 graph-first (`7:2`),
  v3 scoped-tree + S# parity + versioning (`9:2`, 1280×1366),
  v4 level-scoped + jump-to-suggestions (`17:2`, 1280×990), all
  screenshot-verified.
- **Canva** (AI-generated interpretation): v1 `DAHclCjs-3Q`
  (https://canva.link/w3y6hrfj3tyjty3), v2 graph-first `DAHcl5wGoCY`
  (https://canva.link/zxxil4bepijwha8), v3 scoped-tree + versions
  `DAHcl2AYK9g` (https://canva.link/1jq53sfzzw3d6v8) — all verified via
  PDF export. `DAHclOjVu78` (website format) rendered blank and
  `DAHcl2Axkyw` (over-long v3 brief) exported a broken placeholder —
  both superseded; tight single-screen briefs work, exhaustive ones break.
  **v3 graph panel fixed post-hoc**: Canva AI had composited a baked
  raster graph under misaligned live overlays (doubled/overlapped
  labels). Repaired via an `edit-design` transaction: rendered the panel
  locally (PIL, matching the Figma `9:2` spec), uploaded via
  `create-upload-url`, `insert_fill` over the region, opacity-0'd the
  ~60 legacy layers. The Figma `9:2` frame remains the canonical
  editable version for implementation.
- **Canva v4** `DAHcmKEwKes` (https://www.canva.com/d/WlloTCyPJrUYefX) — level-scoped
  page placed as a single PIL-rendered full-bleed image (pixel-faithful
  to the Figma `17:2` spec); user cannot open Figma so Canva is the
  viewing surface. Gotcha: `create-design` for this brief produced a
  portrait `unknown`-type canvas (374×794) — `resize-design` to a
  custom 1920×1080 copy fixed the page size before `insert_fill`.
- **Canva v5** — same design `DAHcmKEwKes` updated in place (v4 render
  hidden, v5 render `MAHcmPQTHJ4` full-bleed on top). Adds the two
  dimensions requested after v4:

### v5 spec — goal-hierarchy traversal + agent dimension

**Traversal flow (the key usage path):** left rail is a real
GOAL HIERARCHY navigator — `▾/▸` chevrons expand/collapse each level,
score chip per node, `VIEWING` marker + teal outline on the focused
goal, amber dot = pending suggestions at that node, `S#` chips where a
suggestion lives (incl. purple ghost row `+ dual-sourcing index`).
Clicking any row re-scopes the graph, decision list and rails to that
goal. Upward nav: breadcrumb `⌂ Revenue › Sourcing cost` + `↑ parent`
chip; `◎` mark on sub-goal nodes in the graph = click to focus;
`▸N deeper` on collapsed rows. A `viewing path` summary box anchors the
rail footer.

**Agent dimension** (agents = Hermes profiles; attribution exists via
`tasks.assignee` → `task_runs`): `Agent: all ▾` filter chip in the
toolbar scopes the whole page to one agent's contribution; colored
initial-dot chips on every project/skill/data node show which agents
worked it (a multi-agent project shows stacked chips, e.g.
`supplier-negotiation` = growth+ops); `AGENTS ON THIS GOAL` rail card
shows per-agent runs / Δ / evidence-share bars; `S6 · ASSIGN AGENT`
suggestion type extends the decision layer to agent routing.

**Implementation notes:** agent share = grouped `task_runs.assignee`
deltas under the goal's linked projects; the Agent filter is a query
param on the same correlation query, not a separate dataset.

### v6 spec — hierarchy view toggle, column filters, suggestion attach hints

Same Canva design updated in place (v5 render hidden, v6 render
`MAHcmOOIFMM` on top). Three additions:

1. **Hierarchy view toggle** — `≡ tree | ⬡ graph` segmented control in
   the GOAL HIERARCHY card header. Tree = the collapsible row list;
   graph = the same hierarchy drawn as a node diagram on the React Flow
   canvas (preview inset in the rail shows what graph mode renders).
2. **Column filters on the level graph** — FILTER strip in the ATLAS
   panel header: `▣ projects 2 ▣ skills 3 ▣ data 2 ▢ locked 1
   ▣ suggested 3` toggles + `showing 7 of 8 nodes · 1 filtered` count.
   Filtered nodes leave a faint dashed placeholder (`legacy-csv-cleaner
   — LOCKED · filtered out`) so nothing vanishes silently.
3. **Suggestion attach hints** — every suggestion states where it
   lands: ghost nodes carry a dashed attach edge + `S#` badge at their
   parent in the graph (`+ dual-sourcing index` → Sourcing cost,
   `attaches under focus ↑`); ghost rows sit under their parent in the
   tree; the hero shows a dashed `+ monthly-revenue.csv` ghost box on
   the metric strip (S5 attaches there); each decision row names its
   target in the `at` column (`at Payment terms`, `at Revenue · L1`,
   `at Revenue metrics`, `at supplier-negotiation`).

### v7 spec — one goal at a time

User correction on the correlation-graph scope (2026-12-02): **the graph
shows exactly ONE goal node** — the one selected in the tree navigator —
fanning out to its working set. No parent column, no sub-goal column.

- Columns: `FOCUSED GOAL → PROJECTS → SKILLS → DATA` (4 cols, wider
  nodes). The focused goal node is the only goal rendered; its edges
  fan out to bound projects, projects to skills used, skills to data.
- Hierarchy traversal is 100% the tree navigator's job (click row →
  re-scope) plus breadcrumb / `↑ parent` / suggestion `GO ▸` jump.
  Graph legend: `switch goals via the tree ←`.
- Suggested *sub-goals* (S1) therefore attach visually in the TREE only
  (ghost row under parent); suggested *project/skill/data* attachments
  attach in the graph (`supplier-negotiation` dashed + `suggested edge
  — attaches to focus ←`, S3).
- Same Canva design updated in place (v6 hidden, `MAHcmKla-ok` on top).

## Implementation notes / gotchas found

- `use_figma`: `primaryAxisSizingMode` accepts only `FIXED|AUTO` (not `FILL`);
  `resize()` locks BOTH axes to FIXED — auto-layout frames must be repaired by
  resetting the height axis to AUTO after any resize, or children overflow.
- Canva `create-design` with `format="website"` produced a `design_type:
  unknown` design with empty content — prefer named formats like
  `Presentation` that export cleanly.

## Build plan (if approved)

**Detailed PR breakdown: `plans/2026-12-02-goal-atlas-impl.md` — 7 PRs.**
The numbered list below is the condensed version of that plan.

1. `goal_correlations` rollup table + on-run-close/daily writer (Tier 1).
2. Outcome-attribution scorer + suggestion writer (Tier 2) behind a digest
   cadence; reuse `profile_skill_suggestions` LLM-score seam.
3. agent-home page: `/goals/<id>/atlas` (or a tab on `/graph`) rendering the
   mockup layout; needs-you surfacing for suggested edges via the existing
   NeedsYouPanel.
4. Authority gates: Activate/Decline endpoints enforce the same session-less
   refusal as outputs accept / playbook activate. NEW SUB-GOAL activation
   routes through the agent's sub-goal create path (inside an authorized
   parent); NEW METRIC activation writes `goal_metrics` + `primary_metric`
   as a human act, same gate as the locked eval method.
5. Suggestion generators beyond edges: coverage-gap detector (sub-goal with
   no bound projects; goal with no children but unparented tasks; goal with
   <N measurable metrics) → NEW SUB-GOAL / NEW METRIC / LINK PROJECT rows.
6. **Graph versioning** — `goal_graph_versions(goal_id, version, snapshot,
   delta, actor, at)`: every Activate writes a version; compare renders
   delta overlays; restore copies a version forward (append-only, never
   rewrites). Scope query: focus node × `node|subtree|full tree` for deep
   trees.
