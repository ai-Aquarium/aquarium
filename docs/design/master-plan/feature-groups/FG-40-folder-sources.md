# FG-40 — Folder sources: link a folder to a project or to your own memory

**Wave:** P14 · **Owner agent:** _unassigned_ · **Status:** F1–F5 built (plan approved by Yan 2026-12-02, answers in §Owner answers)

A person links a folder they can already read to a project, or to their own
memory. From then on the folder's files are kept in memory as documents: new
and changed files are added after each sync, and files removed from the
folder are kept and marked. One mechanism serves every kind of folder the box
supports today, so a new kind of folder plugs in without a second sync path.

Builds on FG-39 (project memory scope). A folder linked to a project files its
documents under the project (`rag_documents.project_id`, `project:` visibility),
so they sit on the project's memory map and rank first inside the project.

## Requirement (from Yan)

> For the Drive Folders, why it is only Google Drive? There are local folder,
> network VPN folder bridge and browser linked folder bridge.
>
> Please design a general folder source that can work with multiple folder
> sources.

## What exists today

| Folder kind | Where it lives | How the box reads it | Its own sync | Into memory? |
|---|---|---|---|---|
| **Network folder** (`net-<slug>`, `hermes_cli/vpn_folders.py`) | SMB share behind a Fortinet VPN | Local copy `/opt/data/vpn-copies/net-<slug>` when synced, else the live mount | `sync_loop` every `sync_interval_hours` (default 24) + "Sync now" | No — import into Files only |
| **Browser folder** (Folder Bridge, `f…` ids, `app-mcp/app_mcp/localcopy.py`) | The person's own computer | Only its local copy `<copy_root>/<sha256(user)[:32]>/<folderId>/files`; the live folder needs an open tab | The tab's `intervalHours` (default 24) + "Sync now"; `meta.json` `lastSyncAt` | No — import into Files only |
| **Box folder** (Files → Browse "Workspace", project folders in `project_folders`) | On the box | Directly | None | No (`hermes memory rag ingest-files` by hand) |
| Google Drive (`hermes_cli/rag_drive.py`) | Google | Drive API, whole account | `hermes-rag-ingest.timer` nightly | Yes — every file of each account, private to its owner |

Google Drive is not a folder kind in Files → Browse; it keeps its whole-account
sync unchanged. A Drive *folder* source can be added later as one more kind.

## Decisions

1. **One link, two targets.** A *folder link* joins one folder to either one
   project or the linker's own memory. The same folder may be linked more than
   once (to two projects, or a project and personal).
2. **Who may link.** Anyone who can read the folder (`vpn_folders.readable_folders`;
   their own browser copy; a box folder inside their workspace or a project
   folder of a project they can read). Linking to a project also needs project
   write access (owner, lead or member). Only the linker and the instance
   admins may unlink or change a link.
3. **Documents belong to the linker.** `owner_user_id` is the linker. Personal
   link → `private:<linker>`. Project link → the project's `project:` tag, read
   by the linker, the project's creator and the admins (FG-39 answer 1). The
   link dialog says so before a private folder is linked to a project.
4. **Each source keeps its own schedule (answer 3).** A network or browser
   folder is ingested after each completed local-copy sync — scheduled or
   "Sync now", both of which already exist. A box folder has no copy, so its
   link has its own interval (default 24 h) and a "Sync now".
5. **All subfolders, with skip patterns (answer 4).** Gitignore-style patterns
   per link (`*.tmp`, `Archive/`). Always skipped: hidden files and folders,
   Office lock files (`~$*`), symlinks.
6. **Removed files are kept and marked (answer 2).** A document whose file is
   no longer in the folder keeps its chunks and stays searchable, with
   `source_removed_at` set; recall and the map label it "removed from
   <folder> on <date>". If the file comes back, the mark is cleared.
7. **Unlinking stops the sync and keeps the documents** (same rule as a
   deleted project). The documents keep their scope; the link's name stays on
   them as provenance.
