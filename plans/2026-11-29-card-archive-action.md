# First-class Archive on the card detail page

Date: 2026-11-29

## Why

A stale blocked card has no visible way out. P7's run-1 orphan
("Compile latest per-model price table") kept a red needs-you banner on
the project for six days: its worker crashed Nov 23 leaving two pending
approvals, and the obvious path — answering the asks — would flip the
card back to `ready` and re-run an obsolete job. The page offers Allow /
Deny / Stop / Edit card / Re-run, none of which is "this card should not
exist".

Archive technically existed twice and was reachable neither way:

- `CardEditor`'s **Move** dropdown carries an `Archive` option — but only
  inside the Edit-card sheet, three clicks deep and under a label
  ("to…") that does not read as a lifecycle action.
- `board/NeedsYouCard` has a real Archive button — but `BoardView` is
  orphaned and never mounted, so it renders nowhere.

The backend was already complete: `PATCH /{slug}/cards/{id}` accepts
`status: "archived"` (a member judgement act) and routes it to
`kanban_db.archive_task`, which clears the claim, ends an in-flight run
as `reclaimed`, and promotes unblocked dependents.

## Changes

`agent-home/src/components/projects/CardActions.tsx` — the recovery row
gains a muted **Archive** button (right-aligned, `ml-auto`) for every
status except `archived` itself and `running` (a running card is stopped
first — matching the Move dropdown's `cardMoves`, which also withholds
Archive from `running`). The click opens a `useConfirm` dialog ("It
leaves the board and won't run again — its history stays on this page.
Any pending asks die with it."), then PATCHes `{status: "archived"}` and
applies the server's card so the badge flips immediately.

Because `awaitingApproval` only hides the unblock form, Archive remains
on a blocked card with pending asks — the exact stale-approval dead-end
this is for.

## Verified

5 new tests (`CardDetailView.archive.interaction.test.tsx`): offered on
blocked incl. pending-approvals, confirm-cancel sends nothing, confirm
PATCHes the column move and clears all actions, offered on
done/triage/todo, absent on archived and running. 26 card-view tests
green; tsc + eslint clean.
