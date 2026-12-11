# Box-wide work queue with priorities

**Status:** design and mockups approved by Yan (2026-12-11); being built in 3 PRs.
**Figma:** page "Inner — Work queue" in [Aquarium agent-home](https://www.figma.com/design/34Afz0PSb8yqWX8DIkjF32?node-id=192-6) (desktop 192:6, cancel confirm 192:580, phone 192:980, priority sheet 192:1258, chat waiting 193:123, states 193:174, notes 193:236). Build scripts in `figma/`, renders in `mockups/`.

## Goal
Everything that makes the agent think — chat turns, project cards, cron jobs, triage
runs, system jobs — waits for one of a fixed number of box-wide slots before it
starts. Waiting work starts in priority order. The owner and admins can see the
queue and change it.

## Agreed decisions
| # | Decision |
|---|---|
| 1 | The queued unit is a **piece of work** (a chat turn, a card run, a cron job, a triage run, a system job). Model calls made inside it — tool loops, sub-agents, compression, titles — run under its slot and priority. Running work is never paused or pre-empted; priority only decides who starts next. |
| 2 | **Capacity:** at most N units run at once, box-wide (all profiles). Default **4**; the owner or an admin can change it. |
| 3 | **Priority 1 (highest) – 5.** Defaults by the role of the person the work runs for: owner 1, admin 2, member 3, viewer 4; system work for no person 5. Owner/admin can edit the role defaults. At the same level, a chat someone is watching goes ahead of background work. |
| 4 | **Fairness:** same level → first come, first served. A waiting unit gains one level every *aging interval* (default 5 min), so nothing waits forever. |
| 5 | **Scope:** everything that calls an LLM. Non-LLM housekeeping (inbox polling, backups, deploys, health checks) stays outside the queue. |
| 6 | A waiting chat shows **"Waiting in queue · position N"**. |
| 7 | New agent-home page **Work queue**, owner/admin only: running and waiting work, change a waiting unit's priority, cancel it, edit role defaults and capacity. |

## How it works

### One queue file per box
Work runs in several processes: the gateway (messaging chats + cron), the dashboard
web server (agent-home chats, auto-titles), and one subprocess per kanban card, for
every profile. The queue therefore lives in one SQLite file (WAL, `BEGIN IMMEDIATE`,
the same pattern as `kanban.db`) at the box root (`get_default_hermes_root()`), so
every profile shares it:

`<root>/state/work_queue.db`, table `work_units`:

| Column | Meaning |
|---|---|
| `id` | unit id |
| `state` | `waiting` · `running` · `done` · `cancelled` |
| `kind` | `chat` · `card` · `cron` · `triage` · `system` |
| `watched` | 1 when a person is looking at the chat |
| `profile`, `user_id`, `role` | who the work is for (`role` = that person's role in the profile) |
| `priority` | base priority 1–5 (role default, or set by an admin) |
| `priority_set_by` | user id of the admin who changed it, if any |
| `title`, `ref` | what to show and where it links (chat id, project/card, cron job id) |
| `enqueued_at`, `started_at`, `ended_at` | timestamps |
| `pid`, `pid_start`, `heartbeat_at` | owning process, for dead-process clean-up |

### Order
Effective priority = `max(1, priority − floor(waited / aging interval))`.
Waiting units sort by effective priority, then watched chats first, then `enqueued_at`.
A slot is free when `running < capacity`. Each waiter polls (≤1 s, file-lock wake-up)
and starts only when it is at the head of the order and a slot is free, so the order
is the same whichever process asks.

A unit whose process dies (pid gone or heartbeat older than 2 min) is removed, and
its slot is freed.

### Where work enters the queue
| Work | Entry point | Priority from |
|---|---|---|
| Messaging chat turn | `gateway/run.py` next to `_claim_active_session_slot` | sender's role in that profile |
| agent-home chat turn | `hermes_cli/web_server.py` `_start_chat_run` | signed-in person's role |
| Project card | the card worker subprocess, before its agent starts | card owner's role (already resolved for the requester ticket, PR #1331) |
| Cron job | `cron/scheduler.py` `run_job` (LLM jobs only; no-agent script jobs skip) | job owner's role, else 5 |
| Triage / profile agent runs | triage runner entry | source owner's role, else 5 |
| Model calls with no unit (curator, background review, goal suggestions, standalone `call_llm`) | `agent/auxiliary_client.call_llm` when no unit is active in the context | 5 (system) or the requesting person's role |

Sub-agents (`delegate_task`) and auxiliary calls inside a running unit reuse its slot
(a context variable marks the active unit). Giving them their own slot could deadlock:
a parent holding a slot would wait for a child that waits for a slot.

### Waiting on a person
A turn that stops to wait for a person (an approval, a clarify question) **releases its
slot** and goes back in the queue when the answer comes, at the head of its level. Without
this, four chats waiting for approvals would block the box.

### Existing caps
`max_concurrent_sessions`, `kanban.max_in_progress[_per_profile]`, `kanban.max_spawn` and
`cron.max_parallel_jobs` stay as they are; they apply before a unit enters the queue.
Per-session busy-input handling (steer / queue / interrupt) is unchanged: it orders
messages *within* one chat, while the box queue orders work *across* chats.

### Limits
- **Queue length:** at most 200 waiting units. Past that, new chat turns get "The box is
  very busy, try again in a few minutes", and background work waits for the next tick.
- **Cancel:** cancelling a waiting chat turn replies "An admin cancelled this request
  while it was waiting"; a cancelled card is blocked with that reason; a cancelled cron
  run is recorded as skipped. Running units can't be cancelled from this page (use the
  chat's Stop or the card's controls).

## Config (`config.yaml` at the box root)
```yaml
work_queue:
  enabled: true
  max_running: 4          # owner/admin editable in the UI
  aging_minutes: 5
  role_priority: {owner: 1, admin: 2, member: 3, viewer: 4}
  system_priority: 5
```
No new `HERMES_*` variables.

## API (dashboard, owner/admin only; every change is audited)
| Route | Does |
|---|---|
| `GET /api/work-queue` | running + waiting units (effective priority, position, waited), capacity, role defaults, counts |
| `POST /api/work-queue/{id}/priority` `{priority}` | change a waiting unit's priority |
| `POST /api/work-queue/{id}/cancel` | cancel a waiting unit |
| `PUT /api/work-queue/settings` `{max_running, role_priority, aging_minutes}` | change capacity and defaults |

Chat streams gain a `queued` event `{position, ahead}` that clears when the turn starts.
Members and viewers never see other people's units; their own chat only shows its position.

## UI (agent-home)
- **Work queue** page at `/queue`, owner/admin only, linked from Settings and the
  Capacity page.
- Summary: running *n* of *capacity*, waiting count, longest wait; **Capacity** control.
- **Running now:** who, kind, title, profile, running for.
- **Waiting:** position, who + role, kind, title, priority (with "↑ from 3 after 10 min
  waiting" when aging raised it), waited; **Change priority** (1–5 menu) and **Cancel**
  (confirm dialog). Buttons show busy state and can't be pressed twice.
- **Role defaults** card: priority per role + system, aging interval.
- Empty state "Nothing is waiting", loading skeleton, error state, back button, polls
  every 5 s while visible, responsive (1440 / 768 / 390).
- Chat composer area: "Waiting in queue · position 3" chip with an info hint.

## Contract between the 3 PRs

### Python: `hermes_cli/work_queue.py` (PR 1)
```python
@dataclass
class WorkSpec:
    kind: str                 # "chat" | "card" | "cron" | "triage" | "system"
    profile: str
    title: str
    ref: dict                 # see "ref" below
    user_id: str | None = None
    role: str | None = None   # box role of user_id: owner|admin|member|viewer; None -> system
    watched: bool = False
    priority: int | None = None   # None -> role default / system_priority

@dataclass
class QueuePosition:
    position: int   # 1-based place among waiting units
    ahead: int      # waiting units ahead of this one
    waiting: int
    running: int
    capacity: int

class QueueCancelled(Exception): by_user: str | None
class QueueFull(Exception): ...

def enabled(config: dict | None = None) -> bool
def priority_for(role: str | None, config: dict | None = None) -> int

class WorkSlot:
    id: str
    def release(self) -> None                       # idempotent; marks done, frees slot
    def suspend(self) -> None                       # waiting on a person: frees slot, keeps unit
    def resume(self, on_wait=None, cancel_event=None) -> None  # blocks until re-admitted, at head of its level
    def __enter__/__exit__                          # exit -> release()

def acquire(spec, *, on_wait: Callable[[QueuePosition], None] | None = None,
            cancel_event: threading.Event | None = None) -> WorkSlot
    # Blocks until admitted. Calls on_wait when first queued and whenever the position changes.
    # cancel_event set by the caller (e.g. user pressed Stop) -> unit removed, raises QueueCancelled(by_user=None).
    # Admin cancel -> raises QueueCancelled(by_user=<admin id>). Queue at 200 waiting -> raises QueueFull.
    # Disabled queue, or a slot already active in this context -> returns a no-op slot immediately
    # (nested work reuses the parent's slot).
async def acquire_async(spec, *, on_wait=None, cancel_event=None) -> WorkSlot   # same, for asyncio callers

def current_slot() -> WorkSlot | None    # contextvar; set by acquire, cleared by release
@contextmanager
def slot_context(slot: WorkSlot | None)  # re-enter a slot in another thread (contextvars don't cross threads)

# Admin side (used by the API)
def snapshot(config=None) -> dict              # exactly the GET /api/work-queue body minus user names
def set_priority(unit_id: str, priority: int, by_user: str) -> dict   # raises NotWaiting / KeyError
def cancel(unit_id: str, by_user: str) -> dict                        # raises NotWaiting / KeyError
def update_settings(*, max_running=None, aging_minutes=None, role_priority=None,
                    system_priority=None, by_user: str) -> dict       # writes config.yaml at the box root
```
`ref` shapes: `{"type":"chat","session_id":...}`, `{"type":"card","project_id":...,"card_id":...}`,
`{"type":"cron","job_id":...}`, `{"type":"triage","batch_id":...}`, `{"type":"system","name":...}`.

### REST (PR 1; owner/admin only, 403 otherwise; every change audited)
`GET /api/work-queue` →
```json
{"enabled": true, "capacity": 4, "aging_minutes": 5,
 "role_priority": {"owner": 1, "admin": 2, "member": 3, "viewer": 4}, "system_priority": 5,
 "counts": {"running": 4, "waiting": 6, "longest_wait_s": 540},
 "running": [{"id": "...", "kind": "chat", "title": "...", "profile": "default", "ref": {...},
              "user": {"id": "...", "name": "Leo Lau"} , "role": "owner", "watched": true,
              "priority": 1, "started_at": "ISO", "running_s": 180}],
 "waiting": [{"id": "...", "kind": "chat", "title": "...", "profile": "sales", "ref": {...},
              "user": null, "role": null, "watched": false, "position": 1,
              "priority": 4, "effective_priority": 3, "aged_levels": 1, "priority_set_by": null,
              "enqueued_at": "ISO", "waited_s": 420}],
 "updated_at": "ISO"}
```
`user` is null for system work. `POST /api/work-queue/{id}/priority` `{"priority": 1..5}` → `{"unit": {...}}`;
`POST /api/work-queue/{id}/cancel` → `{"unit": {...}}`. Both: 404 unknown id, 409 `{"error":"not_waiting"}`
when it already started or ended, 422 bad value.
`PUT /api/work-queue/settings` `{"max_running": 1..20, "aging_minutes": 1..60, "role_priority": {...1..5},
"system_priority": 1..5}` (any subset) → the settings part of the GET body.

### Chat stream events (PR 2 emits, PR 3 renders)
agent-home chat SSE stream: `queued` `{"position", "ahead", "waiting", "capacity"}` when the turn is
queued and on every position change; `queue_started` `{}` when it gets a slot; `queue_cancelled`
`{"by": "admin" | "user", "message": "..."}` then the stream ends. Members only ever get their own
position. A cancelled turn adds no assistant message to the transcript (role alternation stays intact).

## Delivery
1. **Queue core** — `work_queue.py`, config defaults, REST API, audit, tests including a real
   multi-process ordering test. Nothing calls it yet.
2. **Wiring** — every entry point above, suspend/resume on approvals and clarify, chat stream events,
   one gateway "you're #N" message when the wait passes 10 s, cancel handling per kind.
3. **agent-home** — Work queue page `/queue`, chat waiting chip, links from Settings and Capacity,
   i18n (en, zh-Hant).
Each PR targets `develop`, opens after the previous one is merged, and has leolau as reviewer.
Deploy after all 3 are merged.
