---
name: scheduling-recurring-jobs
description: Set up a scheduled job that still works next week.
version: 1.4.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Cron, Scheduling, Recurring, Reports, Productivity]
    related_skills: [projects, hermes-agent]
---

# Scheduling Recurring Jobs Skill

A scheduled job is judged by what its **next** run does, unattended, with
the data as it will be then — not by whether your manual run worked today.
This skill is the checklist to finish before you tell anyone a recurring job
is done. It does not cover a project's own schedule: a project that runs on a
cadence is scheduled with `hermes projects schedule` (see the `projects`
skill), never with a separate `cronjob` that calls `hermes projects run`.

## When to Use

- Creating or changing a `cronjob` (agent or `no_agent` script).
- Turning a manual workflow into a weekly/daily script ("make this run every
  Monday", "automate the report").
- Editing a skill that describes a scheduled job.

Don't use for: one-off reminders, or a project run's own schedule.

## Procedure

Each step ends with what you must be able to state. If you can't state it,
the step isn't done. Do all steps in one pass before reporting; a fix for one
step is not finished until the whole list is re-checked.

1. **Every input and when it arrives.** Read the script (and every script it
   calls) and list **every** file, folder, table and API it reads — not only
   the main data, but also cost/price lists, master files, lookup tables and
   reference ("golden") results. For each, list the source folder with
   `search_files target='files'` and note the file times across at least four
   past periods, or ask the user. The run can only start after the **latest**
   required input has landed. An input produced by the same people who
   produce the reference result usually arrives with it — say so to the user,
   because then the job cannot be much earlier than the human result.
   *Done when:* you have a table "input → who makes it → arrival day/time in
   each of the last 4 periods", and you can name the latest one.

2. **Pick the schedule from step 1, then read it back.** Pass every input
   from step 1 as `inputs` (absolute globs; `{period}`, `{yyyy}`, `{mm}`,
   `{dd}` expand from the period a run processes) with `input_period`.
   Patterns without tokens, or whose tokens are all coarser than the
   period (a yearly master `{yyyy}/Master files/*.xlsx` in a weekly job),
   are treated as fixed files (the current period's file reported
   present/missing with its last-modified time, and warned only when
   missing). Prefix an input the job can run without with `?` (e.g. an
   official report a forward estimate is later checked against): its
   arrivals are listed but never warned about. If a period's folder is sometimes dated a day or two after the
   period start (for example a Tuesday-dated folder for a Monday-starting
   week, including across a month boundary), append `+1`..`+6` to
   `input_period` (e.g. `weekly-mon+2`). `cronjob` create/update then
   returns `next_runs` (the next three fire times with weekday),
   `each_run_executes` (the exact command and the user it runs as),
   `inputs_arrival` (when each input landed in the last 4 periods) and
   `warnings` for every run that fires before an input usually lands. For
   each listed time, say which inputs will exist then and which period the
   run will process.
   *Done when:* the reply has no `warnings` (or each one is handled by the
   waiting logic of step 6), every one of the next three runs processes a
   period whose inputs have all arrived, and none processes the same period
   as another.

3. **Period boundaries and the calendar.** Find the exact first and last day
   the reference result covers (read its dates; count rows per day at both
   edges) and make the job's window match it — an off-by-one day silently
   adds or drops a whole day of data. Derive every year, month and folder
   from the target period; search the scripts for hard-coded years, months
   and folder names. Think through month end, year end and public holidays.
   *Done when:* the window's first and last day match the reference on every
   past period you checked, and a `grep` for literal years/months in the
   scripts finds only comments or data.

4. **Runtime path and identity.** The command in `each_run_executes` is the
   truth. On a box where your terminal runs as a separate user, a script you
   wrote lives under the workspaces folder and is given by full path; it runs
   as that user, with your terminal's access and nothing more. Run the script
   by hand exactly as that line shows before trusting the job.
   *Done when:* a manual run of that exact command succeeds as that user.

5. **Safe to run twice.** The job will rerun: retries, a schedule that fires
   before new input arrives, a manual test. A rerun on the same input must not
   produce a second copy of the result. `hermes projects outputs <slug>
   deliver` already records nothing when the same file and note were delivered
   before; give each period's delivery a note that names the period (for
   example the input folder date), and pass `--force` only to replace a result
   on purpose.
   *Done when:* running the script twice in a row leaves exactly one delivery.

6. **Missing or partial input — for every input in step 1.** Decide what the
   run does when any one of them is absent or incomplete: exit 0 with
   "waiting for input" (normal before arrival), use a documented fallback
   (for example the latest earlier price list) and print how many rows it
   affected, or fail (input overdue). Never fall back to an older period and
   present it as new.
   *Done when:* for each input you ran the script with that input missing and
   saw the behaviour you chose.

7. **Bad results reach a human.** "Didn't crash" is not success. Define the
   quality check (match rate, row count, totals) and make a result below the
   bar exit non-zero and say why in the delivery note. A job that fails twice
   in a row raises a Needs-you item for its owner; a job that exits 0 with a
   bad result raises nothing, so the exit code is how quality reaches a
   person. Results the job delivers before a reference exists must be checked
   once the reference arrives, by a later scheduled run.
   *Done when:* you can name the threshold, a run below it exits non-zero,
   and you can name the run that checks a delivered result later.

