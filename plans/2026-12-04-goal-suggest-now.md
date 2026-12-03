# Goal Atlas: "Evaluate now" button + nightly suggestion pass

**Status: implemented** (branch `feat/goal-suggest-now`).

User ask: a button that runs the suggestion evaluation on demand, plus an
automatic pass in the middle of the night — instead of only the weekly
review-pass.

## Pieces

1. **`hermes goal suggest` CLI** (`goal_tree_cmd.py`) — mirrors the
   review-pass atlas step: peek run-close `marked_goal_ids` →
   `corr.refresh_goal` per marked active goal → drain marks →
   `run_suggestion_pass(store, goals, marked=marked, deliver=deliver)`.
   `--no-deliver` skips the needs-you raises.
2. **`POST /api/registry/goals/atlas/suggest-run`** (`goals_atlas_api.py`) —
   `?as=` off, `_require_human` (§8.1), spawns
   `_spawn_hermes_action(["goal","suggest"], "goal-suggest")`; log file
   registered in `_ACTION_LOG_FILES` → progress via the existing
   `GET /api/actions/goal-suggest/status` (`_ADMIN`).
3. **`deploy/hermes-goal-suggest.service` + `.timer`** — nightly at
   **18:40 UTC + ≤15m jitter = 02:40 HKT** (the `hermes-rag-ingest`
   convention, box runs UTC), `Persistent=true`, same hardening block as
   `hermes-review-pass.service`, `User=hermes`,
   `HERMES_HOME=/opt/data/hermes-home-staging`. Installed on both boxes as part of the timer-parity pass (HSD had
   never received any timer units — see below); `deploy_state.py`'s
   `hermes-*` glob picks the installed files up for drift checking.
4. **"Evaluate now" in the atlas Decision list** (`DecisionList.tsx`) —
   header `ActionButton` → BFF `POST /api/goals/atlas/suggest-run` → poll
   `GET …/status` every 2.5s until the spawned process exits →
   `router.refresh()` on exit 0; surfaced failure/timeout messages
   otherwise (10 min ceiling). en + zh-Hant strings, `route-roles.json`
   entries for both BFF paths.

## Design notes

- The pass is global (every active goal), so the button lives on the
  decision card rather than per-goal UI.
- Reuses the review-pass sequence verbatim — no second implementation of
  "what a suggestion pass is" to drift apart.
- Timer is deliberately separate from `hermes-review-pass.timer` (weekly
  Mon 08:00): the review pass does other work too; this unit only runs
  `goal suggest`, so it stays cheap when caught up (deterministic arms
  for all goals; heavy arms only for marked goals; one unlinked-project
  scan).

## Verification

- `hermes goal suggest --help` renders; ruff clean.
- Backend: 23 atlas-API tests incl. new spawn/403/500 cases — green.
- Frontend: tsc + eslint clean; 164 vitest incl. a new evaluate-now
  flow test — green.
- Post-merge ops: install + enable the timer on Leo's box, redeploy both
  boxes.
