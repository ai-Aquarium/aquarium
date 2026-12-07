---
name: remember-file
description: Add, list and delete the user's knowledge-base files.
version: 2.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [Memory, RAG, Knowledge Base, Files]
    related_skills: [office-documents]
---

# Remember File Skill

Put documents into the knowledge base (the RAG corpus) for the person you
are chatting with, list what is there, and delete what they no longer want.
Everything runs through `hermes memory rag` in the `terminal`, as that person.
It does not search the corpus — use the `rag_search` tool for that.

## When to Use

- "Remember that grant PDF" / "save this file to memory" (a file on /files).
- "Add these notes / this folder to the knowledge base" (files on the box).
- "What's in my knowledge base?" / "Delete that old tender from memory."
- A triage skill decides an arrival matters (`--remembered-by <skill>`).

## Prerequisites

- Chat on an Aquarium box. The agent's `hermes` is a restricted wrapper:
  it acts only as the person in this chat (from the chat's principal
  ticket). Never pass `--as`; it is refused.
- Never use terminal SQL, `DATABASE_URL`, the Supabase service key, or
  stored OAuth tokens for knowledge-base work. These commands are the way.

## How to Run

From the `terminal`:

```bash
hermes memory rag remember-file ASSET_ID [--remembered-by NAME] [--force]
hermes memory rag ingest-files PATH... [--source-kind KIND] [--no-recursive] [--verbose]
hermes memory rag documents [--source-kind KIND] [--json]
hermes memory rag delete DOCUMENT_ID
```

`--project SLUG` / `--personal` on `remember-file` and `ingest-files` file
the document under a project or keep it personal (default: the chat's
project, if any).

## Quick Reference

| Action | Takes | Notes |
|---|---|---|
| `remember-file` | file asset UUID from /files | PDF/DOCX/text; `--force` re-ingests |
| `ingest-files` | files or folders you can read | `.md .txt .rst .csv .tsv .org`; private by default |
| `documents` | — | the person's readable documents with their ids |
| `delete` | document UUID from `documents` | only what the person owns or administers |

## Procedure

1. Work out what the person means: a file they sent (asset id from /files),
   files on the box (paths), or an existing document (`documents --json`).
2. Run the command. Paths are read as you (the agent's user); the gateway
   never opens a path on your behalf.
3. Report the result line: documents ingested / unchanged / skipped and
   why, or chunks removed.
4. Before `delete`, confirm with the person which document (title + id).

## Pitfalls

- `refused: ... no valid principal ticket` — this chat has no signed-in
  person (or the ticket expired). Tell the user to ask again from a chat
  signed in as themselves; do not look for another way in.
- `refused: --as ...` / `option '--as' is not allowed` — drop `--as`.
- `delete` exiting 1 ("cannot delete") — the document is not theirs, not
  in a project they created, and (unless they are owner/admin) not shared.
  Say so; another person's private document is never deleted.
- PDFs/DOCX on the box: `ingest-files` takes text only — publish them
  (`hermes files publish`, see `office-documents`) and `remember-file` them.
- Images, voice notes and binaries have no text and are skipped.

## Verification

`hermes memory rag documents` lists the new document (or no longer lists a
deleted one); `rag_search` finds a passage from it.
