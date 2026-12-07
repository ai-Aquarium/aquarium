"""``hermes memory rag`` — ingest documents into layer 4, and search them.

The agent gets ``rag_search`` as a tool; a human gets this, because ingestion is
a long, resumable, off-peak job rather than something to run inside a
conversation. Everything here acts as a named principal whose role is read from
the ``principals`` table (never asserted on the command line), so a document
ingested by one person is that person's until they share it.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Sequence

from hermes_cli.access import PrincipalStore
from hermes_cli.config import load_config
from hermes_cli.datastore import get_store
from hermes_cli.rag_drive import (
    DriveError,
    GoogleDriveReader,
    IngestSummary,
    accounts_to_ingest,
    credential_path,
    ingest_drive,
)
from hermes_cli.rag_files import (
    FileIngestSummary,
    collect_files,
    extract_text_from_bytes,
    ingest_files,
    read_document,
    read_tar,
)

#: Where the Google Workspace MCP server keeps its per-account credentials,
#: relative to the Hermes home. Ingestion reuses them rather than asking the
#: user to consent a second time for the same scopes.
DEFAULT_CREDENTIALS_SUBPATH = "google-workspace/credentials"


def _credentials_dir(args: argparse.Namespace) -> Path:
    if getattr(args, "credentials_dir", None):
        return Path(args.credentials_dir).expanduser()
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home()) / DEFAULT_CREDENTIALS_SUBPATH


def _stores(args: argparse.Namespace):
    from plugins.memory.supabase_pgvector.rag import RagStore
    from plugins.memory.supabase_pgvector.store import PgvectorMemoryStore

    config = load_config()
    mode = getattr(args, "mode", None)
    app_store = (
        get_store("supabase-app", mode) if mode else get_store("supabase-app")
    )
    memory = PgvectorMemoryStore(app_store, config=config)
    return RagStore(memory), PrincipalStore(app_store)


def _project_for(args: argparse.Namespace):
    """The project an ingest is filed under (FG-39), or ``None`` for personal.

    ``--project`` names one; ``--personal`` opts out; otherwise a command the
    agent runs inside a project session files under that project.
    """
    from hermes_cli.project_memory import current_session_project, resolve_project

    if getattr(args, "personal", False):
        return None
    ref = getattr(args, "project", None)
    if ref:
        project = resolve_project(ref)
        if project is None:
            raise SystemExit(f"No project '{ref}'.")
        return project
    return current_session_project()


def _add_project_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--project",
        default=None,
        help=(
            "File new documents under this project (id or slug). Default: the "
            "project of the agent session running the command, if any"
        ),
    )
    group.add_argument(
        "--personal",
        action="store_true",
        help="Keep the documents personal even inside a project session",
    )


_NO_TICKET = (
    "refused: `hermes memory rag` from the agent's terminal acts only as the "
    "person in this chat, and this call has no valid principal ticket (missing, "
    "forged or expired)."
)


def _agent_requester():
    from hermes_cli import principal_ticket

    try:
        return principal_ticket.agent_requester()
    except principal_ticket.NoTicket:
        raise SystemExit(_NO_TICKET) from None


async def _principal(principals: PrincipalStore, user_id: str):
    requester = _agent_requester()
    if requester is not None and requester != user_id:
        raise SystemExit("refused: --as does not match the requester's principal ticket.")
    principal = await principals.get(user_id)
    if principal is None or (requester is not None and not principal.active):
        raise SystemExit(
            f"No principal '{user_id}'. Run 'hermes member list' to see who "
            "is enrolled."
        )
    return principal


def _report(summary: IngestSummary) -> None:
    print(f"\n  account        {summary.account or '(default)'}")
    print(f"  files seen     {summary.seen}")
    print(f"  ingested       {summary.ingested} ({summary.chunks} chunks)")
    print(f"  unchanged      {summary.unchanged}")
    print(f"  skipped        {summary.skipped}")
    if summary.failures:
        print(f"  failures       {len(summary.failures)}")
        for failure in summary.failures[:10]:
            print(f"    - {failure}")
    print()


def total_failure(summaries: Sequence[IngestSummary]) -> str:
    """Why the run failed outright, or ``""`` when it accomplished something.

    Ingestion carries on past a document it cannot store, which is right — one
    bad export must not strip the rest of Drive out of recall. But it runs from
    a timer, where the exit code is the only thing anyone reads, and "ingested
    0, failed 120" then looks exactly like "nothing new to do".
    """
    failed = sum(len(summary.failures) for summary in summaries)
    if not failed:
        return ""
    stored = sum(summary.ingested + summary.unchanged for summary in summaries)
    if stored:
        return ""
    return (
        f"every document attempted failed ({failed}) — nothing was ingested; "
        "the failures above name the cause"
    )


def cmd_rag_ingest_drive(args: argparse.Namespace) -> None:
    directory = _credentials_dir(args)
    accounts = accounts_to_ingest(directory, args.account or [])
    if not accounts:
        # A box with no Drive connected has nothing to ingest; the nightly
        # timer must not fail for it. A named account still errors above.
        print(
            f"No Google Drive account is connected ({directory}); nothing to "
            "ingest. Connect one through the google-workspace skill."
        )
        return
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        await rag.initialize()
        summaries = []
        for account in accounts:
            reader = GoogleDriveReader.from_file(
                credential_path(directory, account)
            )
            summaries.append(
                await ingest_drive(
                    rag,
                    principal,
                    reader,
                    limit=int(args.limit),
                    account=account,
                    progress=_progress if args.verbose else None,
                )
            )
        return summaries

    summaries = asyncio.run(run())
    for summary in summaries:
        _report(summary)
    verdict = total_failure(summaries)
    if verdict:
        raise SystemExit(verdict)


def _progress(file, outcome: str) -> None:
    print(f"  {outcome:34} {file.name[:60]}")


def _report_files(summary: FileIngestSummary) -> None:
    print(f"\n  files seen     {summary.seen}")
    print(f"  ingested       {summary.ingested} ({summary.chunks} chunks)")
    print(f"  unchanged      {summary.unchanged}")
    print(f"  skipped        {summary.skipped}")
    if summary.failures:
        print(f"  failures       {len(summary.failures)}")
        for failure in summary.failures[:10]:
            print(f"    - {failure}")
    print()


def cmd_rag_ingest_files(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)
    read = read_document
    if args.paths == ["-"]:
        documents = read_tar(sys.stdin.buffer, recursive=not args.no_recursive)
        files = list(documents)
        read = documents.__getitem__
    else:
        files = collect_files(args.paths, recursive=not args.no_recursive)
    if not files:
        raise SystemExit(
            "No files matched. Name files directly, or a directory holding "
            "text documents (.md, .txt, .rst, .csv)."
        )

    project = _project_for(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        await rag.initialize()
        return await ingest_files(
            rag,
            principal,
            files,
            source_kind=args.source_kind,
            progress=_progress if args.verbose else None,
            project=project,
            read=read,
        )

    _report_files(asyncio.run(run()))


def cmd_rag_search(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)

    async def run():
        from hermes_cli.project_memory import current_session_project

        principal = await _principal(principals, args.acting_as)
        project = current_session_project()
        return await rag.search(
            principal,
            args.query,
            top_k=int(args.top_k),
            source_kind=args.source_kind,
            project_id=project.id if project is not None else None,
        )

    hits = asyncio.run(run())
    if not hits:
        print("\n  no passages matched\n")
        return
    print()
    for hit in hits:
        owner = "" if hit.owner_user_id == args.acting_as else f"  [{hit.owner_user_id}]"
        print(f"  {hit.citation}{owner}")
        print(f"    {hit.text.strip()[:400]}")
        arms = ",".join(
            name
            for name, rank in (
                ("vector", hit.vector_rank),
                ("lexical", hit.lexical_rank),
            )
            if rank
        )
        print(f"    ({arms}; {hit.source_kind}:{hit.source_ref})\n")


def cmd_rag_documents(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        return await rag.documents(principal, source_kind=args.source_kind)

    documents = asyncio.run(run())
    if getattr(args, "json", False):
        import dataclasses
        import json

        print(json.dumps([dataclasses.asdict(d) for d in documents], ensure_ascii=False))
        return
    if not documents:
        print("\n  no documents ingested\n")
        return
    print(f"\n  {len(documents)} document(s)\n")
    for document in documents:
        print(
            f"  {document.chunk_count:4} chunks  {document.visibility:22} "
            f"{document.title[:50]}"
        )
        print(f"                  {document.id}  {document.source_kind}:{document.source_ref}")
    print()


def cmd_rag_delete(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        return await rag.delete_document(principal, args.document_id)

    removed = asyncio.run(run())
    if removed is not None:
        print(f"\n  ✓ deleted {args.document_id} ({removed} chunk(s))\n")
        return
    print(
        f"\n  ✗ {args.acting_as} cannot delete document {args.document_id}: it "
        "does not exist, or it is not theirs, a project of theirs, or (for an "
        "owner or admin) a shared one; nothing was removed\n",
        file=sys.stderr,
    )
    raise SystemExit(1)


def cmd_rag_forget(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        return await rag.forget(
            principal,
            source_kind=args.source_kind or "gdrive",
            source_ref=args.source_ref,
        )

    removed = asyncio.run(run())
    if removed:
        print(f"\n  ✓ removed {removed} chunk(s)\n")
        return
    print(
        f"\n  ✗ {args.acting_as} has no ingested document "
        f"{args.source_ref}; nothing was removed\n",
        file=sys.stderr,
    )
    raise SystemExit(1)


def cmd_rag_share(args: argparse.Namespace) -> None:
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        if args.revoke:
            return "revoke", await rag.unshare(
                principal, args.document_id, args.user_id
            )
        return "share", await rag.share(principal, args.document_id, args.user_id)

    action, ok = asyncio.run(run())
    if ok:
        verb = "revoked" if action == "revoke" else "shared"
        print(f"\n  ✓ {args.document_id} {verb} ({args.user_id})\n")
        return
    print(
        f"\n  ✗ {args.acting_as} does not own document {args.document_id}, "
        "or there was no active grant to withdraw\n",
        file=sys.stderr,
    )
    raise SystemExit(1)


def cmd_rag_remember_file(args: argparse.Namespace) -> None:
    """Register a file from the inbound registry into the RAG corpus.

    Downloads the bytes from Supabase Storage, extracts text (PDF/DOCX
    included via lazy-deps), ingests as ``source_kind='file'`` with
    ``source_ref=<asset_id>``, and stamps ``document_id`` on the
    ``file_assets`` row so the link from ``/memory`` resolves.
    """
    rag, principals = _stores(args)
    project = _project_for(args)

    async def run():
        principal = await _principal(principals, args.acting_as)
        await rag.initialize()

        from hermes_cli.file_registry import default_registry
        from hermes_cli.filestore import SupabaseStorage

        storage = SupabaseStorage.from_env()
        registry = default_registry(getattr(args, "mode", None))

        asset = await registry.get(principal, args.asset_id)
        if asset is None:
            raise SystemExit(
                f"No file asset {args.asset_id} visible to {args.acting_as}."
            )
        if asset.remembered and not args.force:
            if project is not None:
                _link_file_to_project(project, asset, principal)
            print(
                f"\n  already remembered (document {asset.document_id}); "
                "use --force to re-ingest.\n"
            )
            return None

        data = await storage.download(asset.storage_path)
        text, skip_reason = extract_text_from_bytes(
            asset.filename, data, asset.content_type
        )
        if skip_reason:
            raise SystemExit(
                f"Cannot extract text from {asset.filename}: {skip_reason}"
            )

        result = await rag.ingest(
            principal,
            source_kind="file",
            source_ref=str(asset.id),
            title=asset.filename,
            text=text,
            project=project,
        )
        if project is not None and result.project_id != project.id:
            _link_file_to_project(project, asset, principal)
        if result.document_id is None and result.skipped:
            # The content hash matched — the document is already current.
            # Look up the existing document_id so we can stamp it.
            existing = await rag.ingested_state(principal, "file")
            doc_id = existing.get(str(asset.id))
            if doc_id is None:
                print(
                    f"\n  = {asset.filename} unchanged (already ingested), "
                    "but no document_id found to stamp.\n"
                )
                return None
            result_doc_id = doc_id
        else:
            result_doc_id = result.document_id

        await registry.mark_remembered(
            principal,
            str(asset.id),
            document_id=str(result_doc_id),
            remembered_by=args.remembered_by,
        )
        return result_doc_id, result.chunks, result.skipped

    outcome = asyncio.run(run())
    if outcome is None:
        return
    doc_id, chunks, skipped = outcome
    status = "unchanged" if skipped else "ingested"
    print(
        f"\n  \u2713 {status}: document {doc_id} "
        f"({chunks} chunks) — remembered by {args.remembered_by}\n"
    )


def _link_file_to_project(project, asset, principal) -> None:
    """A personal document read in a project stays personal and is linked."""
    from hermes_cli import projects_db
    from hermes_cli.profiles import get_active_profile_name

    with projects_db.connect_closing() as conn:
        projects_db.add_project_link(
            conn,
            project_id=project.id,
            kind="file",
            profile=get_active_profile_name() or "default",
            ref=str(asset.storage_path),
            label=asset.filename,
            added_by=principal.user_id,
        )
    print(f"\n  linked to project {project.name} (kept in personal memory)")


def cmd_rag_backfill_files(args: argparse.Namespace) -> None:
    """Register pre-existing bucket objects that predate the registry.

    Walks the ``agent-home-media`` bucket for objects under the user's
    prefix, and inserts a ``file_assets`` row for each one not already
    recorded. Idempotent on ``storage_path`` — re-running never invents
    a second arrival.
    """
    rag, principals = _stores(args)

    async def run():
        principal = await _principal(principals, args.acting_as)

        from hermes_cli.file_registry import (
            FILE_ASSETS_TABLE,
            MAX_REGISTER_BYTES,
            default_registry,
        )
        from hermes_cli.filestore import SupabaseStorage

        storage = SupabaseStorage.from_env()
        registry = default_registry(getattr(args, "mode", None))
        await registry.initialize()

        prefix = args.prefix or f"{principal.user_id}/"
        objects = await storage.list_objects(prefix=prefix)
        if not objects:
            print(f"\n  no objects found under {prefix}\n")
            return 0, 0, []

        conn = await registry._connect()
        try:
            seen = 0
            written = 0
            skipped: list[str] = []
            for obj in objects:
                seen += 1
                name = str(obj.get("name") or "")
                if not name:
                    continue
                # Idempotent on storage_path — not on hash (see handoff §4).
                exists = await conn.fetchval(
                    f"SELECT 1 FROM {FILE_ASSETS_TABLE} "
                    f"WHERE storage_path = $1 LIMIT 1",
                    name,
                )
                if exists:
                    continue

                meta = obj.get("metadata") or {}
                byte_size = int(meta.get("size") or 0)
                created = obj.get("created_at")

                if byte_size and byte_size > MAX_REGISTER_BYTES:
                    skipped.append(f"{name} ({byte_size} bytes over limit)")
                    continue

                if args.dry_run:
                    print(f"  would register  {name[:70]}")
                    written += 1
                    continue

                # Download to compute the hash; the list API doesn't give one.
                try:
                    data = await storage.download(name)
                except Exception as exc:
                    skipped.append(f"{name}: download failed ({exc})")
                    continue
                import hashlib

                digest = hashlib.sha256(data).hexdigest()
                filename = name.rsplit("/", 1)[-1] if "/" in name else name

                await conn.execute(
                    f"""INSERT INTO {FILE_ASSETS_TABLE} (
                            owner_user_id, visibility, surface, account_id,
                            conversation, sender_id, sender_name, message_id,
                            received_at, filename, content_type, byte_size,
                            sha256, storage_bucket, storage_path)
                        VALUES (
                            $1, $2, 'agent_home', $3, NULL, $4, $5, NULL,
                            COALESCE($6, NOW()), $7, $8, $9, $10, $11, $12)""",
                    principal.user_id,
                    principal.private_visibility,
                    principal.user_id,
                    principal.user_id,
                    principal.display or principal.user_id,
                    created,
                    filename,
                    str(obj.get("mimetype") or "application/octet-stream"),
                    byte_size or len(data),
                    digest,
                    storage.bucket,
                    name,
                )
                written += 1
                print(f"  registered     {name[:70]}")
        finally:
            await conn.close()
        return seen, written, skipped

    seen, written, skipped = asyncio.run(run())
    print(f"\n  objects seen   {seen}")
    print(f"  registered      {written}")
    if skipped:
        print(f"  skipped         {len(skipped)}")
        for reason in skipped[:10]:
            print(f"    - {reason}")
    print()


def cmd_rag_folders(args: argparse.Namespace) -> None:
    """``hermes memory rag folders <list|link|unlink|sync>`` (FG-40)."""
    from hermes_cli import folder_links

    rag, principals = _stores(args)
    action = getattr(args, "folders_command", None) or "list"

    async def run():
        principal = await _principal(principals, args.acting_as)
        await rag.initialize()
        if action == "list":
            return await folder_links.list_links(rag, principal, every_owner=args.all)
        if action == "link":
            kind, source = next(
                (k, v) for k, v in (
                    ("network", args.network), ("box", args.box), ("browser", args.browser),
                    ("drive", args.drive), ("onedrive", args.onedrive)
                ) if v
            )
            return [await folder_links.create_link(
                rag, principal, source_kind=kind, source_id=source,
                project_ref=args.project, skip_patterns=args.skip or (),
                interval_hours=args.interval_hours,
            )]
        if action == "unlink":
            return [await folder_links.unlink(rag, principal, args.link_id)]
        if args.due:
            return await folder_links.sync_due(rag, principals, limit=args.limit)
        if not args.link_ids:
            raise SystemExit("Name a link id, or pass --due.")
        done = []
        for link_id in args.link_ids:
            link = await folder_links.get_link(rag, principal, link_id)
            owner = await _principal(principals, link.owner_user_id)
            done.append((link, await folder_links.sync_link(rag, owner, link, limit=args.limit)))
        return done

    try:
        out = asyncio.run(run())
    except folder_links.FolderLinkError as exc:
        raise SystemExit(str(exc)) from exc
    print()
    if action in ("list", "link", "unlink"):
        if not out:
            print("  No folder links.")
        for link in out:
            target = f"project {link.project_id}" if link.project_id else "own memory"
            verb = {"link": "linked", "unlink": "unlinked"}.get(action, "")
            print(f"  {link.id}  {link.source_kind:<8} {link.label}  →  {target}  {verb}".rstrip())
            if action == "list" and link.last_result:
                print(f"      last pass {link.last_run_at:%Y-%m-%d %H:%M}: {_folder_result(link.last_result)}")
    else:
        if not out:
            print("  No folder link was due.")
        for link, result in out:
            print(f"  {link.label}: {_folder_result(result)}")
    print()


def _folder_result(result: dict) -> str:
    if result.get("error"):
        return result["error"]
    counts = ", ".join(
        f"{result.get(k, 0)} {k}"
        for k in ("added", "changed", "unchanged", "removed", "restored", "skipped")
        if result.get(k)
    ) or "nothing to do"
    failures = len(result.get("failures") or [])
    tail = "" if result.get("complete") else " (more next pass)"
    return counts + (f", {failures} failed" if failures else "") + tail


def cmd_memory_rag(args: argparse.Namespace) -> None:
    """Dispatch ``hermes memory rag <ingest-drive|search|documents|...>``."""
    action = getattr(args, "rag_command", None)
    handlers = {
        "ingest-drive": cmd_rag_ingest_drive,
        "ingest-files": cmd_rag_ingest_files,
        "search": cmd_rag_search,
        "documents": cmd_rag_documents,
        "forget": cmd_rag_forget,
        "delete": cmd_rag_delete,
        "share": cmd_rag_share,
        "remember-file": cmd_rag_remember_file,
        "backfill-files": cmd_rag_backfill_files,
        "folders": cmd_rag_folders,
    }
    handler = handlers.get(action or "")
    if handler is None:
        print(
            "Usage: hermes memory rag "
            "<ingest-drive|ingest-files|search|documents|forget|delete|share"
            "|remember-file|backfill-files|folders>",
            file=sys.stderr,
        )
        raise SystemExit(2)
    try:
        handler(args)
    except SystemExit:
        raise
    except DriveError as exc:
        print(f"\n  ✗ {exc}\n", file=sys.stderr)
        raise SystemExit(1) from exc
    except Exception as exc:
        print(f"\n  ✗ {exc}\n", file=sys.stderr)
        raise SystemExit(1) from exc


def register_rag_subparser(memory_sub: argparse._SubParsersAction) -> None:
    """Attach ``rag`` under an existing ``hermes memory`` subparser."""
    parser = memory_sub.add_parser(
        "rag",
        help="Ingest and search documents in the layer-4 vector store",
        description=(
            "Documents are ingested per person and stay private to that person "
            "unless shared. Retrieval is hybrid (meaning + exact text) and "
            "every passage carries the document and section it came from."
        ),
    )
    parser.add_argument(
        "--mode",
        choices=["dev", "prod"],
        default=None,
        help="Datastore mode to act on (default: the configured mode)",
    )
    parser.add_argument(
        "--as",
        dest="acting_as",
        required=True,
        help="Principal user_id to act as (its role is read from the database)",
    )
    actions = parser.add_subparsers(dest="rag_command")

    ingest = actions.add_parser(
        "ingest-drive",
        help="Ingest Google Drive documents, newest first",
        description=(
            "Walks all of Drive for each connected account (including 'Shared "
            "with me'), newest modification first, and ingests up to --limit "
            "documents. Unchanged documents cost nothing, so re-running is "
            "cheap and a interrupted run resumes."
        ),
    )
    ingest.add_argument(
        "--account",
        action="append",
        help="Google account to ingest (repeatable; default: all connected)",
    )
    ingest.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Max documents to ingest or confirm per account (default 50)",
    )
    ingest.add_argument(
        "--credentials-dir",
        default=None,
        help="Override the Google credential directory",
    )
    ingest.add_argument(
        "--verbose",
        action="store_true",
        help="Print each file and what happened to it",
    )

    ingest_local = actions.add_parser(
        "ingest-files",
        help="Ingest local text files or directories of them",
        description=(
            "Ingests text documents from disk — including anything uploaded to "
            "this machine through the dashboard's Files page. The file's "
            "absolute path is its identity, so re-running updates a document "
            "in place, and an unchanged file costs nothing."
        ),
    )
    ingest_local.add_argument(
        "paths",
        nargs="+",
        help=(
            "Files, or directories to walk for .md/.txt/.rst/.csv documents; "
            "'-' reads a tar of them from stdin (how the agent's terminal "
            "hands them over)"
        ),
    )
    ingest_local.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not descend into subdirectories",
    )
    ingest_local.add_argument(
        "--source-kind",
        default="local",
        help="Corpus label these documents belong to (default: local)",
    )
    ingest_local.add_argument(
        "--verbose",
        action="store_true",
        help="Print each file and what happened to it",
    )
    _add_project_args(ingest_local)

    search = actions.add_parser("search", help="Search ingested documents")
    search.add_argument("query")
    search.add_argument("--top-k", type=int, default=5)
    search.add_argument("--source-kind", default=None)

    documents = actions.add_parser(
        "documents", help="List the documents you can read"
    )
    documents.add_argument("--source-kind", default=None)
    documents.add_argument("--json", action="store_true", help="Print JSON")

    delete = actions.add_parser(
        "delete",
        help="Delete one document (by id) and its chunks",
        description=(
            "Deletes a document you own, one filed under a project you "
            "created, or (owner/admin) a shared one. Another person's "
            "private document is never deleted."
        ),
    )
    delete.add_argument("document_id", help="UUID from 'hermes memory rag documents'")

    forget = actions.add_parser(
        "forget", help="Delete one ingested document and its chunks"
    )
    forget.add_argument("source_ref", help="Drive file id (or other source ref)")
    forget.add_argument("--source-kind", default="gdrive")

    share = actions.add_parser(
        "share", help="Grant (or revoke) one user's access to one document"
    )
    share.add_argument("document_id", help="UUID from 'hermes rag documents'")
    share.add_argument("user_id")
    share.add_argument("--revoke", action="store_true")

    remember = actions.add_parser(
        "remember-file",
        help="Ingest a registered file into the RAG corpus",
        description=(
            "Downloads a file from the inbound registry, extracts text "
            "(PDF/DOCX included), ingests it as a RAG document with "
            "source_kind='file', and stamps the file_assets row so "
            "the /memory link resolves to the file."
        ),
    )
    remember.add_argument(
        "asset_id",
        help="file_assets UUID (from the /files page or 'hermes files')",
    )
    remember.add_argument(
        "--remembered-by",
        default="user",
        help="Who decided this file matters (default: user; triage "
             "skills pass their own name)",
    )
    remember.add_argument(
        "--force",
        action="store_true",
        help="Re-ingest even if the file is already remembered",
    )
    _add_project_args(remember)

    folders = actions.add_parser(
        "folders",
        help="Folders kept in memory, for a project or your own memory (FG-40)",
        description=(
            "Link a network (VPN), browser (Folder Bridge local copy) or box "
            "folder to a project or to your "
            "own memory. Each pass adds new and changed files as documents and "
            "marks removed files instead of deleting them."
        ),
    )
    folder_actions = folders.add_subparsers(dest="folders_command")
    folders_list = folder_actions.add_parser("list", help="Your folder links")
    folders_list.add_argument(
        "--all", action="store_true", help="Every person's links (owner/admin only)"
    )
    folders_link = folder_actions.add_parser("link", help="Link a folder")
    source = folders_link.add_mutually_exclusive_group(required=True)
    source.add_argument("--network", help="Network folder id (net-<slug>)")
    source.add_argument(
        "--drive", help="Google Drive folder: <account>:<folder id or folder link>"
    )
    source.add_argument(
        "--onedrive",
        help="OneDrive/SharePoint folder (admins): sharing link or drives/<drive>/items/<item>",
    )
    source.add_argument("--box", help="Folder on this box (in your workspace or the project's folders)")
    source.add_argument(
        "--browser", help="Folder Bridge folder id (f…) with Local copy on"
    )
    folders_link.add_argument(
        "--project", default=None, help="Project id or slug (default: your own memory)"
    )
    folders_link.add_argument(
        "--skip", action="append", help="Pattern to skip, e.g. '*.tmp' or 'Archive/' (repeatable)"
    )
    folders_link.add_argument(
        "--interval-hours", type=int, default=24,
        help="Box folders: hours between passes (default 24)",
    )
    folders_unlink = folder_actions.add_parser(
        "unlink", help="Stop syncing a folder (its documents stay)"
    )
    folders_unlink.add_argument("link_id")
    folders_sync = folder_actions.add_parser("sync", help="Run a pass now")
    folders_sync.add_argument("link_ids", nargs="*")
    folders_sync.add_argument("--due", action="store_true", help="Every link that is due")
    folders_sync.add_argument(
        "--limit", type=int, default=200, help="Max files read per link (default 200)"
    )

    backfill = actions.add_parser(
        "backfill-files",
        help="Register pre-existing bucket objects in the file registry",
        description=(
            "Walks the Supabase bucket for objects that predate the "
            "registry and inserts a file_assets row for each one not "
            "already recorded. Idempotent on storage_path."
        ),
    )
    backfill.add_argument(
        "--prefix",
        default=None,
        help="Bucket prefix to scan (default: <user_id>/)",
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="List what would be registered without writing",
    )
