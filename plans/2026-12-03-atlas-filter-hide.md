# Goal Atlas — filtered rows draw nothing (no ghost placeholders)

Date: 2026-12-03. Follow-up to `plans/2026-12-03-atlas-maximize-suggestion-cap.md`.

## Problem

The atlas canvas drew filtered-out rows as dotted `ph:`/`phg:` placeholder
nodes "so nothing vanishes silently". In practice that inverted the filter's
purpose: on a goal with 300+ correlated edges, narrowing the filter to 3
items still laid out ~356 boxes — the 3 real nodes were invisible in the
noise, and the canvas was as unusable filtered as unfiltered.

## Change

`flow-model.ts` `buildFlowElements`:

- Removed the per-column `ph:` placeholder block (filtered observed edges
  emitted a `placeholderNode` + faint `"filtered"` edge per hidden row).
- Removed the suggestion-placeholder path: suggestions whose target column
  is filtered off no longer emit `phg:` labels; `filteredSuggestionLabels`
  map deleted. Structural/agent-column suggestions continue to draw nothing
  (they live in the tree + decision list).
- Docstring updated: a filter hides items — an unchecked column renders no
  nodes at all.

`FlowCanvas.tsx`:

- `PlaceholderNode` now only ever renders `ov:` column-overflow (`+N more`)
  nodes, so it renders `data.label` directly; the `panel.filteredOut` i18n
  key was its only consumer — removed from en + zh-Hant.
- The `gone:` compare-overlay ghosts and the `ov:` overflow node are
  unchanged — different features.

## Tests

- `flow-model.test.ts`: filtered rows assert zero nodes/edges (was: one
  placeholder); suggestions-off asserts nothing drawn (was: placeholder);
  structural/agent rows assert no non-`ov:` placeholders (was: 1).
- `AtlasClient.test.tsx`: "unchecking a kind hides its nodes" asserts the
  labels are absent and no "filtered out" text renders (was: placeholder
  text present); re-checking still reveals the node.

Verified: 51 atlas vitest, 157 incl. i18n parity, tsc, eslint.
