# Scheduled panel — design & data contract

## Problem
Clicking **Scheduled N** in agent-home's top bar jumps straight to `/projects?schedule=set`. When the scheduled work is standalone cron jobs rather than projects, the Projects page shows nothing for them and the user cannot tell what is scheduled.

## Scope
1. **Scheduled panel** (`agent-home/src/components/landing/topbar/ScheduledButton.tsx`, mounted in `TopBar.tsx`): opens a dropdown on desktop / bottom sheet on phones listing everything scheduled, soonest first, grouped into **Projects**, **Cards**, and **Jobs**, with links to `/projects?schedule=set` and `/projects?schedule=set#scheduled-jobs`.
2. **Jobs section on Projects › Scheduled** (`/projects?schedule=set`): "Jobs not in a project" section (`id="scheduled-jobs"`) listing standalone cron jobs. For owner/admin, each job row opens its recent runs from `GET /api/cron/jobs/{job_id}/runs?profile=<p>&limit=20` via a new agent-home BFF route; members see rows without the runs action.
3. **Profile "Scheduled jobs" tab fix** (`agent-home/src/components/profiles/page/HistoryTabs.tsx` `CronTab`): parse ISO-string `next_run_at` values and render `schedule_display`.

Out of scope: pause, edit, and run-now actions.

## Data contract — `GET /api/activity/scheduled`
Implemented in `hermes_cli/web_server.py` (`activity_scheduled`) and `hermes_cli/activity_running.py` (`scheduled_summary`).

Existing summary fields are unchanged: `{total, projects, cards, cron_jobs, next_run_at}`.

Added fields:
```ts
items: ScheduledItem[];    // exactly the schedules counted above, same scoping / "Whose data" rules, each once
items_truncated: boolean;  // true when more than 50 matched; items holds the 50 soonest
```

```ts
type ScheduledItem = {
  kind: "project" | "card" | "job";
  id: string;                        // project id | kanban task id | cron job id
  name: string;                      // project name | card title | job name (fallback: id)
  schedule: string | null;           // human schedule (job.schedule_display, project.schedule); null for cards
  next_run_at: number | null;        // epoch seconds
  profile: string | null;            // job's profile dir; project's host profile; card's assignee profile
  owner_user_id: string | null;      // for unowned jobs counted via owns_unowned: the install owner's id
  owner_name: string | null;         // display name when cheaply resolvable, else null
  project_id: string | null;         // card's project id (and project's own id for kind="project")
  last_run_at: number | null;        // jobs: epoch seconds of last run, else null
  last_status: "ok" | "error" | null; // jobs: from job.last_status, else null
};
```

### Invariants
- **Single pass**: counts (`total`, `projects`, `cards`, `cron_jobs`), `next_run_at`, and `items` are derived from the same pass so counts and listed items never disagree.
- **Scoping**: identical to `/api/activity/running` and FG-38 "Whose data" widening (`mine`, `owners`, `personal`, `owns_unowned`). A member never receives another user's private projects, private cards, or standalone cron jobs. Unowned jobs are attributed to the install owner (`owner_user_id = mine`) only when `owns_unowned=True`.
- **Sort & bound**: sorted by `next_run_at` ascending (nulls last), then `name`. Truncated at 50 (`MAX_ITEMS`) with `items_truncated: true` when more than 50 match.
- **No-principal fail-closed**: when the multi-user datastore is unconfigured, `GET /api/activity/scheduled` returns `{total: 0, projects: 0, cards: 0, cron_jobs: 0, next_run_at: null, items: [], items_truncated: false}`.
- **Forward/backward compatibility**: TypeScript types mark `items?: ScheduledItem[]` and `items_truncated?: boolean` optional so backend and UI PRs can merge in either order.
