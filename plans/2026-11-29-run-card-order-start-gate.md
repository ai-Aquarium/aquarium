# Run cards in playbook order + Start-run gated while a run is open

Date: 2026-11-29

## Why

Two confusions on the live project page, same root theme — numbers that
look like progress but aren't:

- **"step 3 of 5" on the running card** — `liveState` numbers a running
  card by its position in `run.cards`, but `project_run_cards` has no
  ORDER BY: SQLite returns the link rows by primary key (task id), an
  arbitrary order vs the playbook. Run 5's step-1 intake card displayed
  as "step 3 of 5" while the progress line read "0 of 5 steps done".
- **Start run discovers the conflict on submit** — a project holds one
  open run (`RunAlreadyOpen`, `running`/`waiting`, enforced inside the
  write txn), but the sheet let you fill everything in and only surfaced
  the 409 afterward.

## Changes

- `hermes_cli/projects_api.py` — `_run_payload` sorts `cards` by their
  `step_key`'s position in the run's playbook revision (discarded revs
  included; cards without a matching key keep relative order at the
  end). Every consumer of run detail — the live status bar's "step N of
  M", the run page's card list — now reflects real playbook position.
- `StartRunSheet` — when `project.runs` holds a `running`/`waiting` run,
  the sheet opens with an amber notice in the backend's own words
  ("Run N is still running / waiting for you — finish, continue or
  cancel it before starting another"), a link to that run, and Start
  disabled. The header button stays enabled: the sheet remains useful
  (rev choice, new inputs, estimates) and now explains the gate.
- i18n: `startRun.inFlightRunning` / `inFlightWaiting` / `viewRun`
  (en + zh-Hant).

## Verified

- New backend test scrambles `project_run_cards` into reverse order and
  asserts the payload lists cards in playbook order — 29 run tests pass.
- 3 new sheet tests (running gates, waiting gates, finished doesn't) —
  6 pass. tsc + eslint clean.

## Follow-up — run note never reached kanban cards (found via run 5)

Run 5's step-1 intake card blocked asking which raw workbook to use even
though the user had written "use …110426… as the input workbook" in
"Note for this run". Diagnosis: `project_runs.note` was compiled into the
guidance block (`### This run only`), but that block only feeds
**inline-step sessions** — kanban cards get just the step body +
provenance trailer, so card workers never saw the note.

`instantiate_run_cards` now accepts `run_note` and stamps
`### This run only` onto every card body (both call sites: run open and
`move_run_onto_revision`, so re-planned cards keep it too). The existing
note test now asserts the card-body stamp.
