# Goal Atlas: panel maximize + suggestion flood fix

**Status: implemented** (branch `feat/atlas-panel-maximize`).

Surfaced by the first real suggestion pass on Leo's box: the `adopt_input`
coverage arm emitted one row per data_ref per overlapping project — **353
pending rows in a single pass** — which flooded the decision list and
rendered the correlation canvas black (a ~357-node layout needs zoom ~0.02
but the canvas clamped `minZoom` at 0.2, so nothing painted).

## Changes

### 1. Pending cap — `goal_suggestions.py`

- `_MAX_PENDING_PER_TYPE = 20`, enforced in `GoalSuggestionStore._write`
  where all pending rows are already fetched: new inserts of a type stop
  once pending + new ≥ 20. Updates to existing pending rows don't consume
  slots; tombstones/active stay dead as before.
- Candidates are now processed best-first (`-confidence`) so limited slots
  go to the strongest rows; capped candidates are logged.
- Covers every arm uniformly — including the unlinked-project `new_sub_goal`
  arm (same flood class: one row per unlinked project).

### 2. Canvas resilience — `flow-model.ts` + `FlowCanvas.tsx`

- `MAX_COLUMN_NODES = 24` — each column renders its first 24 nodes
  (observed edges land first, so the informative nodes survive); the rest
  collapse into a `+N more` placeholder with a faint edge so nothing
  vanishes silently. Orphan edges are dropped with their nodes.
- `minZoom` 0.2 → 0.05 so `fitView` can frame large graphs at all.

### 3. Panel maximize — the three atlas columns

- `maximized ∈ {nav, panel, rails}` state in `AtlasClient`: one column
  takes the full grid row, the other two hide; clicking again restores.
- `MaximizeButton` (inline SVG expand/restore icon) threaded via a
  `headerAction` prop into `GoalHierarchyNav`'s header, `AtlasPanel`'s
  toolbar, and `AtlasRails` → `RailCard`'s header (top card = jump rail).
- i18n `maximize`/`restore` top-level keys, en + zh-Hant.

## Verification

- Backend: 24 e2e tests incl. new cap test (20-of-25 best-first, second
  pass writes nothing, other types keep their own budget) — green, ruff.
- Frontend: tsc + eslint clean; 51 atlas vitest incl. new overflow-cap
  case (25 nodes not 30, `+6 more`, no orphan edges) — green.

## Ops note

The 356 pending rows already on Leo's box remain pending — the cap only
bounds new writes. They can be declined in bulk via the store if desired.
