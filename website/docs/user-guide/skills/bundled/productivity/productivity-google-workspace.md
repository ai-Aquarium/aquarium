---
title: "Google Workspace — Gmail, Calendar, Drive, Sheets and Docs for the person"
sidebar_label: "Google Workspace"
description: "Gmail, Calendar, Drive, Sheets and Docs for the person"
---

{/* This page is auto-generated from the skill's SKILL.md by website/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. */}

# Google Workspace

Gmail, Calendar, Drive, Sheets and Docs for the person.

## Skill metadata

| | |
|---|---|
| Source | Bundled (installed by default) |
| Path | `skills/productivity/google-workspace` |
| Version | `2.1.0` |
| Author | Nous Research |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `Google`, `Gmail`, `Calendar`, `Drive`, `Sheets`, `Docs`, `Contacts`, `Email`, `OAuth` |
| Related skills | [`himalaya`](/docs/user-guide/skills/bundled/email/email-himalaya) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# Google Workspace Skill

Gmail, Calendar, Drive, Sheets, Docs and Contacts on the Google accounts
the person you are chatting with connected under **Settings → Connected
accounts**. In chat everything goes through the `google_workspace` tool: the
gateway holds and refreshes the OAuth token, so you never see one. This skill
does not connect accounts (the person does that in Settings) and never reads
tokens from files, the environment or the database.

## When to Use

- The person asks about their email, calendar, Drive files, Sheets or Docs.
- You need to download a Drive file or Gmail attachment, upload a file, copy,
  move, rename, share or delete something in their Google account.
- They have several Google accounts and want one of them.

Do not use it for another person's Google account, and do not use terminal SQL,
`DATABASE_URL`, the Supabase service key, `google_token.json` or
`app_prod.credentials` to get a token. If the tool refuses, tell the person why
(see Pitfalls); do not look for another way in.

## Prerequisites

- The `google_workspace` tool is in your tool list. It only appears once the box
  has a Google OAuth client (the owner sets it up in agent-home **Get ready →
  Google**). If it is missing, say so and point the owner there.
- The person has connected at least one Google account in **Settings →
  Connected accounts** with the services they need (Gmail, Calendar, Drive…).
- Single-user CLI profiles without a gateway client can use the terminal
  scripts in `references/cli.md` instead.

## How to Run

Call `google_workspace` with an `action`:

| action | args | does |
|---|---|---|
| `list_accounts` | — | the person's connected accounts and their scopes |
| `request` | `account`, `method` (GET/POST/PUT/PATCH/DELETE), `url`, `params`, `body` | one Google REST call, returns the JSON |
| `download` | `account`, `file_id` *or* `url` (+`params`), `path`, `export_mime` | saves a Drive file or any GET response to a file |
| `upload` | `account`, `path`, `name`, `parent`, `mime_type`, `file_id` | sends a local file to Drive (new file, or replaces `file_id`'s content) |

`url` is a full `https://*.googleapis.com/...` URL or a path such as
`drive/v3/files` (prefixed with `https://www.googleapis.com/`). Do not pass
`access_token` or `key`; the token is added for you.

Files: `path` is relative to the person's own folder (or an absolute path inside
it). Downloads land there; uploads must come from there. Use `read_file` or
`vision_analyze` on a downloaded file afterwards.

**Choosing the account.** Only the person's own accounts are reachable. With one
account, `account` may be omitted. With several, call `list_accounts`, pick the
one they mean (ask if unclear) and pass `account=EMAIL` on every call.

## Quick Reference