8. **Honest backtest.** Any table, rate or parameter learned from reference
   results must be built only from periods **strictly before** the target
   when you score that target; rebuild it that way before quoting a match
   rate. A big accuracy jump right after adding reference-derived data is
   leakage until this rebuild shows the same number.
   *Done when:* the quoted accuracy comes from a run whose learned inputs
   exclude the target period and everything after it.

9. **Simulate the next period for real.** With deliveries switched off (add
   a `--no-deliver` flag if the script has none), run a scratch target whose
   **dates are new** — a copy of an old period keeps the old dates and hides
   window, lookup and calendar bugs. Include one target across a month or
   year boundary, and one with no reference data (the first real run usually
   has none). Delete scratch folders **and** their outputs afterwards.
   *Done when:* the forward runs complete, their row counts per day match
   step 3, and no scratch output is left behind.

10. **Write it down without contradictions.** When the job is described in a
    skill, rewrite the affected section as a whole; don't append a correction
    below the old text. Then `search_files` the skill for every old path,
    schedule, step name and accuracy figure you replaced, and delete or fix
    each hit.
    *Done when:* the search for each replaced value returns nothing stale.

11. **Report with evidence.** For every claim in your report ("removed",
    "verified", "the real accuracy"), quote the command you ran and the
    output line that proves it. Say plainly what you could not check and
    why. A claim without its output is not done.
    *Done when:* every claim in the report has its command and output.

## Working with the Independent Reviewer

The independent reviewer is read-only — it can read scripts, input folders
and saved logs, but cannot run anything. Give it durable artifacts so reviews
converge instead of reopening settled points:

- **Approved checklist (`checklist`).** Keep an owner-approved acceptance
  checklist markdown file (e.g. `CHECKLIST.md` in the job's `workdir`) and
  point the job at it via `cronjob(action='update', job_id=..., checklist=...)`
  or `hermes cron edit <id> --checklist <path>`. The reviewer judges each item
  against it; changing the checklist reopens the review.
- **Evidence folder (`evidence/`).** Save the outputs of your tests (manual
  run, missing-input checks, honest backtest, next-period simulation) as files
  in an `evidence/` folder beside the script or in `workdir`, and name those
  files in the checklist. The reviewer reads them as evidence without needing
  to re-run your script.
- **Settled decisions (`decisions`).** Once the owner accepts a design choice
  (e.g. *"the 13-day Sun–Fri window is correct, checked against 4 past
  reports"* or *"a missing master file exits 1 on purpose"*), record it on the
  job with `cronjob(action='update', job_id=..., decisions=[...])` or
  `hermes cron edit <id> --add-decision "..."`. The reviewer will not raise a
  blocking finding that contradicts a settled decision unless new code shows
  it no longer holds. Adding or changing a decision reopens the review.
- **Blocking findings vs advice.** Only concrete blocking `findings` (with a
  failure scenario, `file:line` or evidence path, and failed Procedure step)
  keep the job Unreviewed. Non-blocking notes appear in `advice` alongside the
  review status.

## Pitfalls

1. **Testing only on data that already has the answer.** A run that reads
   reference/golden files scores well today and fails next week. Reference
   data is for comparison only, never an input.
2. **Learning from the period you score.** A rate table or rule derived from
   reference results that include the target period scores itself against
   its own answer key (step 8).
3. **Checking only the main input.** A price list or cost file that lands
   hours later breaks the run just as surely as a missing data folder.
4. **Choosing the time before checking arrival.** "Sunday 10:00" sounds right
   until the folder turns out to arrive Monday 10:30; the Sunday run then
   re-processes last week.
5. **Off-by-one windows and hard-coded dates.** "Two weeks ending Friday"
   can mean 13 or 14 days; a path with `2026` in it breaks on 1 January.
6. **Simulating with a copy of an old period.** Same dates, same lookups —
   the simulation passes while the real next period fails.
7. **Turning failures into warnings to keep the job "green".** A warning
   nobody reads is a silent failure.
8. **Testing with `cronjob action=run` and calling it done.** It proves one
   run now, not the next three; read `next_runs` instead and test the script
   by hand.
9. **Leaving test deliveries or scratch outputs behind.** Every test run that
   delivers adds a version users see as the latest result.
10. **Appending to a skill instead of rewriting.** Old and new instructions
    then disagree, and the next agent follows the wrong one.

## Verification

- [ ] Every input listed with its arrival time on 4 past periods (step 1)
- [ ] `inputs` declared; `next_runs` checked and no unhandled `warnings`
- [ ] Window's first/last day match the reference; no hard-coded years/months
- [ ] `each_run_executes` command run by hand as that user
- [ ] Two runs in a row leave one delivery
- [ ] Each missing input behaves as designed; no fallback to an older period
- [ ] Below-threshold result exits non-zero; a later run checks forward results
- [ ] Accuracy quoted from a backtest that excludes the target period
- [ ] Simulated new dates, incl. a month/year boundary; scratch outputs removed
- [ ] Skill text searched for every replaced value; nothing stale left
- [ ] Every claim in the report quotes its command output
- [ ] Test outputs saved under `evidence/` and referenced by the approved `checklist` (when used); owner-accepted choices recorded in `decisions`
- [ ] Told the user the job's `review` state; blocking `findings` are fixed, not argued with
