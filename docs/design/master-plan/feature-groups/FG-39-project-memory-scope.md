# FG-39 — Project memory scope

**Wave:** P13 · **Owner agent:** _unassigned_ · **Status:** PLAN — approved by Yan 2026-12-02 (answers in §Owner answers)

A long-running or information-heavy project keeps what it learns, and the
documents it reads, under its own scope. They appear on the project's own
memory map and are recalled first inside that project. They stay off the
person's own memory map unless asked for; recall everywhere else is unchanged.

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

## Decisions

1. **One memory tier, with a project tag.** No second store and no second
   embedding. Project memory is the same `memories`, `rag_documents` and
   `rag_chunks` rows with a nullable `project_id`. This answers FG-32's
   objection to "a second memory tier": recall, dedup, promotion (FG-29),
   ownership (FG-38) and the nightly projection all keep working on one table.
2. **The tag says where it belongs; visibility says who reads it.** They are
   separate columns. `project_id IS NULL` is personal memory, unchanged.
3. **The project's creator and the instance admins read project memory.** New
   visibility value `project:<project_id>:<creator_user_id>`, readable by the person who wrote
   the row, the project's creator (`projects.owner_user_id`) and instance
   `admin`/`owner`. Other project members do not read it. Ownership is
   unchanged: `owner_user_id` is still the person whose session wrote it
   (FG-38).
4. **Tagging is automatic, decided once per session.** A session that belongs
   to a project tags everything it writes. Nothing changes mid-conversation,
   so the system prompt and tool schema stay byte-stable (prompt caching).
5. **Recall is unchanged; inside a project, the project ranks first.** Outside
   a project, recall treats project memory the same as personal memory. The
   separation is the graph: the personal map leaves project memory off by
   default.
6. **No re-tagging of existing rows by default.** A per-project backfill
   command exists, dry-run first.

## Data model (additive, nullable; Postgres)

```sql
ALTER TABLE memories      ADD COLUMN project_id TEXT NULL;
ALTER TABLE rag_documents ADD COLUMN project_id TEXT NULL;
CREATE INDEX ON memories      (project_id) WHERE project_id IS NOT NULL;
CREATE INDEX ON rag_documents (project_id) WHERE project_id IS NOT NULL;

ALTER TABLE memories      ADD COLUMN project_deleted_name TEXT NULL;
ALTER TABLE rag_documents ADD COLUMN project_deleted_name TEXT NULL;
```

- `project_id` is `projects.id` from the SQLite `projects.db`. There is no
  foreign key across the two stores; the projects router is the only writer
  of the tag and the audience.
- Chunks inherit their document's `project_id` through `document_id`, so
  `rag_chunks` gets no column.
- `memory_projection` gets no column either. The map reads the tag through
  its existing joins to `memories` and `rag_documents`.
- The creator is carried in the visibility tag itself,
  `project:<project_id>:<creator_user_id>`, so one predicate serves the
  memory, projection and chunk tables, and Postgres RLS needs no lookup into
  `projects.db` and no mirror table to keep in sync. A project's creator is
  set when it is created and never changes. A project with no recorded creator
  yields `project:<project_id>`, read by its writers and the instance admins.
- `project_deleted_name` is set when the project is deleted (§Project
  lifecycle). The rows keep their `project_id`, so they can still be shown as
  "from deleted project <name>".

## Read rule (extends C2 `access.scope_filter`)

One clause is added to the existing predicate:

- a `project:<P>:<creator>` row is readable when I wrote the row, or I am
  `<creator>`, or I am an instance `admin`
  (instance `owner` keeps its bypass). It is not audited: these are a
  project's rows, not a person's private data.

Everything else is unchanged. A `private:<me>` row tagged with a project stays
readable by me only. Tables opt in to the clause (`scope_filter(...,
project_scope=True)` and the matching RLS policy); only the memory, projection
and RAG tables do.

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

- `memory_write` stores `project_id = P` and P's project visibility by
  default. One optional argument, `scope: "project" | "personal"`, lets the
  agent store a fact about the person (for example a preference) as personal.
  The argument is in the schema of every session, so the schema does not
  change with the session's project.
- Intent signals written by `task_registry` for that session carry the tag.
- Files become project documents (`rag_documents.project_id = P`,
  P's project visibility) when they are ingested by a project session
  (uploaded in the project chat, linked on its Files panel, or read by the
  agent during a project run or chat), and when they come from a Drive
  folder linked to the project, including its later syncs.
- A file already ingested as a personal document keeps its scope. Reading it
  in a project links it to the project with the existing pointer
  (`project_links(kind='file')`) instead of moving it.

## Recall

| Where the session is | `memory_query` / auto-recall searches |
|---|---|
| In project P | P's memories first (its own `top_k`), then everything else the caller may read to fill. |
| Not in a project | Everything the caller may read, as today: personal and project memory alike. |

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
  `visibility = 'private:<me>'`; the writer only, so a creator never takes a
  member's memory away from them) and
  "Move to project" on a personal one (its owner).

## Project lifecycle

- **Archive:** project memory stays, still scoped and readable as before.
- **Delete:** project memory and documents are kept. The delete sets
  `project_deleted_name` to the project's name, so the map and lists can say
  "from deleted project <name>". The same people keep reading them. The FG-32
  §13 delete confirmation states how many are kept.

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
| P1 | Memories: columns, the C2 clause + RLS, session → project resolution, `memory_write(scope=)`, tagged intent signals, deleted-project marking | P0 approved |
| P1b | Documents and backfill: `rag_documents` columns, ingestion tagging (project sessions, linked Drive folders, the personal-file pointer), `hermes memory scope backfill` | P1 |
| P2 | Recall: the table above for `memory_query`, auto-recall and `rag_search` | P1 |
| P3 | `agent-home`: `scope=` on the explorer endpoints, the Scope picker, the project Memories panel map, Move actions, delete-confirmation counts | P1 |

P2 and P3 can be built in parallel.

## Testing

- Negative read matrix over real Postgres: writer, creator, other member,
  non-member, instance admin, instance owner × `project:P`,
  `private:<writer>`+P, personal rows; again after the project is deleted.
- Recall ranking: in project A, A's rows rank before other rows.
- Tagging: a kanban worker, a project run and a project chat each write a
  tagged row; a personal chat writes an untagged one.
- Prompt-cache invariant: the system prompt and tool schema are identical for a
  project session and a personal session.
- Map: the project filter returns only P's points, with the same coordinates as
  `scope=all`.

## Owner answers (Yan, 2026-12-02)

| # | Question | Answer |
|---|---|---|
| 1 | Who reads project memory? | The instance admins and the project's creator (plus the writer, who owns the row). |
| 2 | What happens to project memory when the project is deleted? | Kept, marked as from a deleted project. |
| 3 | Backfill existing projects? | Only when asked, one project at a time, dry run first. |
| 4 | Does recall outside a project include project memory? | Yes, the same as personal memory. |
| 5 | Which files become project documents? | Files read by the agent during a project run or chat, and all files ingested while working in the project, including Drive syncs. |
