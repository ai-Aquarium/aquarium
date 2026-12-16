---
name: scheduling-recurring-jobs
description: Set up a scheduled job that still works next week.
version: 1.0.0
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
the step isn't done.

1. **Input arrival.** Find out when the input actually lands: list the source
   folder with `search_files target='files'` and compare file times across
   several past periods, or ask the user. Folders are often named for a date
   that is not the day they arrive.
   *Done when:* you can say "the input for period X arrives on <day> around
   <time>, verified on N past periods."

2. **Pick the schedule from step 1, then read it back.** `cronjob`
   create/update returns `next_runs` (the next three fire times with weekday)
   and `each_run_executes` (the exact command and the user it runs as). For
   each listed time, say which input folder will exist then and which period
   the run will process.
   *Done when:* every one of the next three runs processes a period whose
   input has fully arrived, and none processes the same period as another.

3. **Runtime path and identity.** The command in `each_run_executes` is the
   truth. On a box where your terminal runs as a separate user, a script you
   wrote lives under the workspaces folder and is given by full path; it runs
   as that user, with your terminal's access and nothing more. Run the script
   by hand exactly as that line shows before trusting the job.
   *Done when:* a manual run of that exact command succeeds as that user.

4. **Safe to run twice.** The job will rerun: retries, a schedule that fires
   before new input arrives, a manual test. A rerun on the same input must not
   produce a second copy of the result. `hermes projects outputs <slug>
   deliver` already records nothing when the same file and note were delivered
   before; give each period's delivery a note that names the period (for
   example the input folder date), and pass `--force` only to replace a result
   on purpose.
   *Done when:* running the script twice in a row leaves exactly one delivery.

5. **Missing or partial input.** Decide what the run does when this period's
   input is absent or incomplete: exit 0 with "nothing new" (normal before
   arrival), or fail (input overdue). Never fall back to an older period and
   present it as new.
   *Done when:* you ran the script against a period with no input and saw the
   behaviour you chose.

6. **Bad results reach a human.** "Didn't crash" is not success. Define the
   quality check (match rate, row count, totals) and make a result below the
   bar exit non-zero and say why in the delivery note. A job that fails twice
   in a row raises a Needs-you item for its owner; a job that exits 0 with a
   bad result raises nothing, so the exit code is how quality reaches a
   person.
   *Done when:* you can name the threshold, and a run below it exits
   non-zero.

7. **Simulate next period.** Test with deliveries switched off (add a
   `--no-deliver` flag to your script if it has none): run it as if it were
   the next scheduled time, against the newest input that exists, and against
   a period with no reference/golden data — the first real run usually has
   none.
   *Done when:* the forward run (no reference files) completes and its
   output is what a reader would get.

8. **Write it down without contradictions.** When the job is described in a
   skill, rewrite the affected section as a whole; don't append a correction
   below the old text. Then `search_files` the skill for every old path,
   schedule, step name and accuracy figure you replaced, and delete or fix
   each hit.
   *Done when:* the search for each replaced value returns nothing stale.

## Pitfalls

1. **Testing only on data that already has the answer.** A run that reads
   reference/golden files scores well today and fails next week. Reference
   data is for comparison only, never an input.
2. **Choosing the time before checking arrival.** "Sunday 10:00" sounds right
   until the folder turns out to arrive Monday 10:30; the Sunday run then
   re-processes last week.
3. **Turning failures into warnings to keep the job "green".** A warning
   nobody reads is a silent failure.
4. **Testing with `cronjob action=run` and calling it done.** It proves one
   run now, not the next three; read `next_runs` instead and test the script
   by hand.
5. **Leaving test deliveries behind.** Every test run that delivers adds a
   version users see as the latest result.
6. **Appending to a skill instead of rewriting.** Old and new instructions
   then disagree, and the next agent follows the wrong one.

## Verification

- [ ] Input arrival time verified on several past periods (step 1)
- [ ] `next_runs` checked: each run processes a distinct, fully arrived period
- [ ] `each_run_executes` command run by hand as that user
- [ ] Two runs in a row leave one delivery
- [ ] No-input run behaves as designed; no fallback to an older period
- [ ] Below-threshold result exits non-zero with the reason in the note
- [ ] Forward run without reference data completed with deliveries off
- [ ] Skill text searched for every replaced value; nothing stale left