| Task | Call |
|---|---|
| Gmail profile | `request`, GET `gmail/v1/users/me/profile` |
| Save a Gmail draft, or mail when the Gmail API is off | `email_mailbox` with `mailbox=<the Google address>` (`draft`, `search`, `read`, `send`, `reply`) |
| Search mail | `request`, GET `gmail/v1/users/me/messages`, `params={"q": "is:unread newer_than:2d", "maxResults": 10}` |
| Read a message | `request`, GET `gmail/v1/users/me/messages/ID`, `params={"format": "full"}` |
| Attachment to file | `download`, `url="gmail/v1/users/me/messages/ID/attachments/AID"`, `path="invoice.pdf"` (saved as the file's bytes) |
| Send mail | `request`, POST `gmail/v1/users/me/messages/send`, `body={"raw": BASE64URL_RFC822}` |
| Calendars | `request`, GET `calendar/v3/users/me/calendarList` |
| Events | `request`, GET `calendar/v3/calendars/primary/events`, `params={"timeMin": ISO, "timeMax": ISO, "singleEvents": true, "orderBy": "startTime"}` |
| Create event | `request`, POST `calendar/v3/calendars/primary/events`, `body={summary, start:{dateTime}, end:{dateTime}}` |
| List Drive files | `request`, GET `drive/v3/files`, `params={"q": "name contains 'report' and trashed=false", "fields": "files(id,name,mimeType,modifiedTime)"}` |
| File metadata | `request`, GET `drive/v3/files/ID`, `params={"fields": "id,name,mimeType,size,parents,webViewLink"}` |
| Download / export | `download`, `file_id=ID` (Docs→pdf, Sheets→csv, Slides→pdf; `export_mime` overrides) |
| Upload | `upload`, `path="report.pdf"`, `parent=FOLDER_ID` |
| Copy | `request`, POST `drive/v3/files/ID/copy`, `body={"name": "Copy of …"}` |
| New folder | `request`, POST `drive/v3/files`, `body={"name": "Q4", "mimeType": "application/vnd.google-apps.folder"}` |
| Move | `request`, PATCH `drive/v3/files/ID`, `params={"addParents": NEW, "removeParents": OLD}` |
| Trash / delete | `request`, PATCH `drive/v3/files/ID` `body={"trashed": true}` / DELETE `drive/v3/files/ID` |
| Share | `request`, POST `drive/v3/files/ID/permissions`, `body={"type": "user", "role": "reader", "emailAddress": …}` |
| Read a sheet | `request`, GET `https://sheets.googleapis.com/v4/spreadsheets/ID/values/Sheet1!A1:D10` |
| Append rows | `request`, POST `https://sheets.googleapis.com/v4/spreadsheets/ID/values/Sheet1!A:C:append`, `params={"valueInputOption": "USER_ENTERED"}`, `body={"values": [[…]]}` |
| Read a Doc | `request`, GET `https://docs.googleapis.com/v1/documents/ID` |
| Contacts | `request`, GET `https://people.googleapis.com/v1/people/me/connections`, `params={"personFields": "names,emailAddresses"}` |

Gmail search operators: `references/gmail-search-syntax.md`.

## Procedure

1. If the person has or may have several accounts, `list_accounts` first and
   settle which `account` to use.
2. Read before you write: list/get to find the ids, using `fields` and
   `maxResults` to keep responses small.
3. Before sending email, creating or changing events, or editing Docs/Sheets,
   show the person what will happen (recipients, ids, content) and get a yes.
4. Deleting, trashing, clearing a calendar and sharing changes also raise an
   approval prompt in the chat; if they decline, stop.
5. For files, `download` into their folder and read it with `read_file` /
   `vision_analyze`; `upload` from their folder.

## Pitfalls

What the tool says when it refuses, and what to do:

| Refusal | Do |
|---|---|
| `google_workspace` not in your tools | The box has no Google client: tell the owner to set it up in Get ready → Google. |
| Gmail call fails with 403 "Gmail API has not been used … or it is disabled" | The box's Google project has the Gmail API off. Switch to `email_mailbox` with `mailbox=<the Google address>`: it reaches Gmail over IMAP/SMTP without the API. Don't look for tokens or other routes. |
| `no signed-in person is bound to this request` | Only signed-in chats can use it; ask the person to sign in. |
| `no Google account is connected` | Ask them to connect one in Settings → Connected accounts. |
| `several Google accounts are connected; pass account=` | Ask which one, then pass `account=`. |
| `no connected Google account with that address` | It is not theirs; you cannot use other people's accounts. Offer the ones listed. |
| `Google refused to refresh` / `has no refresh token` | Ask them to reconnect that account in Settings → Connected accounts. |
| `Google API error 403 … insufficient … scopes` | The account was connected without that service; reconnect it with it ticked. |
| `… was not approved` | The person declined; do not retry without asking. |
| `url must be a Google API address` / `that Google endpoint is not available` | Only Google API hosts are allowed; fix the URL. |
| path outside the person's folder | Use a path inside their folder. |
| `your role may not save files here` | Their role cannot save files; read with `request` instead, or ask the owner. |
| response `truncated` | Narrow it with `fields` / `maxResults`, or `download` it. |

- Calendar times need a timezone (`2026-03-01T10:00:00+08:00` or `Z`).
- Google-native files (Docs, Sheets, Slides) have no bytes of their own:
  `download` exports them; pass `export_mime` for another format.
- Prefer trash (`trashed: true`) over permanent DELETE.

## Verification

`google_workspace` `action=list_accounts` lists the person's accounts; a GET of
`gmail/v1/users/me/profile` or `drive/v3/about` with `params={"fields": "user"}`
returns their address.
