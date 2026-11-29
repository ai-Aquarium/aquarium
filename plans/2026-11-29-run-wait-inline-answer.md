# Run page: answer the waiting card in place

Date: 2026-11-29

## Why

A run blocked `needs_input` showed its next action as an underlined
"Open the card" link at the foot of the Next-action box — the single
most important click on the page styled like a footnote. A person had
to notice it, open the card, find the answer box, then come back.

## Changes

- `waiting_on_you` entries now carry `pending_approvals` (count of the
  card's unanswered Allow/Deny asks) — the same signal the card page
  uses to decide between its answer box and its approvals list.
- `RunView` NextAction: when the wait has no pending approvals, the box
  renders the **answer textarea + "Re-run with my answer"** itself,
  POSTing to the card's `unblock` route — same endpoint, same effect as
  the card page. Pending-approval and checkpoint waits still link out,
  since they need the richer card UI.
- `nextAction.href` is now rendered as a real button (accent-bordered),
  not an inline underlined link — for every wait type.

## Verified

- 2 new RunView tests: inline answer posts `{reason}` to
  `cards/{id}/unblock`; approvals pending → only the card link shows.
  24 RunView tests pass; 110 backend tests pass; tsc + eslint clean.
