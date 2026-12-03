# Goal measurements UI + unlinked-project suggestions

Date: 2026-12-03. Follow-up to Goal Atlas (7-PR series complete).

## Requirements (user, 2026-12-03)

1. **UI to manage goal measurements** under `settings/entity-goal`. Measurements
   belong to each goal/sub-goal. When a goal has sub-goals, a **weighted-average
   formula** rolls their scores up; the user can adjust weights, the agent
   proposes defaults. **Invariant: sibling weights always sum to 100%.**
2. **Automatic suggestion to link a project to a goal**: projects with activity
   but no goal link get a `link_project` suggestion at the best-fit goal; when
   no goal fits, a `new_sub_goal` suggestion under the **best-fit existing
   goal** creates a landing spot so the project can be linked eventually.

## Existing machinery (verified)

- `goal_metrics(goal_id, name, target, current, unit, source_query, cadence,
  direction, last_measured_at)` — `GoalRegistryStore.add_metric` upserts by
  (goal_id, name); `list_metrics`, `set_metric_value`, `set_metric_target`.
  **No `remove_metric` exists — add it.** `GoalTree.set_primary_metric`.
- `evaluation_methods` — user-owned, agent-immutable rubric rows;
  `GtsCentre.set_evaluation_method` refuses the agent + audits (C5/C7–C9).
  `method_json.weights` already holds **metric weights**
  (`score_from_metrics(metrics, weights)` normalizes a weighted mean).
- Parent score today: `GtsCentre._recompute_goal_score` →
  `rollup_score(child_scores)` weighted by `priority_weight(child.priority)` —
  **no stored child weights**.
- HTTP surface: `goals_api.py` has ONLY `/entity` GET/PATCH + `/purpose`.
  **No goal-metrics/weights HTTP API exists.**
- Suggestion engine: `goal_suggestions.py` generates per-goal suggestions
  during `run_suggestion_pass`; `link_project` fires only when a project
  already produces evidence for the goal's metrics — the inverse scan
  (unlinked project → find/create its goal) does not exist.
- UI: `EntityGoalSection` (settings/entity-goal) edits title/description only.

## Design decisions

### Child weights live in the parent's evaluation method

`method_json` gains an optional `child_weights` key (`child_goal_id → pct`).
Rationale: how a parent weights its children **is** how it measures — the
evaluation method is already the user-owned, agent-locked, audited home for
scoring policy. No new table; the existing `set_evaluation_method` gate +
audit apply for free. `validate_evaluation_method` passes unknown keys.

- `_recompute_goal_score` reads `child_weights`; a listed child uses its
  stored pct, an unlisted child falls back to `priority_weight`. The mean is
  scale-invariant, but the **storage contract is sum=100** (validated +
  normalized on write so the UI invariant holds).
- Defaults ("agent proposes"): `normalize(priority_weight)` across children —
  identical to today's rollup, so adopting defaults never moves a score.
  Metric-weight defaults: equal split across measurable metrics.

### Measurements API (new `goal_measurements_api.py` router)

All routes resolve principal, C2-404 on invisible goals, **user-only writes**
(same gate/audit as `set_evaluation_method` / goal_management writes):

- `GET /api/registry/goals/{id}/measurements` → `{metrics[], method
  {measurable, weights, child_weights}, children[{id,title,score,weight,
  weight_source}]}`
- `PUT …/measurements` → merge `{weights?, child_weights?}` into the
  existing method (preserve other keys), normalize each group to sum=100
- `POST …/metrics` → `add_metric` (name, target, unit, direction, cadence,
  source_query); `PATCH …/metrics/{name}` → field updates;
  `DELETE …/metrics/{name}` → new `remove_metric`
- `POST …/metrics/{name}/primary` → `set_primary_metric`
- `GET …/measurements/suggest` → proposed `weights` + `child_weights`

### Settings UI (new `GoalMeasurementsSection` on entity-goal page)

Goal picker (visible goals tree) → per goal: metric rows (edit
target/current/unit/direction/cadence, delete, ★ primary), add-metric row,
and — when children exist — a child-weight editor (per-row % inputs, live
sum badge, "Suggest" fills agent defaults, save blocked unless sum=100).
i18n en + zh-Hant, ActionButton, `data-appmcp-hint`s, `route-roles.json`.

### Unlinked-project arm (`goal_suggestions.py`)

New project-centric scan inside `run_suggestion_pass` (after per-goal passes):
active projects with recent runs but no `project_links(kind='goal')` → rank
visible goals by token overlap + (when configured) embedding cosine over
`project name+description` vs `goal title+description+metric names` →

- best ≥ link threshold → `link_project` suggestion, `attach_goal_id` = best
- best < threshold but a nonzero candidate exists → `new_sub_goal` under the
  best-fit goal, title from the project, payload notes the future link
- no candidate at all → `new_sub_goal` under the entity goal

Dedupe against suggested/declined rows (tombstones honored).

## PR breakdown

| PR | Scope | Depends |
|----|-------|---------|
| 1 | `remove_metric` + `goal_measurements_api.py` (weights via method, metrics CRUD, suggest) + `rollup_score` honoring `child_weights` + tests | — |
| 2 | `GoalMeasurementsSection` settings UI + BFF routes + i18n | PR1 |
| 3 | Unlinked-project arm in `run_suggestion_pass` + tests | — (parallel with 1) |

Deferred: editing observation/scoring prompts in the UI (method text stays
CLI-only this round); task-side weights (goals only per request).
