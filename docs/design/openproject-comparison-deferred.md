# OpenProject comparison: what we took, what we deferred

**Date:** 2026-12-27 · **Review date: 2027-01-10** · **Status:** four small
improvements in this batch, three larger ones deferred to the review

We compared our board, Projects and run model with
[OpenProject](https://www.openproject.org/), a mature open-source project
tracker. It is built for people planning work over months. Ours is built for
agents that claim, run and hand back cards within hours. We copy a mechanism
only where both share the problem.

## In this batch

Each is additive and has its own pull request. Check that each has merged
before relying on it at the review.

| Improvement | Problem it addresses |
| --- | --- |
| `lock_version` on cards | Two editors saving over each other without noticing |
| Narrowed, typed `task_links` | A link between cards that does not say what kind of link it is |
| Named checkpoint gate metadata | A hold that says "waiting" but not for which decision |
| Truncated edit diffs and historical step hints | "Was edited" without what changed; no sense of how long a step usually takes |

The fourth works as follows:

- An edit to a card's title, body, assignee, priority, skills, model override,
  runtime limit or retry limit writes a `task_updated` event holding
  `{"changes": {field: {"old", "new"}}}`. Text is capped at 200 characters plus
  `…`. A write that changes nothing writes no event.
- `step_hints` gives the median duration of a step over the project's last 20
  ended runs, once it has at least two completions. It is shown as
  `typical ~4m`. Progress stays a count of finished cards.
- There is no cost hint. Cost is recorded per run trace, not per step, so a
  per-step figure would mean one trace read per card. Reconsider it if the
  ledger ever stores cost per card.

## Deferred

### 1. Workflow transition matrix and `workflow_template_id`

**What it is.** OpenProject declares which status may follow which, per type
and role. Ours are implied by the SQL guards of each function. `tasks` already
has `workflow_template_id` and `current_step_key`, but only filters read them.

**Why deferred.** `running -> review -> done` can only be enforced in the
kernel, on the path every worker uses to finish a card. That code sits in
`kanban_db.py`, which is about 10,000 lines, beside claims, retries and
dispatch.

**Risks**

- A missing edge strands a card: the worker finished but cannot say so.
- Recovery paths (reclaim, timeout, circuit breaker, reopen) make transitions a
  hand-drawn matrix would easily omit.
- A project with one profile has nobody else to review. A strict rule would
  deadlock it or let the author approve their own work under another name.

**Reconsider on 2027-01-10 if** any of these holds:

- cards reached `done` without a review their project expected;
- two or more fixes in the period were for an illegal status change;
- a second workflow shape is needed that playbook checkpoints cannot express.

**Design notes**

- First extract a dedicated module (for example `kanban_transitions.py`) out of
  `kanban_db.py`, with no behaviour change. It owns the table of
  `(from, to, actor kind)` and one `transition()` that runs the guarded
  `UPDATE` and appends the event.
- Derive the first table from the transitions the code makes today. Log
  violations before refusing any.
- `workflow_template_id = NULL` keeps today's behaviour. Enforcement is opt-in
  per template, so existing cards need no migration.
- For a solo-profile project, `review` resolves to a person (the project lead)
  or the template drops the step explicitly. It never self-approves silently.
- System recovery is its own actor kind, with its own edges.

### 2. Card `position` and an assignee action board

**What it is.** OpenProject's boards keep a manual order, and its action boards
change an attribute when a card is dragged: dropping a card in a person's column
assigns it.

**Why deferred.** Order already means something here. The dispatcher takes
cards by `priority DESC, created_at ASC`, and the work queue separately ranks
model work by the requester's role. A third order that looks like
"runs next" but is not would mislead.

**Risks**

- People drag a card to the top and expect it to run first.
- `priority` rises with importance, while in `work_queue` 1 is the most
  important. Mixing the two scales inverts the order.
- Reassigning by drag resets the card's failure count, and a slip of the finger
  is easy. A running card must be stopped before it can be reassigned.
- Drag and drop competes with scrolling on a 390px phone.

**Reconsider on 2027-01-10 if** any of these holds:

- users ask to order cards within one priority, or use `priority` only to do so;
- projects commonly have three or more active assignees;
- an approved Figma mockup exists.

**Design notes**

- `position` is display order inside a column and breaks ties only:
  `priority DESC, position, created_at`. It never overrides `priority`, and it
  does not reach `work_queue` role priorities.
- Use sparse values so one move writes one row, and send `lock_version` with
  the move so a stale board is refused, not merged.
- A drop calls the existing assignment path, so its access checks and
  `task_updated` event apply. Offer undo.
- At 390px show one assignee at a time with a picker, and a "Move to…" menu
  in place of dragging. The menu is also the keyboard path on desktop.
- **A Figma mockup is required before any code**, covering 390px and desktop,
  with empty, running-card and refused-move states.

### 3. Explicit `waiting` for phase gates, mentions and `/inbox`

**What it is.** OpenProject has phase gates as records, and routes `@mentions`
and watched changes to one notification centre. Here a run can already be
`waiting` when a budget stops it, but a checkpoint hold is derived on read from
the cards (`awaiting_continue`) while the run still says `running`.

**Why deferred.** Storing the hold adds a second source of truth to a state
machine with several writers: the run engine, the reconciler, the Continue
route and stalled-run detection. Mentions also need to know who a name refers
to, which the board does not.

**Risks**

- A stored `waiting` that disagrees with the cards leaves a run that nobody can
  continue, or one the reconciler fails as stalled.
- `waiting` would mean both a budget stop and a gate, and Continue must not
  clear the wrong one.
- A mention resolved without an access check can notify someone about a project
  they may not see.
- Watching every change makes the inbox noise, and people stop reading it.

**Reconsider on 2027-01-10 if** any of these holds:

- a held run was shown as running or stalled, and someone acted on that;
- people miss checkpoint decisions despite the existing "Needs you" list;
- comments regularly name a person who then never sees them.

**Design notes**

- Audit first. List every reader and writer of the run status, including the
  reconcile and doctor paths, and what each does with `waiting`. Do not add the
  state until each has a decided answer and a test.
- Store the reason with the status (`gate` or `budget`) and the gate's name from
  the checkpoint metadata. The reconciler repairs any disagreement in favour of
  the cards.
- Resolve `@name` to a principal in the gateway, where identities and access are
  known, when the comment is written. Store the resolved id, and leave an
  unknown or unauthorised name as plain text.
- **Do not add a seventh task store.** The
  [inventory](task-and-todo-structures-inventory.md) counts six. `/inbox`
  aggregates by reading existing records and notifications, as "Needs you" does
  now. A mention is a notification that links to its card.
- Default watching to the requester and the assignee, and collapse repeated
  changes to one card into one entry.

## Deliberately not copied

- **Working-day Gantt calendars.** Agents do not keep office hours, and cards
  last minutes or hours. Dependencies and schedules already cover order and
  timing.
- **EAV custom-field schemas.** Storing arbitrary fields as rows makes every
  read a join and leaves values untyped. A field worth having gets a column.
- **Weighted ETA bars.** Step times vary with model, input and retries. A
  percentage weighted by past durations looks exact and is not. We show finished
  cards, and past medians labelled as typical.

## At the review

For each deferred item, record one decision: build, defer again with a new
date, or drop. If no trigger has fired, the default is to defer.
