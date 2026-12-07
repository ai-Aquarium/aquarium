---
name: data-questions
description: "Answer questions from Supabase data using the dictionary."
version: 1.3.0
author: Leo Lau (leolau), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Data, SQL, Database, Dictionary, Supabase]
    related_skills: [site-to-schema, incomings]
---

# Data Questions Skill

Answers questions that need numbers or rows from data Aquarium holds: a
site's tables (site-to-schema), connected databases, and the person's own
to-dos, goals, files, inbox and knowledge base. Everything goes through the
`site_db` tool, which runs as the person chatting: they only ever see rows
they may see. It never writes app data and never uses database keys.

## When to Use

- "How many …", "which …", "list …" questions over a site, a connected
  database, or the person's own Aquarium data.
- Knowledge-base audits: "which documents from Drive are ingested, how many
  chunks each, which are missing".
- Inbox and file counts or joins: "emails with attachments this week",
  "which uploaded files are not in the knowledge base yet".
- Building or fixing a source's data dictionary.

Not for reading a passage of a document (use `rag_search`) or one inbox
arrival in full (the incomings skill).

## Prerequisites

- The `site_db` tool (enabled on every Aquarium box).
- A signed-in person bound to the chat. App data is a private copy of what
  that person may see; owners see everything, everyone else sees their own
  rows, shared rows, rows granted to them and their projects' rows.
- Nothing else. **Never** use `DATABASE_URL`, `psql`, the Supabase service
  key or stored OAuth tokens from the `terminal` for app data: those keys
  are switched off on Aquarium boxes and would bypass the person's scope.

## How to Run

Call the `site_db` tool with an `action`:

| Source | Look | Query |
|---|---|---|
| Their own Aquarium data (`source=app`) | `app_describe` | `app_query` (areas, sql) |
| A site (`source` = slug from `list_sites`) | `describe` (site, entity?, q?) | `query` (site, sql, params?) |
| A connected database (`source` = ref, e.g. `mssql:erp`) | `describe` (source, entity?, q?) | `query` (source, sql, params?) |

Owner/admin only, when the areas can't answer: `admin_query` (sql,
max_rows?) over Aquarium's own app tables (see below).

Dictionary actions on any source: `dictionary` (source, q?, entity?,
top_k?), `study`, `propose_dictionary`; `list_sources` lists every source.

## Quick Reference

App data areas for `app_query` (each is a table named after the area; pass
only the areas the SQL reads in `areas`):

| Area | Useful columns |
|---|---|
| `todos`, `goals` | as `app_describe` lists them |
| `inbox` | `surface`, `kind`, `sender_name`, `subject`, `body`, `occurred_at`, `has_attachments`, `metadata` (jsonb: email `to`/`cc`/`folder`, WhatsApp `is_group`/`media_type`), `document_id`, `attention_*` |
| `files` | `filename`, `content_type`, `byte_size`, `sha256`, `storage_bucket`, `storage_path`, `document_id` (set once in the knowledge base), `inbound_item_id` (the inbox item it came with) |
| `knowledge_documents` | `source_kind`, `source_ref`, `title`, `chunk_count`, `ingested_at`, `source_modified_at`, `project_id` |
| `knowledge_chunks` | `document_id`, `ordinal`, `section`, `token_count`, `text` (first 300 characters only) |

Example — uploaded files in the knowledge base and their chunks
(`areas=["knowledge_documents"]`):

```sql
SELECT title, source_ref, chunk_count, ingested_at
FROM knowledge_documents WHERE source_kind = 'file' ORDER BY ingested_at DESC
```

Files not in the knowledge base yet: `SELECT filename FROM files WHERE
document_id IS NULL` with `areas=["files"]`. Attachments of inbox items:
`SELECT i.subject, f.filename FROM inbox i JOIN files f ON f.inbound_item_id = i.id`
with `areas=["inbox", "files"]`. Check `source_kind` values with a
`SELECT DISTINCT` first; they depend on what was ingested.

## Procedure

1. **Pick the source.** Their own Aquarium data → `app`; a site → its
   slug; a connected database → its `ref`. You see a database if you
   connected it, it was shared with you, or you are an admin; you read it
   through its owner's saved read-only login.
2. **Read the dictionary**: `site_db action=dictionary source=… q="<the
   question>"`. It says what each table and column means, the grain, the
   joins and the agreed metric definitions. A small dictionary comes back
   whole (`search.mode` `all`); a large one as the best matches for `q`
   (`semantic`, or `keyword` when embeddings are off; `top_k` default 8),
   or without `q` as an `index`. Fetch other tables with `entity=<table>`
   or a narrower `q` (names in `search.more` matched but didn't fit). Not
   sure which source? `source=all q=…`. Use its metric definitions; never
   invent another. `entity=` on an undescribed table returns its live
   structure (`studied`): answer from it and say it isn't described.
   When the source shows `schema_drift`, entries marked `stale` may no
   longer match: warn, and offer to `study` and `propose_dictionary`.
3. **Look before you write SQL**: `app_describe` or `describe`. Check column
   names, fill and common values.
4. **Ask when it's unclear.** If the question could mean two things (which
   date, which status counts as "done", gross or net), ask one short
   question instead of guessing.
