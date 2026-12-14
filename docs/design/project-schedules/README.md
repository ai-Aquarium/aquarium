# Project Schedules That Can't Silently Stop — Contract

## Context

When a user asks for recurring scheduled work (e.g. "every 1 hr from 08:00 to
19:00 HKT"), the project must be created with `--cadence repeatable` and its
schedule attached directly to the project rather than created as a separate
ad-hoc cron job. Previously:

1. Neither `skills/productivity/projects/SKILL.md` nor `hermes projects create --help`
   defined the three cadences (`one_off`, `repeatable`, `standing`).
2. Agents could not attach a project schedule via CLI (`deploy/hermes-tools-cli`
   did not allow `projects schedule`), so agents fell back to creating a
   detached `cronjob` running `hermes projects run <slug>`.
3. Pausing a schedule required no reason, paused jobs were hidden from
   Scheduled surfaces, and nothing reminded the owner to resume after a test
   run finished.

## Approved Fix

1. **Show paused jobs** in the Scheduled panel and Projects › Scheduled
   "Jobs not in a project" list, with pause date ("Paused since 9 Dec") and
   reason.
2. **Agent-settable project schedules:** `hermes projects schedule <slug>
   set|clear|pause|resume|show` usable from chat; `tools/cronjob_tools.py`
   refuses `create`/`update` of a job whose prompt or script runs
   `hermes projects run`, directing the agent to `hermes projects schedule`.
3. **No silent "test first" pause:** pausing a project's schedule requires a
   reason (3–200 chars). When a run of that project finishes while its schedule
   is paused, a `schedule_resume` Needs You item is raised once per run.
4. **Project check (`doctor_findings` / `derive_health`):** flag
   `schedule_paused` (repeatable project whose attached job has been paused for
   more than 24 hours, naming the pause date and reason) and `detached_schedule`
   (any project — including `standing` — with a separate cron job running
   `hermes projects run <slug>`).
5. **Cadence clarity:** define all three cadences in
   `skills/productivity/projects/SKILL.md` and `hermes projects create --help`,
   with the rule that a named run frequency maps to `repeatable`; support
   `hermes projects create --cadence repeatable --schedule "<cron>"` (stored as
   pending until a playbook is active and applied via `apply_pending_schedule`);
   warn on `create` (and include `warning` in `--json`) when a `standing`
   project's brief names a run frequency.

## Interfaces (mergeable in any order)

### A. `GET /api/activity/scheduled` (`hermes_cli/activity_running.py` `scheduled_summary`)

Existing fields are unchanged; `total`, `projects`, `cards`, `cron_jobs`, and
`next_run_at` keep counting **active** schedules only.

Added fields:

```text
paused: number                       // paused schedules the caller may see (projects + jobs)
ScheduledItem:
  state: "active" | "paused"         // optional on TS side; absent = active
  paused_at: number | null           // epoch seconds
  paused_reason: string | null
```

Paused items appear in `items` after all active ones (sorted by `paused_at`
descending) and count toward the 50-item cap only after active items. A project
whose attached cron job is paused appears as `kind: "project"`, `state: "paused"`.

### B. Project Schedule Pause/Resume REST (`hermes_cli/projects_api.py`)

Same permission as `PUT /api/registry/projects/{slug}/schedule` (owner/admin or
project lead):

```text
POST /api/projects/{slug}/schedule/pause   body {"reason": string (required, 3–200 chars)}
  -> schedule payload + {"paused": true, "paused_at": epoch, "paused_reason": str}
POST /api/projects/{slug}/schedule/resume  body {}
  -> schedule payload + {"paused": false, "paused_at": null, "paused_reason": null}
```

- Returns `422` when `reason` is missing, blank, or outside 3–200 chars.
- Returns `409` when the project has no schedule.
- Project detail and schedule payloads include:
  - `schedule_paused: bool`
  - `schedule_paused_at: number | null`
  - `schedule_paused_reason: string | null`
- `cron.jobs.pause_job(job_id, reason=...)` receives the reason.

### C. CLI & Agent-Terminal Allowlist (`hermes_cli/projects_cli.py`, `deploy/hermes-tools-cli`)

```text
hermes projects schedule <slug> set "<cron or interval>"     # repeatable only; pending if no active playbook
hermes projects schedule <slug> clear
hermes projects schedule <slug> pause --reason "<why>"       # --reason required
hermes projects schedule <slug> resume
hermes projects schedule <slug> show [--json]
hermes projects create ... --cadence repeatable --schedule "<cron>"
```

Both `projects schedule` and `projects create --schedule` are allowlisted in
`deploy/hermes-tools-cli` as the chatting person (via ticket / `--actor`).

### D. Needs You Entry (`hermes_cli/needs_you.py`)

- Source: `schedule_resume` (severity `review`)
- Stable ID: `schedule_resume:<project_id>:<run_id>`
- Raised once per run when a project run finishes (`projects_run.close_run`)
  while the project's attached schedule is paused.
- Cleared when the schedule is resumed or cleared, or when the item is
  dismissed (`POST /api/projects/{slug}/schedule/resume-prompt/{run_id}/dismiss`).
- Context: `{project_slug, project_name, run_number, run_outcome, schedule_display, paused_at, paused_reason}`
- Actions:
  - **Resume schedule** → `POST /api/projects/{slug}/schedule/resume`
  - **Keep paused** → dismiss (`POST /api/projects/{slug}/schedule/resume-prompt/{run_id}/dismiss`)
  - **Open run** → link to `/projects/{slug}/runs/{run_number}`
