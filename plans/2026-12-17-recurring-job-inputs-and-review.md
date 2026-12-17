# Recurring jobs: declared inputs + independent review

**Status:** PR 1 (declared inputs) merged in #1421; PR 2 (independent review) implemented, read-only (the reviewer does not run the script); PR 3 (scheduler waiting) waits for a week of PR 1 in use. Follows #1417 (workspace cron
scripts) and #1419 (duplicate-delivery guard, `next_runs` preview, failure
alerts, `scheduling-recurring-jobs` skill).

## Why

A weekly report job built by a box's own agent took six review rounds to
become correct. Every round found a new problem of the same two kinds:

1. **Inputs vs. schedule.** The job ran before its data folder arrived; then a
   second input (a cost file made by the same team that makes the reference
   report) turned out to land hours after the main CSVs; the window was off
   by one day; paths hard-coded the year. None of these show up when the
   agent tests on a finished period, where every file already exists.
2. **Self-assessment.** The agent that built the job also judged it, and its
   reports overclaimed: stale skill text reported as removed, an in-sample
   score reported as "the real accuracy".

The skill (v1.1.0) now asks for an input inventory, calendar checks, an
honest backtest and evidence-quoting reports. Skills are advice; the two
pieces below make the platform check the same things.

## A. Declared inputs on a cron job

**Shape.** `cronjob` create/update accepts an optional `inputs` list:

```yaml
inputs:
  - label: orders CSV (PRIME)
    glob: /opt/data/<mirror>/{yyyy}/{yyyy}-{mm}/{period}/PRIME/**/export_orders_*.csv
  - label: cost file (PRIME)
    glob: /opt/data/<mirror>/{yyyy}/{yyyy}-{mm}/{period}/PRIME/**/*purchases history*.xlsx
period: weekly-monday      # how {period}/{yyyy}/{mm} are derived from a fire time
```

`period` is one of `daily`, `weekly-<weekday>`, `monthly`; tokens expand
from the period a fire time belongs to (for `weekly-monday`, the Monday on or
before the fire time).

**Arrival profile.** On create/update (and lazily on `cronjob list`) the
tool expands each glob for the last 4 periods, takes the newest matching
file's mtime per period, and stores `{label: [arrival iso, …]}` on the job.
`_run_preview` (`tools/cronjob_tools.py`) adds:

- `inputs_arrival`: per label, weekday + time for each of the 4 periods.
- `warnings`: one line per `next_runs` entry that fires before the latest
  input's usual arrival ("Mon 12:00 runs before *cost file (PRIME)*, which
  arrived Mon 12:23 / Tue 12:22 / … in the last 4 periods"), and one per
  input with no match in any past period ("check the glob").

**Runtime (phase 2).** Before a `no_agent` script fires, the scheduler
expands the globs for the current period; if a required input is missing it
records `last_status: "waiting"` (a skipped status — leaves
`consecutive_failures` unchanged) instead of running the script. A
`wait_until` (e.g. `tue 10:00`) turns waiting into an error after that time,
so the existing two-failures Needs-you alert fires. This moves the
"waiting for input" logic every script reimplements into one tested place.

**Access.** Globs are expanded as the job's execution user (the restricted
agent user for workspace scripts — `cron/script_paths.agent_user()`), so the
preview never reveals files the agent couldn't list itself.

**Footprint.** No new tool; two optional fields on the existing `cronjob`
tool and on `hermes cron create/edit`. Stored in `jobs.json` beside
`script`. Docs: `website/docs/guides/cron-script-only.md`.

**Tests.** Token expansion per period kind (incl. month/year boundary);
arrival profile from a temp tree with controlled mtimes; warning when a fire
precedes arrival and not when it follows; phase 2: missing input →
`waiting`, after `wait_until` → `error` and the failure counter increments;
glob expansion runs as the agent user.

## B. Independent review before a recurring job counts as done

**Trigger.** When a recurring job with a `script` is created, or its
`script`/`schedule`/`inputs` change, the job gets `review: {state:
"pending"}`. The job still runs on schedule — review never blocks
execution — but deliveries from an unreviewed job carry "(unreviewed)" in
the cron output header.

**Reviewer.** A one-shot background session on a different model
(`cron.review.model` in `config.yaml`; default: the box's strongest
configured model that is not the job creator's) gets read-only access to
the script tree and the input folders, the `scheduling-recurring-jobs`
checklist, the job's `next_runs`/`each_run_executes`/`inputs_arrival`, and
the creating session's final report. It must answer each checklist step
pass/fail with the command and output that support it, and may run the
script only with `--no-deliver` (or not at all if the script has no such
flag — that itself is a finding).

**Result.** Stored on the job (`review: {state: passed|findings, at,
model, findings: [...]}`) and raised as one Needs-you item for the job's
owner ("Review of *bm-weekly-report*: 3 findings"), deduped on job id +
script hash. The owner can mark findings resolved; a later change to the
script re-opens review.

**Why not a skill-only rule.** The rule already exists in the skill; the
failure was that the same agent graded itself. A different model with a
fixed checklist is the cheapest independent check that runs every time.

**Cost and limits.** One review per material change, capped by
`cron.review.max_turns`; off by default on boxes without a second model
(`cron.review.enabled`). Review sessions are separate conversations, so no
prompt-cache impact on the creator's session.

**Tests.** Pending state on create and on material update (not on
pause/resume); Needs-you dedupe; reviewer toolset is read-only plus
`--no-deliver` runs; disabled config → no review, no header.

## Order

1. A (preview + warnings) — small, catches the arrival class of bugs at
   creation time.
2. B (review) — independent of A, but uses A's arrival profile when present.
3. A phase 2 (runtime waiting) — after A has run on real jobs for a few
   weeks and the globs are proven.

## Open questions

- Should an unreviewed job's deliveries be held back instead of labelled?
- Which model reviews on boxes with only one configured model — skip, or
  same model with a fresh session (weaker, but still not self-grading)?
