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

One page per goal — the "Goal Atlas". v2 is **graph-first** (per user feedback):

1. Header — goal title, score ring, MEASURABLE + eval-source pills.
2. **Measurements strip** — one score ring (weighted mean of all metrics)
   plus per-metric rows: raw value vs target, direction (↑ at_least /
   ↓ at_most), source/cadence, PRIMARY chip, NEEDS TARGET state for
   unmeasured metrics (`goal_asks` monitor path). Answers "multiple
   measurements → one rolled-up score, never multiple rings".
3. **ATLAS correlation graph** — node-edge canvas: goal hub → projects →
   skills (solid = observed, dashed = suggested, grey = locked/grant);
   data nodes on a bottom rail; Δ labels on edges. Shows *why* an edge is
   suggested: goal→skill dashed skips a hop that goal→project→skill
   observed edges make explicit.
4. **Goal tree** (graphical) — hierarchical nodes with score chips and a
   dashed purple ghost "+ suggested sub-goal" under an un-decomposed leaf.
5. **Needs your decision** — now five suggestion types with TYPE chips:
   NEW SUB-GOAL / NEW METRIC (purple — structural), LINK PROJECT /
   BIND PLAYBOOK / ADOPT INPUT (amber — edges). Covers the three gap
   cases: no goal↔project link, insufficient measurements, no sub-goal
   breakdown.
6. "Learned this week" — promoted skills, newly auto-linked data.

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
  https://www.figma.com/design/E8EJT3ndMEpircPB0z08nR — v1 list-first
  (node `2:2`) + v2 graph-first (node `7:2`, 1280×1256) side by side,
  verified by screenshot.
- **Canva** (AI-generated interpretation): v1 `DAHclCjs-3Q`
  (https://canva.link/w3y6hrfj3tyjty3), v2 graph-first `DAHcl5wGoCY`
  (https://canva.link/zxxil4bepijwha8) — verified via PDF export (first
  `website`-format attempt, `DAHclOjVu78`, rendered blank — superseded).

## Implementation notes / gotchas found

- `use_figma`: `primaryAxisSizingMode` accepts only `FIXED|AUTO` (not `FILL`);
  `resize()` locks BOTH axes to FIXED — auto-layout frames must be repaired by
  resetting the height axis to AUTO after any resize, or children overflow.
- Canva `create-design` with `format="website"` produced a `design_type:
  unknown` design with empty content — prefer named formats like
  `Presentation` that export cleanly.

## Build plan (if approved)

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
