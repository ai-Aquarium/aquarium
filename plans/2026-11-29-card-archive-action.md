# Card detail Archive — added, then removed as a duplicate

Date: 2026-11-29

## What happened

A stale blocked card (P7's run-1 orphan) had no *findable* way out, so #1184
added a first-class **Archive** button to `CardActions` (confirm →
`PATCH {status:"archived"}`). On review the button turned out to be a
second UI path to an action that already existed: **Edit card → Move →
to… → Archive** (`cardMoves` carries `archived` for every status but
`running` and `archived`), plus the orphaned `board/NeedsYouCard` copy.
The user asked for the duplicate button removed; this revert does that.

## What remains true

- The backend was always complete: `PATCH /{slug}/cards/{id}` accepts
  `status: "archived"` → `kanban_db.archive_task` (member judgement act).
- The discoverable path is **Edit card → Move → to… → Archive**.
- The real gap was never capability but discoverability: the move is
  hidden behind an unlabeled "to…" dropdown inside an edit sheet. A
  future UX pass may want to resurface it — but not as a parallel button
  doing the identical PATCH.

## Revert

PR reverting #1184: `CardActions` restored to stop / re-run / unblock;
the archive interaction test removed with it.
