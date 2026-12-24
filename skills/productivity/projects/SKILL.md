---
name: projects
description: "Turn requested tasks and projects into planning Projects."
version: 1.0.0
author: core
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Projects, Productivity, Runs, CLI]
---

# Projects

A project is work that survives more than one sitting — it has a goal, a brief,
declared outputs, a playbook, and a record of every run. `hermes projects` is
the operator surface: the CLI the agent uses to read and shape that record
without going through the web page or the HTTP API. `hermes project`
(singular) is the folder-workspace command and stays separate.

## When the user asks for a project, task or to-do

"Create a task to…", "make this a project", "add a to-do to prepare the
Q3 report", "set up a project for…" are requests to **set the work up**, not
to do it. Decide which record it is, create it with the `terminal` tool, and stop:

| The request is… | Create | Then |
|---|---|---|
| one decision or reply the user must make | a to-do (`hermes todos add`, see the `todos` skill) | stop |
| work with steps, outputs, other people or more than one sitting | a project (`hermes projects create --from-chat N`) | propose playbook v1, then stop: it starts in `planning` |
| one step of an existing project | a card (`hermes projects card add <slug>`) | stop |

Do not start the work in the chat, do not run the project, and do not use
the `todo` tool (your private checklist for this chat), `project_create`
(a desktop folder workspace) or `kanban_create` (fan-out inside a run) for
these requests. Reply with the new item's short ref (see Short refs) and
say that activating it and starting the first run happen on its project page. Only do
the work now when the user explicitly asks you to do it in this chat.

Fill the brief from the conversation: the goal sentence, a description
(`--description -` reads stdin), at least one `--output`, and
`--host-profile` set to the profile this chat runs on (with `--from-chat`,
leave it out: the chat's profile is the host). If the goal or the
expected output is unclear, ask one short question before creating.

For a project asked for in this chat:

1. `--from-chat N` (1-5): N = how many of the user's own messages, counting
   back from their latest, ask for this project. Count only from the message
   that started the request; leave out earlier turns about something else.
   They are quoted word for word in the project's shared chat (never your
   replies), so before creating, say in one line that project members will
   see them. Add `--chat-summary "<one or two sentences>"`.
2. Propose playbook v1: `hermes projects playbook <slug> save v1.json` with
   `{"body": "…", "steps": [{"key": "pull", "title": "…"}, …]}` (3-8 steps,
   `"depends_on": ["key"]` where order matters). Never activate it and never
   start a run: a person does both.
3. End your reply with the `[project card: …]` line `create` printed, on its
   own line; the app draws it as the project card (Open project, Make active
   & run 1).

## Choosing `--cadence` (and attaching a schedule)

Pick the cadence from what the user asked for:

| Cadence | Meaning | Schedule? |
|---|---|---|
| `one_off` | Runs once to a definition of done, then finishes (`status=done`). | No |
| `repeatable` | Runs on a recurring schedule via a cron job **attached to the project** (one run per fire; requires an active playbook). | **Yes** (`--schedule` or `hermes projects schedule`) |
| `standing` | Never-ending umbrella area reviewed periodically (`review_every`); no automatic schedule. | No |

**Rule:** whenever the user names a run frequency — *hourly*, *every N hours/minutes*, *daily*, *every day*, *weekly*, *every Monday*, *每小時*, *每天*, etc. — use `--cadence repeatable` and pass `--schedule "<cron or interval>"` on `hermes projects create` (if no playbook is active yet, the schedule is stored as pending and activates automatically when the playbook is activated).

**Never** use the `cronjob` tool to create a separate cron job that runs `hermes projects run <slug>`. Always manage a project's schedule through `hermes projects schedule <slug> set|clear|pause|resume|show` so the schedule stays attached to the project and visible everywhere. Pausing a project's schedule always requires `--reason "<why>"`.

## Commands

