# FG-39 — Project memory scope

**Wave:** P13 · **Owner agent:** _unassigned_ · **Status:** PLAN — awaiting owner approval (Yan, 2026-12-02)

A long-running or information-heavy project keeps what it learns, and the
documents it reads, under its own scope. They appear on the project's own
memory map and are recalled first inside that project. They stay out of the
person's own memory map and personal recall unless asked for.

This reverses FG-32 decision 13 ("Memories: curated pointers, not a project
memory namespace") for memories **written inside a project**. Pointers stay:
a project can still link a personal memory it did not write.

## Requirement (from Yan)

> Is it possible to create a dedicated memory graph for a given project? The
> idea is, for some long running or projects with a lot of info, it would be
> more organized and more efficient to store the project related info in its
> own memory graph, instead of, polluting the user's own memory graph.

## Why now: what is in a person's graph today

Leo's box, 2026-12-02 (`app_prod`):

| Points on the memory map | Count |
|---|---|
| Document chunks (`rag_chunks`: 900 uploaded files, 753 Drive files, 10 local) | 52,516 |
| Memories, `kind='intent_signal'` (one per chat message, topic `task_discovery`) | 1,002 |
| Memories, `kind='fact'` | 49 |

- No memory, document or projection row records a project. A fact learnt in a
  project chat, a project run or a project card lands in the person's own
  scope, exactly as one learnt in a personal chat does.
- A project's working documents (for example the HKIA T2 tender PDFs) are
  ingested as the uploader's private documents. They sit in the uploader's
  map and recall next to everything else.
- Intent signals are a separate problem: they are not project knowledge.
  PR #1225 leaves them off the map by default.

## Decisions (recommended defaults; §Open questions lists what the owner settles)

1. **One memory tier, with a project tag.** No second store and no second
   embedding. Project memory is the same `memories`, `rag_documents` and
   `rag_chunks` rows with a nullable `project_id`. This answers FG-32's
   objection to "a second memory tier": recall, dedup, promotion (FG-29),
   ownership (FG-38) and the nightly projection all keep working on one table.
2. **The tag says where it belongs; visibility says who reads it.** They are
   separate columns. `project_id IS NULL` is personal memory, unchanged.
3. **Project members read project memory.** New visibility value
   `project:<project_id>`, readable by the project's owner and members.
   Ownership is unchanged: `owner_user_id` is still the person whose session
   wrote it (FG-38).
4. **Tagging is automatic, decided once per session.** A session that belongs
   to a project tags everything it writes. Nothing changes mid-conversation,
   so the system prompt and tool schema stay byte-stable (prompt caching).
5. **Inside a project, recall prefers the project; outside, it leaves projects
   out.** No project's memory leaks into another project's recall.
6. **No re-tagging of existing rows by default.** A per-project backfill
   command exists, dry-run first.

## Data model (additive, nullable; Postgres)

```sql
ALTER TABLE memories      ADD COLUMN project_id TEXT NULL;
ALTER TABLE rag_documents ADD COLUMN project_id TEXT NULL;
CREATE INDEX ON memories      (project_id) WHERE project_id IS NOT NULL;
CREATE INDEX ON rag_documents (project_id) WHERE project_id IS NOT NULL;

-- Mirror of who may read a project, maintained by projects_api.
CREATE TABLE project_audience (
  project_id TEXT NOT NULL,
  user_id    TEXT NOT NULL REFERENCES principals(user_id) ON DELETE CASCADE,
  PRIMARY KEY (project_id, user_id)
);
```

- `project_id` is `projects.id` from the SQLite `projects.db`. There is no
  foreign key across the two stores; the projects router is the only writer
  of the tag and the audience.
- Chunks inherit their document's `project_id` through `document_id`, so
  `rag_chunks` gets no column.
- `memory_projection` gets no column either. The map reads the tag through
  its existing joins to `memories` and `rag_documents`.
- `project_audience` exists because RLS in Postgres cannot read
  `projects.db`. `projects_api` rewrites a project's rows when its owner or
  `project_members` change, the same moment `project_member_changes` is
  written, and resyncs every project when the router starts. The authority stays in
  `projects.db`; the mirror only grants reads.

## Read rule (extends C2 `access.scope_filter`)

One clause is added to the existing predicate:

- `visibility = 'project:' || P` is readable when `(P, me)` is in
  `project_audience`. Instance `owner` keeps its bypass. It is not audited:
  like FG-25's team rows, these are a project's rows, not a person's private
  data.

Everything else is unchanged. A `private:<me>` row tagged with a project stays
readable by me only. Leaving a project removes the audience row, so the next
read (not the next session) stops returning its memory.

## Write path: which session belongs to a project

The `supabase_pgvector` provider resolves the session's project once, at
`initialize()`, in this order:

| Session | Resolved from |
|---|---|
| Kanban worker for a project card | `HERMES_KANBAN_TASK` → `tasks.project_id` |
| Project run (seeded session) | `project_runs.session_id` |
| Project group chat turn | `project_chat_prepares.session_id` / the project chat router |
| Anything else | none: personal, as today |

When resolved:

- `memory_write` stores `project_id = P`, `visibility = 'project:P'` by
  default. One optional argument, `scope: "project" | "personal"`, lets the
  agent store a fact about the person (for example a preference) as personal.
  The argument is in the schema of every session, so the schema does not
  change with the session's project.
- Intent signals written by `task_registry` for that session carry the tag.
- Files ingested from the project (uploaded in the project chat, linked on
  its Files panel, or a Drive folder linked to it) are ingested with
  `rag_documents.project_id = P`, `visibility = 'project:P'`.

## Recall

| Where the session is | `memory_query` / auto-recall searches |
|---|---|
| In project P | P's memories first (its own `top_k`), then personal memories to fill. Other projects never. |
| Not in a project | Personal memories only (`project_id IS NULL`). |
| Either, with `scope: "all"` | Everything the caller may read, as today. |

`rag_search` follows the same rule for documents.

## Map and pages (`agent-home`)

- **One projection basis, filtered.** The nightly fit stays whole-corpus. A
  project map is the same coordinates filtered to `project_id = P`, so it
  needs no fitting of its own and its dots sit where they do on the full map.
  If a project's points turn out too bunched to read, fitting a basis per
  project is a later, additive option.
- `GET /api/memory/explorer/projection?scope=personal|all|project:<id>`;
  default `personal`. `/rows` and `/projection/query` take the same `scope`.
- **Memory page:** a Scope picker next to "Whose data" (Personal by default,
  then each project the caller can read, then All).
- **Project page → Memories panel:** the project's own map and list, with the
  existing curated pointers listed below as "Linked from personal memory".
- **Move:** "Move to my memory" on a project memory (sets `project_id` NULL and
  `visibility = 'private:<me>'`; the writer or a project lead) and "Move to
  project" on a personal one (its owner).

## Project lifecycle

- **Archive:** project memory stays, still scoped; members keep reading it.
- **Delete:** the FG-32 §13 delete confirmation lists the number of project
  memories and documents, and deletes them with the project.

## Existing data

Nothing is re-tagged by migration. For a project that already has history
(for example P7 on the HSD box):

```
hermes memory scope backfill --project <slug> [--apply]
```

tags the memories and documents whose `source_session` is one of that
project's sessions (runs, cards, project chats). Without `--apply` it only
prints the counts.

## Out of scope

- FG-25 groups (still deferred). `project:<id>` is a fixed audience, not a
  group hierarchy.
- A memory in two projects. It belongs to one project and is linked from the
  other with the existing pointer.
- Cross-profile project memory. A project spanning profiles keeps each
  profile's memory in that profile (FG-27), tagged with the same `project_id`.

## Phases (one PR each, against `develop`)

| # | Scope | Depends on |
|---|---|---|
| P0 | This document | — |
| P1 | Store and write path: columns, `project_audience` + its sync, the C2 clause, session → project resolution, `memory_write(scope=)`, tagged intent signals and ingestion, the backfill command | P0 approved |
| P2 | Recall: the table above for `memory_query`, auto-recall and `rag_search` | P1 |
| P3 | `agent-home`: `scope=` on the explorer endpoints, the Scope picker, the project Memories panel map, Move actions, delete-confirmation counts | P1 |

P2 and P3 can be built in parallel.

## Testing

- Negative read matrix over real Postgres: non-member, former member, member,
  lead, instance owner × `project:P`, `private:<writer>`+P, personal rows.
- Recall isolation: a session in project A never receives project B's rows,
  and a personal session never receives either without `scope: "all"`.
- Tagging: a kanban worker, a project run and a project chat each write a
  tagged row; a personal chat writes an untagged one.
- Prompt-cache invariant: the system prompt and tool schema are identical for a
  project session and a personal session.
- Map: `scope=project:P` returns only P's points, with the same coordinates as
  `scope=all`.

## Open questions for the owner

| # | Question | Recommended default |
|---|---|---|
| 1 | Who reads project memory? | All project members. |
| 2 | Deleting a project: delete its memory, or move it to each writer's personal memory? | Delete, after the confirmation shows the counts. |
| 3 | Backfill existing projects? | Only when asked, per project. |
| 4 | Should personal recall ever include project memory without being asked? | No. |
| 5 | Project files: tag on ingestion only when uploaded or linked in the project, or also when the agent reads a personal file during a project run? | Only uploaded or linked in the project. |