8. **File types** are the ones memory already extracts: text (`.md`, `.txt`,
   `.csv`, …), `.pdf`, `.docx` (`rag_files.extract_text_from_bytes`). Others
   are counted as skipped, with the reason, in the link's last result.

## Design

### The `FolderSource` interface (`hermes_cli/folder_links.py`: `resolve_root`)

```python
class FolderSource(Protocol):
    kind: str            # "network" | "browser" | "box"
    id: str              # net-<slug> | f<browser id> | box:<path>
    label: str
    def readable_by(self, principal) -> bool: ...
    def root(self) -> Optional[Path]:        # a readable tree on the box, or None
    def version(self) -> Optional[float]:    # when that tree last changed (copy synced_at)
    async def sync_now(self, principal) -> None
```

| Kind | `root()` | `version()` | `sync_now` |
|---|---|---|---|
| network | finished local copy, else the live mount (mounted by `ensure`) | copy `synced_at`; live-only folders: link interval | `vpn_folders.sync_now` |
| browser | `folder_copy_api.copy_files_dir(user, id)` | `meta.json` `lastSyncAt` | asks the tab (existing "Sync now"); no tab → read the copy as it is |
| box | the path, opened with `browse_api.open_dir_inside` | link interval | ingest pass now |

A new kind (Google Drive folder, OneDrive) implements the same four members.

### Data model (Postgres, beside `rag_documents`)

```sql
CREATE TABLE rag_folder_links (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id TEXT NOT NULL,          -- the linker
  source_kind   TEXT NOT NULL,          -- network | browser | box
  source_id     TEXT NOT NULL,
  label         TEXT NOT NULL,
  project_id    TEXT,                   -- NULL = the linker's own memory
  skip_patterns TEXT[] NOT NULL DEFAULT '{}',
  interval_hours INT NOT NULL DEFAULT 24, -- box folders only
  last_version  DOUBLE PRECISION,       -- source version last ingested
  last_run_at   TIMESTAMPTZ,
  last_result   JSONB,                  -- added / changed / unchanged / removed / skipped / failures
  unlinked_at   TIMESTAMPTZ,
  UNIQUE (owner_user_id, source_kind, source_id, project_id)
);
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS folder_link_id UUID;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS source_removed_at TIMESTAMPTZ;
```

Documents use `source_kind = 'folder'` and `source_ref = '<link id>:<relative path>'`,
so the existing `(source_kind, source_ref, owner_user_id)` key keeps one
document per file per link, and two links never overwrite each other.

### The ingest pass

1. A tick in the web server's lifespan (beside `vpn_folders.sync_loop`) visits
   every active link every few minutes. A link is due when its source's
   `version()` is newer than `last_version`, or its interval has passed (box),
   or "Sync now" was pressed.
2. Walk `root()` without following symlinks, apply the skip patterns, and
   compare each file's size and mtime with its document's
   `source_modified_at`. Only new or changed files are read and passed to
   `RagStore.ingest(..., project=…)`, whose content hash still skips an
   unchanged body.
3. Documents of the link whose file was not seen get `source_removed_at`.
   A walk that fails part-way (share unreachable, copy mid-sync) marks
   nothing removed.
4. Bounded like Drive ingestion: a per-pass file cap (default 200), files over
   the extractor limit skipped, `Nice`/idle IO when run from the timer. A pass
   that stops at the cap resumes at the next tick.
5. `last_result` records the counts and the first failures for the page.

### Surfaces

- **agent-home Files → Browse / Network folders / Folder Bridge:** each folder
  row gets "Link to memory…": choose *My memory* or a project, optional skip
  patterns. Shows the links, the last result and "Sync now".
- **agent-home project page → Files panel:** "Linked folders" with the same
  row, plus "Link a folder…" listing the folders the caller can read.