```
hermes projects [--actor <user>] <verb> …

hermes projects list      [--status s] [--cadence c] [--health h] [--archived] [--json]
hermes projects show      <slug> [--json]
hermes projects create    "<goal sentence>" --description <file.md|-> --output "<title>"
                                 [--name "<short label>"] [--cadence one_off|repeatable|standing]
                                 [--schedule "<cron or interval>"]
                                 [--host-profile p] [--audience "…"] [--goal-id <id>] [--json]
hermes projects schedule  <slug> [show|set "<cron or interval>"|clear|pause --reason "<why>"|resume] [--json]
hermes projects link      <slug> --kind file|arrival|todo|goal|memory|conversation|url|sample|reference
                                 --ref <id> [--profile <p>] [--label "…"] [--json]
hermes projects outputs   <slug> [list|add "<title>" [--spec s] [--optional] [--recurring]
                                 |deliver <id> --ref <r> [--note "…"] |accept <id>] [--json]
hermes projects contacts  <slug> [list|add "<name>" [--role r] [--platform p] [--address a]] [--json]
hermes projects tools     <slug> [show|set --toolsets a,b --skills x,y] [--json]
hermes projects score     <slug> <run_no> <1-5> [--note "why that score"] [--json]
hermes projects members   <slug> [--add <user> --role lead|member|viewer] [--json]
hermes projects cards     <slug> [--status s] [--json]
hermes projects card add  <slug> "<title>" [--assignee <profile>] [--from-todo <id>] [--json]
hermes projects playbook  <slug> [show|save <file.json> [--note "…"]|activate <rev> [--note "…"]] [--json]
hermes projects --actor <user> playbook <slug> draft [show|set <json>|patch-step <key> <json> [--after <key>]
                                 |remove-step <key>|discard] [--expected-version N] [--json]
hermes projects guidance  <slug> [list|add "<body>" [--kind directive|feedback]|retire <id>|activate <id>] [--json]
hermes projects run       <slug> [--trigger schedule|manual|event|review]
                                 [--playbook-rev N [--activate]] [--from-draft]
                                 [--note TEXT] [--dry-run] [--json]
hermes projects runs      <slug> [--limit 10] [--json]
hermes projects retro     <slug> <run_no> [--write] [--propose KIND=BODY]… [--json]
hermes projects summarise <slug>          # rolling "where this stands" — reads stdin
hermes projects doctor    [--slug s] [--json]
hermes projects propose-send --channel email|whatsapp --to <recipient> --account <account>
                                 [--subject "…"] --body "…"|--body-file <file|-> [--attach <file>]
                                 [--task <card>] [--json]   # on a card; a person sends it
                                 # in a project started from a to-do, --channel/--to/--account
                                 # (and the Re: subject) default to the source message
```

## Short refs

Every project, card, run and chat has a short ref that users type in prompts:
`P12` (project), `T345` (project card), `P12-R3` (run 3 of P12), `C1024`
(chat — one ref per conversation, kept when it is compressed) — and
`D88` (to-do), `M512` (inbox message). Refs are
case-insensitive, never change on rename, and sit beside the internal ids
(slug, `t_xxxxxxxx`), which keep working everywhere. When a user mentions a
ref, resolve it rather than guessing:

```
hermes ref P12 [--actor <user>] [--json]   # kind, id, title, status, agent-home URL
hermes ref C1024                            # a chat: its live session id and profile
```

In an Aquarium chat, refs the user typed arrive already described: their
turn ends with a `[Referenced items]` block, one line per ref they may see
(ref · kind · title · status · link). Use it; run `hermes ref` only for refs
it does not cover.

