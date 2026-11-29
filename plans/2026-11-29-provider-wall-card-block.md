# Provider-wall deaths block the card with the real reason (no crash loop)

Date: 2026-11-29
Branch: `devin/provider-wall-card-block`

## Problem

On the HSD box, project-run 5's intake card re-blocked itself on every
unblock. The card page kept showing the original question ("which raw
workbook?"), so it looked like the user's answer ("110426") never landed.
The real chain, verified on the box:

1. The worker's first model API call hit `HTTP 402: Insufficient Balance`
   — the box's only credential is a DeepSeek account that is out of
   credit, with no fallback provider configured.
2. The `chat -q` worker exits `rc=0` without calling `kanban_complete` /
   `kanban_block` — a clean exit with the task still `running`.
3. `detect_crashed_workers` classifies that as a `protocol_violation`,
   counts a failure (limit 1 → `gave_up`), and the card lands back in
   `blocked` with the stale original question in `latest_summary`.

Two distinct bugs:

- **Misclassification.** A provider billing/auth wall is not a crash and
  not a protocol violation — the task is fine, the *account* needs a
  human. Retrying the card can never succeed until the account is fixed.
- **Stale reason.** Even when the card did block, `latest_summary` still
  showed the previous run's question, hiding the actual failure.

## Fix

In `hermes_cli/kanban_db.py`:

- `_detect_worker_provider_wall(task_id, board)` — reads the tail of the
  dead worker's session log (`worker_logs_dir(board)/<tid>.log`, last
  32 KiB) and matches two regexes: `_WORKER_BILLING_LOG_RE` (402 /
  insufficient balance / credits exhausted / billing vocabulary) and
  `_WORKER_AUTH_LOG_RE` (rejected key/token / auth failure). Returns
  `{kind, reason}` with a human-actionable sentence, or `None`.
- `detect_crashed_workers(conn, board)` — for a dead worker whose exit
  classified `clean_exit` *or* `nonzero_exit` (a CLI may exit 0 on a
  graceful abort or 1 on the same fatal error; the log is the truth), the
  wall check runs first. On a hit the task is released `running → ready`
  with a `provider_wall` event (no `_end_run`, no failure counted), then
  after the txn `block_task(kind="capability", reason=<the real reason>)`
  routes it to `blocked` — which writes the reason into the run summary,
  fixing the stale-question display for free. Not a crash, not in the
  `crashed` return; surfaced via a new `DispatchResult.provider_walled`.
- Why `capability`: the fix a human must apply lives outside the task —
  top up the provider account or switch the card's profile. If the user
  unblocks without fixing it, `block_task`'s existing recurrence breaker
  escalates the card to `triage`, which is the correct end state for a
  loop that keeps hitting the same wall.

## Not done (deliberate)

- Did not wire the dead `KANBAN_RATE_LIMIT_EXIT_CODE = 75` sentinel into
  the worker exit path — log-tail classification covers the observed
  real-world failure (clean exit on 402) without touching the worker CLI;
  a nonzero-exit on the same wall now also routes correctly.
- Did not add an auto-retry timer — a billing wall has no quota window to
  wait out; a human must act.

## Verification

- `tests/hermes_cli/test_kanban_db.py::test_detect_crashed_workers_provider_wall_blocks_with_reason`
  — two dead workers with clean exits, one log showing the observed HSD
  402 lines: walled task → `blocked`, `block_kind=capability`,
  `consecutive_failures==0`, `latest_summary` carries the credit reason;
  the no-wall task still gets the `protocol_violation` crash path.
- Full `test_kanban_db.py`: 227 pass.
- `tests/hermes_cli` kanban/dispatch/crash sweep: green except
  `test_sigterm_with_kanban_task_env_terminates_quickly`, which fails on
  clean develop too (pre-existing macOS timing flake, unrelated).

## Follow-up on the box (outside this PR)

Run 5 stays blocked until the DeepSeek account is topped up (or a second
provider credential is configured), then unblock the intake card once —
it should run to completion from there.
