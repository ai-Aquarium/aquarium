---
name: aquarium-data
description: Reach Aquarium's own data without database keys.
version: 1.4.0
author: Leo Lau (leolau), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Aquarium, Database, Supabase, Inbox, Knowledge base, Files, Security]
    related_skills: [data-questions, incomings, remember-file, office-documents, google-workspace]
---

# Aquarium Data Skill

Which tool or command to use for each kind of work on Aquarium's own data:
the inbox, files, to-dos, goals, the knowledge base and connected Google
accounts. Every path here runs in the gateway or through the restricted
`hermes` wrapper, as the person you are chatting with, so they only reach
what they may see. It never uses `DATABASE_URL`, the Supabase service-role
key, `SUPABASE_ACCESS_TOKEN`, `psql` or `app_prod.credentials`.

## When to Use

- A command failed because the terminal has no database credentials ("The
  agent's terminal does not get DATABASE_URL ...").
- You are about to write SQL against Aquarium's tables, call Supabase
  Storage, or read an OAuth token from the database. Stop and pick the row
  below instead.

## Prerequisites

- A chat with a signed-in person (agent-home, Telegram, WhatsApp...). Cron
  jobs and kanban cards have no person, so the per-person commands refuse.
- `site_db` and `rag_search` are in your tool list; `google_workspace` is
  there once the box has a Google OAuth client.

## How to Run

Pick the row that matches the job:

| Job | Use |
|---|---|
| Count, list or join inbox items, files, to-dos, goals | `site_db` `app_describe`, then `app_query` (one SELECT over `inbox`, `files`, `todos`, `goals`) |
| Audit the knowledge base: which documents, how many chunks | `site_db` `app_query` over `knowledge_documents` / `knowledge_chunks` |
| Read passages from the knowledge base | `rag_search` |
| Browse or open inbox arrivals | `terminal`: `hermes incomings list`, `search "TEXT"`, `show ID` |
| Add files to the knowledge base | `terminal`: `hermes memory rag ingest-files PATH...` |
| List or delete knowledge-base documents | `terminal`: `hermes memory rag documents --json`, `hermes memory rag delete ID` |
| Keep an inbox arrival or a /files file in memory | `terminal`: `hermes incomings remember ID`, `hermes memory rag remember-file ASSET_ID` |
| Put a file on the person's Files page | `terminal`: `hermes files publish PATH --name NAME` |
| Read an inbox attachment or a /files file (e.g. a WhatsApp photo for `vision_analyze`) | `terminal`: `hermes files get FILE_ID --out ./NAME` |
| Gmail, Calendar, Drive on their Google accounts | `google_workspace` (see the google-workspace skill) |
| Email on a connected mailbox (IMAP/SMTP) or a connected Google account: search, read, draft, send, reply (no Gmail API needed) | `email_mailbox` |
| Owner/admin question none of the above can answer | `site_db` `admin_query` (approval every call) |
| New tables for an app, dashboard or tracker | `terminal`: `hermes tool new <slug> --template nextjs-supabase --hosting local` gives the app its own database; write the tables as migrations in the app (vibe-code-app skill) |

Load the related skill for the details: data-questions (`site_db`),
incomings, remember-file, office-documents (publishing) and
google-workspace.

## Quick Reference

```
site_db action=app_describe
site_db action=app_query areas=["inbox"] sql="SELECT surface, count(*) FROM inbox GROUP BY 1"
hermes incomings list --surface whatsapp --since 7d
hermes memory rag documents --json
hermes memory rag ingest-files ./report.pdf
hermes files publish ./quote.pdf --name "Quotation.pdf"
hermes files get 84bb093f-cd3e-4e41-b32c-1ee2706f6125 --out ./photo.jpg
```

## Procedure

1. Match the request to a row in the table. If two fit, prefer the read-only
   one (`app_query`, `rag_search`, `incomings list`).
2. Run it. Never add `--as` or `--actor`: the wrapper fills in the person
   from the chat and refuses anyone else.
3. If it refuses, tell the person what it said and stop (see Pitfalls).
4. Only the owner or an admin may use `admin_query`, and only after the
   areas could not answer. Each call asks them to approve it.

## Pitfalls

- **"runs only for the person in this chat"**: there is no signed-in person
  (a cron job or card). Say so; don't retry as the owner.
- **"can only be the person in this chat"**: you passed someone else's
  name. Drop the option.
- **"is not available" / "is not allowed here"**: the wrapper doesn't allow
  that command or option. Use the table; don't look for another binary,
  file or key.
- **Missing rows**: `app_query` only sees what the person may see. Tell them
  instead of looking for a wider way in.
- **"Create the tables" / "set up a database"**: that is an app, never
  SQL run by hand or a hosted Supabase project. Create it with
  `hermes tool new` (see the table) and put the SQL in its
  `supabase/migrations/`; `hermes tool build` applies it. Never ask the
  person for a database URL, password or token.
- **No database credentials**: this is intentional. Never ask the person to
  turn `security.terminal_database_credentials` on so you can finish a task.
- **A script or command needs the credentials**: don't go looking for them.
  No `.env`, config or credential-store code, process environments, other
  scripts' DSNs, internal APIs or guessed passwords. The terminal adds a
  `credentials_notice` to each such command and refuses them after 3. Use
  the table; if no row fits, tell the person what you couldn't do and stop.

## Verification

`site_db action=app_describe` lists the areas, and `hermes memory rag
documents --json` exits 0 with the person's documents.