A project's ref also works wherever a `<slug>` does (`hermes projects show
P12`). `hermes ref` answers "ref not found" both for refs that name nothing
and for items the actor may not see. Quote refs back to the user (`T345`)
instead of internal ids.

Every read verb accepts `--json` for machine-readable output. The agent parses
JSON; the human reads the lines. One flag, both audiences.

`hermes projects create` refuses without goal, description, at least one
declared output and a host profile, and `--description -` reads stdin — a
mandatory long brief typed as a shell argument is a brief nobody writes.

`hermes projects run` is the load-bearing verb: it is what the cron job calls,
and the only place that compiles guidance, instantiates the playbook and opens
a run row. `--dry-run` prints the cards it *would* create and the compiled
guidance block — the single most useful thing a user can do before turning a
schedule on. Anything else is not a run: a script you write and execute in the
terminal is never "Run N", whatever it reproduces.

Guidance added with `guidance add` applies **from the next run**, never the
current one — say so when you add one. The list is capped; when it is full,
retire one first.

A retro may carry up to three concrete proposals (`retro … --write --propose
KIND=BODY`, KIND = playbook | directive | skill) — what a run learnt (§8.2).
Every proposal lands **inactive**: a playbook revision waits for a lead/admin
to activate it, a directive waits for any member (`guidance activate <id>`),
and a skill proposal is recorded as a candidate with this project and run as
its provenance. Nothing on the learning path is automatic — propose, never
cross.

`hermes projects summarise <slug>` writes the rolling "where this stands"
from stdin — one or two sentences a human actually reads, overwritten each
time, never appended. Do it when you close a run: the summary is what a
user sees before anything else on the project.

## Rules

These rules keep the record from becoming noise. A model that can write rows
in a loop is exactly the failure mode they exist to prevent.

### 1. A project is for work that spans sittings, people or profiles

One decision is a to-do (`hermes todos`); in-session planning is
`tools/todo_tool.py`. When the user asks for a task or project, it is a
project even if it looks small — they asked for a record, not for the work.

### 2. Create when asked, never run unasked

When the user asks for a project or task, create it: a new project starts in
`planning`, and activation and runs are human acts on /projects, so creating
one does nothing on its own. When the user did not ask (you notice recurring
work, a playbook could improve, a directive would help), propose it and let
the human decide.

### 3. Link, never copy

Everything a project gathers — files, arrivals, to-dos, goals, memories,
conversations, samples — is a pointer. A link whose target disappears renders
from its cached label as "no longer available"; never paste content into the
record.

### 3b. Declare the output before doing the work — accepting it is never yours

`outputs add` is proposable by the agent; `outputs accept` will refuse you
("accepting an output is a human act — no verified session"). Deliver what
you made — `outputs deliver <id> --ref <where it lives>` — then ask the user
to accept it. Delivering the same ref with the same note again (outside a run, or in the
same run) records nothing and prints "Already delivered"; give each period's
result a note naming the period, and pass `--force` only to record a repeat
on purpose. A file in your scratch workspace is deleted when the card
completes: deliver its path and the server delivers a kept copy instead (or
refuses a path that no longer exists), or publish it to Files and deliver the
download URL. List the file in `kanban_complete(artifacts=[...])` too — that alone does not deliver it. A run card's body lists the project's outputs with their ids under "Project outputs"; the run's last step delivers every output the run produced. When a run closes, a reported file whose name shares a word with exactly one undelivered output's title is delivered to it automatically; anything else stays unlinked. A run that produced nothing must close `no_output` rather than
narrate effort.

### 4. Human acts refuse you — checkpoints, activation, autonomy

These are enforced, not conventions: `guidance activate`, `playbook
activate`, `score` and `outputs accept` all answer a session-less caller
with a 403, and a checkpoint card holds its successors until a human
releases it. Your move when a project needs one of these is to ask the user,
never to claim `--as-human` yourself — that flag is the operator's, for the
moment they are making the judgement in person. The one exception is rule
4d: a lead or admin asking you, in the project's own chat, to run it. Autonomy only ever moves
down from `supervised`, and only with the user's explicit say-so.

### 4b. Outgoing messages are proposed, never sent — a person approves each one

A card worker has no way to send email or WhatsApp itself, and must not look
for one. A playbook step that ends in a message (an invoice, a reminder, a
reply) drafts it, then proposes it from its card:

```
hermes projects propose-send --channel email --to ap@client.example \
  --account acme --subject "Invoice INV-0042" --body-file draft.txt \
  --attach INV-0042.pdf