5. **Run one SELECT** in the source's own dialect (T-SQL `TOP`, MySQL
   backticks; app data is PostgreSQL), values in `params` as `:name`.
   For chunk counts prefer `knowledge_documents.chunk_count` (no chunk
   copy); "missing" documents are the expected titles or refs the person
   gives you that have no row.
6. **Answer**, then in one line: the source, the dictionary version used
   ("dictionary v3", or "no dictionary yet") and the SQL in a code block.
7. **End the message with a `data-answer` block** so agent-home can show the
   source, Show SQL and "Was this right?" under the answer (it hides the
   block):

   ```data-answer
   {"source_id": "<source.id>", "source": "<source.name>", "version": 3,
    "tables": ["shipments"], "question": "<the person's question>",
    "sql": "<the SQL you ran>", "undescribed": []}
   ```

   `version` is null with no approved dictionary; `undescribed` lists the
   tables you used that have no entry. One JSON object, nothing after it.

### Owner/admin last resort: `admin_query`

Only when `app_describe`/`app_query` (and the other `site_db` sources) can't
answer, and the person chatting is the owner or an admin. Never reach the app
database from the `terminal` (`psql`, `DATABASE_URL`, the Supabase service
key) or pull OAuth tokens out of it; this is the path instead.

- **Call:** `site_db` `action=admin_query`, `sql` = one read-only SELECT (or
  `WITH … SELECT`) over Aquarium's own app tables, unqualified names;
  `max_rows` optional. It runs in the gateway as the person chatting, under
  their row rules.
- **Approval:** the person is asked to approve every call; an earlier
  "approve for session" doesn't carry over. Say what you'll read and why
  before you call it, and make each query count.
- **Caps:** at most 200 rows and 15 s. Aggregate in SQL; if `truncated`,
  say the list is cut off.
- **Secrets:** `credentials`, `invitations`, `secret_requests` and similar
  tables, and columns that look like passwords, tokens, hashes, keys or
  payloads, can't be read; the result's `hidden` lists them. Name the
  columns you need instead of `*`.
- **Refusals:** a member or viewer is refused: answer from their areas or
  tell them to ask the owner or an admin. "denied", "timed out" or "nobody
  can be asked" (cron, kanban workers): don't retry or try another way; say
  what you couldn't check. `permission denied` on a table or column: it's
  secret by design; drop it from the query. "not set up on this box": an
  admin needs to run `hermes db migrate`.

### Improve the dictionary

Only the source's owner approves; you only add to the draft.

- **The person teaches you** ("revenue excludes refunds"): offer to save it,
  and on yes call `propose_dictionary` with `origin=chat` and that table's
  whole entry (read it first, change only what they said).
- **They confirm an answer is right**: offer to save the question and SQL
  as a verified example (`origin=feedback`, the table's `examples`). In
  agent-home, "Yes, save as example" under the answer does this.
- **They correct an answer** (or say "No, correct it"): fix the answer, then
  offer to fix the definition with `origin=feedback`.
- **"Build dictionary" / "describe these tables"**: call `study` (it reads
  undescribed tables first; `schemas=` or `entities=` narrow it), draft an
  entry per table (meaning, one row, grain, column notes, joins, metrics),
  ask about anything you can't tell, then one `propose_dictionary` with
  `origin=study`.

After proposing, say the draft waits for the owner's approval under Data in
agent-home, and answers keep using the approved version until then. Never
propose without the person asking or agreeing.

## Pitfalls

- **Refusals are final for that request.** Say what was refused and why in
  plain words; do not retry through the `terminal`, `DATABASE_URL`, `psql`
  or another key. Common ones from `app_query`:
  - `areas= is required` / `unknown area`: pass areas from the list it gives.
  - `… has more than 50,000 rows you can see`: the area is too big to copy;
    use fewer areas, or ask the person to narrow the question.
  - `no signed-in person is bound to this request`: the chat has no
    requester (e.g. an unattended job); say app data needs a signed-in person.
  - `refused: the aquarium_data_sandbox login can reach …`: the box's
    sandbox is misconfigured; tell the person to ask their admin.
  - Only one read-only SELECT runs; writes are refused.
- Results stop at 500 rows: if `truncated` is true, aggregate in SQL or say
  the list is cut off. Never page through raw rows to count them.
- Chunk `text` is only the first 300 characters; read passages with
  `rag_search`, never quote a clipped chunk as the whole passage.
- Fewer rows than expected usually means the rows are not visible to this
  person, not that they don't exist: say so instead of claiming absence.
- Everything learned about a source goes in its dictionary, never in a
  skill: `skill_manage` refuses skill text that names the `site_db` tool.

## Verification

`site_db action=app_describe` lists the areas with their columns and row
counts; `site_db action=app_query areas=["knowledge_documents"]
sql="SELECT count(*) FROM knowledge_documents"` returns one row.