- **CLI:** `hermes memory rag folders list | link | unlink | sync`.
- **Routes:** `GET/POST /api/memory/folder-links`, `PATCH/DELETE /api/memory/folder-links/{id}`,
  `POST /api/memory/folder-links/{id}/sync`.

## F4 — Google Drive folders (built)

Kind `drive`, `source_id` = `<account>:<folder id>` (a folder link is accepted
and reduced to its id). It reuses the Workspace MCP credential files that
`ingest-drive` reads (`drive.readonly`), so it needs no new consent.

- **Read access:** admins may use any connected account; anyone else only an
  account they connected (the credential store's `drive` service owner).
- **Walk:** `files.list` with `'<id>' in parents`, recursively, skip patterns
  applied to relative paths. A subfolder that fails to list makes the pass
  partial, so nothing is marked removed.
- **Change test:** Drive's `modifiedTime`. Google Docs/Slides/Sheets export as
  text/CSV; other files download and go through the same extractors as box files.
- **Schedule:** no copy version, so the link's interval (24 h default) plus
  Sync now. Whole-account `ingest-drive` is unchanged.

## F5 — OneDrive / SharePoint folders (built)

Kind `onedrive`, `source_id` = `drives/<drive id>/items/<item id>`; a sharing
link is resolved through Graph `/shares/u!<link>/driveItem`. It uses the
existing app-only Microsoft Graph credentials (`MSGRAPH_TENANT_ID`,
`MSGRAPH_CLIENT_ID`, `MSGRAPH_CLIENT_SECRET`).

- **Permission:** the Microsoft app needs the **`Files.Read.All` application
  permission** with tenant-admin consent (it covers OneDrive and SharePoint
  document libraries). Without it Graph answers 401/403 and the link says so.
  Graph's shares API, which resolves a sharing link, needs
  `Files.ReadWrite.All` for app-only callers; with `Files.Read.All` only, link
  the folder as `drives/<drive id>/items/<item id>`.
- **Read access:** app-only permission reads every library in the tenant, so
  only instance admins/owner may link or sync these folders.
- **Walk:** `/drives/<d>/items/<i>/children` recursively, skip patterns on
  relative paths; a subfolder that fails makes the pass partial.
- **Download:** each file's short-lived `@microsoft.graph.downloadUrl`, fetched
  without the Graph token, then the box-file extractors.
- **Schedule:** the link's interval plus Sync now.

## Out of scope

- Writing back to a folder; any change to how folders are mounted or copied.
- Image/OCR and spreadsheet extraction.

## Phases (one PR each, against `develop`)

| Phase | Scope | Depends on |
|---|---|---|
| F1 | `hermes_cli/folder_links.py` (network, box), `rag_folder_links`, ingest pass + removed marks, web-server tick, `hermes memory rag folders` | FG-39 P1b |
| F2 | Browser-folder source (local copy, never read mid-sync), pass after each copy sync | F1 |
| F3 | agent-home: "Link to memory…", project "Linked folders", last result, "Sync now" | F1 |

## Testing

- Real Postgres: link → ingest → change a file → re-ingest only it → delete a
  file → `source_removed_at` set, still searchable → restore → mark cleared.
- Project link: documents carry `project_id`; a non-reader of the project gets
  nothing; personal link stays `private:<linker>`.
- Skip patterns, symlinks, a share that vanishes mid-walk (nothing marked
  removed), the per-pass cap resuming.
- agent-home route tests and the smoke URL mirror for the new routes.

## Owner answers (Yan, 2026-12-02)

| # | Question | Answer |
|---|---|---|
| 1 | Where can a folder be linked? | To a project or to my own memory. |
| 2 | A file is deleted from the folder | Kept, marked as deleted from the folder. |
| 3 | How often does a linked folder sync? | Each source on its own schedule, plus the existing "Sync now" button. |
| 4 | Which part of the folder is synced? | All subfolders, with optional patterns to skip. |
| 5 | Which sources first? | The folder types supported today (network, browser, box). |