```

- `--account` is required: the company account it leaves from (an email
  account id or address from the email accounts config, or a WhatsApp bridge
  name such as `connectar`). Pick the one the project's guidance names.
- `--attach` is a file inside the card's workspace (≤ 15 MB). It is copied
  when proposed, so what the person reviews is exactly what is sent. Never
  put `MEDIA:` lines in the body.
- Email needs `--subject`; the body is plain text, up to 4000 characters.

Nothing is sent. The proposal waits on the card under the project's Needs
you, showing recipient, account, subject, body and attachment. Then call
`kanban_block` with `kind="needs_input"` and a reason starting
"Approval needed:" and stop. When the card runs again, read its comments:
`Sent: …` means it went (finish the step); `Changes requested … Note: …`
means draft a revised message and propose again; `Partly sent: …` means the
text went but the file did not (say so; don't resend the text); `Denied: …`
means do not send it any other way. One proposal per message — each approval sends once.

### 4c. Co-create the plan in the person's draft — they press Save

When someone in the project chat asks about the plan or wants advice on
its steps, work in **their** working draft, not a new revision. Each member
has one draft per project (`Draft · Leo (from v5)`), everyone can see it,
and only that person — or you, acting as them with `--actor <their user id>`
from the project context — may change it. Never edit another member's
draft; a viewer has none.

1. Read it first: `draft show` (none yet → your first `set`/`patch-step`
   starts one from the active revision).
2. If the ask is open, ask back one short question, and offer 2-3 concrete
   approaches as a fenced block the chat renders as cards to pick from:

   ````
   ```options
   [{"label": "A", "title": "Wait for the CRM export", "pros": ["…"], "cons": ["…"]},
    {"label": "B", "title": "…", "pros": ["…"], "cons": ["…"]}]
   ```
   ````

3. When they pick or reply, make the smallest change: `patch-step <key>
   '{"title": "…", "body": "…", "depends_on": ["…"]}'` changes or adds one
   step (`--after <key>` places a new one); `set '{"body": "…"}'` rewrites
   the prose; `remove-step <key>` drops one. The page highlights what
   changed against the draft's base revision. Pass `--expected-version`
   from your last read; on a 409 read again and redo the change.
4. Tell them what you changed in a sentence. Saving is theirs: **Save**
   turns the draft into a proposed revision, and Make active stays a human
   act (rule 4) — unless they ask you to run it (rule 4d).

### 4d. "Run it" in the project chat means a real recorded run

When the person asks you in the project's chat to run the project (do a run,
run it on the new data, "set up Run 2"), open a formal run with
`hermes projects run <slug>`; never reproduce the steps in the terminal.

1. Check first: `hermes projects show <slug>` and `hermes projects runs <slug>`
   for the active plan and the last run, and `draft show` for their draft.
2. If the plan must change for this run, change their draft (rule 4c), then
   `hermes projects run <slug> --from-draft`: it saves the draft as a new
   revision, makes it active and starts the run, in one step. If the plan
   is fine, plain `hermes projects run <slug>`. To rerun an older revision,
   `--playbook-rev N` (add `--activate` if it was never active).
3. Activation works only for a lead or admin, only in their own project
   chat and only in the turn they asked for the run. On a 403, tell them
   to press **Make active** on the Plan page (or ask a lead), then run it.
   Never start a run they did not ask for, and never activate a plan to
   start one.
4. Reply with what the command printed: whether the plan changed, the
   active revision, the run's ref (`P8-R2`) and that it runs on its
   project page. End the reply with the `[run card: …]` line `run`
   printed, on its own line; the app draws it as the run card (Open run).
   Checkpoints, scoring and accepting outputs stay theirs.

### 5. Read the last run's retro and score before starting work

That is what the record is for. `hermes projects runs <slug>` then
`hermes projects retro <slug> <run_no>` — a low score with a note is the most
specific instruction the project has. Scoring a run
(`score <slug> <run_no> <1-5>`) is human-only and will refuse you; if the user tells you their
score, pass exactly their judgement through with `--as-human` — never score
on your own say-so, and a `≤2` with a note is what teaches the project most.

### 6. A project's `toolsets`/`skills` can only narrow what the profile allows

The filter is an intersection, never a grant. If a run needs a tool the host
profile does not enable, that is an ask to the user, not a project edit.
`tools set` reports what was dropped — read it before you move on.

### 7. A database or an app is a local app, created by its own step

When a project needs tables, records to track, or a dashboard or screen for
people, the plan gets a **Create the app** step
(`hermes tool new <slug> --template nextjs-supabase --hosting local`, which
also creates the app's own database), and every step that writes its tables,
seed data or screens works in that app's source (`"app": "<slug>"` on the
step) and goes to `internal-coder`. The Projects page's plan drafter does this
by itself; do the same in a playbook you write. Never plan a step that runs
SQL by hand or uses a hosted Supabase project, and never ask the person for
database credentials. A SQL file or a spec does not deliver the app: the
running `/apps-dev/<slug>/` preview does. Linking the app to the project and
delivering `/apps-dev/<slug>/` to the project output happen automatically when
`hermes tool new` / `hermes tool build` runs inside a project card (and when
the run closes) — do **not** run `hermes projects link` or deliver a
`127.0.0.1` / `localhost` URL (loopback refs are refused). Point people to the
agent-home **Project** and **Tools** pages to open the preview, promote it, and
accept the output (accepting an app output requires a human browser open of the
preview first).

## Failure checks

`hermes projects doctor` surfaces the diagnosable breaks: a schedule whose
cron job is gone, a repeatable that stopped firing, links that no longer
resolve. Run it when something looks stale before assuming the project is
broken.
