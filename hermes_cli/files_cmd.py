"""``hermes files publish`` / ``get``: the person's Files page (/files).

Uploads the bytes to Storage and registers a ``file_assets`` row through
:func:`hermes_cli.file_registry.store_and_register` (the gateway keeps the
Storage key), then re-downloads the object to prove it landed intact. From the
agent's terminal the file arrives on stdin (``-``, the hermes-tools shim reads
the path the agent names) and the owner is the chat's requester from the
principal ticket, never a caller-chosen ``--as``.

``get`` is the way back: the bytes of one file the person can see (an inbox
attachment, an upload, a file shared with them), checked against the
registry's sha256. From the terminal the shim writes them to the agent's
``--out`` path, so a WhatsApp photo can be handed to ``vision_analyze``
without the agent ever holding a Storage key.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import mimetypes
import re
import sys
from pathlib import Path, PurePath
from typing import Any

SURFACE = "agent_home"
_NAME = re.compile(r"[^/\\\x00-\x1f]{1,200}")
_NO_TICKET = (
    "refused: `hermes files` from the agent's terminal acts only as the person "
    "in this chat, and this call has no valid principal ticket (missing, "
    "forged or expired)."
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def links(asset_id: str, filename: str, content_type: str) -> dict[str, str]:
    """Relative agent-home links to give the user: an HTML page opens in the
    isolated viewer; every file can be downloaded."""
    out = {"download_url": f"/api/files/{asset_id}/content?download=1"}
    if content_type.split(";")[0].strip().lower() in ("text/html", "application/xhtml+xml") or (
        filename.lower().endswith((".html", ".htm")) and content_type in ("", "application/octet-stream")
    ):
        out["open_url"] = f"/view/{asset_id}"
    return out


def filename_for(name: str) -> str:
    """A file name to register: one path segment, no control characters."""
    name = (name or "").strip()
    if not _NAME.fullmatch(name) or name in (".", ".."):
        raise ValueError(f"not a file name: {name!r}")
    return name


async def publish(
    principal: Any,
    data: bytes,
    *,
    filename: str,
    content_type: str | None = None,
    conversation: str | None = None,
    registry: Any,
    storage: Any,
) -> dict[str, Any]:
    """Store, register and verify one file; returns what to tell the person."""
    from hermes_cli.file_registry import MAX_REGISTER_BYTES, store_and_register

    filename = filename_for(filename)
    if not data:
        raise ValueError(f"{filename} is empty")
    if len(data) > MAX_REGISTER_BYTES:
        raise ValueError(f"{filename} is {len(data)} bytes; the registry cap is {MAX_REGISTER_BYTES}")
    content_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    asset = await store_and_register(
        principal,
        data,
        surface=SURFACE,
        filename=filename,
        content_type=content_type,
        conversation=conversation,
        sender_id=principal.user_id,
        sender_name="hermes",
        registry=registry,
        storage=storage,
    )
    if asset is None:
        raise RuntimeError("upload/registration failed (see agent log for the warning)")
    echoed = await storage.download(asset.storage_path)
    return {
        "asset_id": asset.id,
        "filename": asset.filename,
        "bytes": asset.byte_size,
        "sha256": asset.sha256,
        "storage_path": asset.storage_path,
        "verified": sha256(echoed) == asset.sha256 == sha256(data),
        **links(asset.id, asset.filename, content_type),
    }


async def fetch(principal: Any, asset_id: str, *, registry: Any, storage: Any) -> tuple[Any, bytes]:
    """``(asset, bytes)`` of one file *principal* can see.

    Invisible and absent are the same ``LookupError``, as on /files."""
    import dataclasses

    asset = await registry.get(principal, asset_id)
    if asset is None:
        raise LookupError(f"No file {asset_id} visible to {principal.user_id}.")
    if asset.storage_bucket and asset.storage_bucket != storage.bucket:
        storage = dataclasses.replace(storage, bucket=asset.storage_bucket)
    data = await storage.download(asset.storage_path)
    if asset.sha256 and sha256(data) != asset.sha256:
        raise RuntimeError(f"{asset.filename} does not match its registered sha256")
    return asset, data


async def _context(acting_as: str, mode: str | None, *, agent: bool):
    from hermes_cli.access import PrincipalStore
    from hermes_cli.config import load_config
    from hermes_cli.datastore import get_store
    from hermes_cli.file_registry import default_registry
    from hermes_cli.filestore import SupabaseStorage

    config = load_config() or {}
    resolved = "dev" if mode == "dev" else "prod" if mode == "prod" else None
    app_store = get_store("supabase-app", resolved, config=config)
    principal = await PrincipalStore(app_store).get(acting_as)
    if principal is None or (agent and not principal.active):
        raise SystemExit(f"No principal {acting_as!r}. Run 'hermes member list'.")
    registry = default_registry(mode)
    await registry.initialize()
    return principal, registry, SupabaseStorage.from_env()


def acting_user(acting_as: str) -> tuple[str, bool]:
    """``(user, from_agent)``; an agent call must be the ticket's person."""
    from hermes_cli import principal_ticket

    try:
        requester = principal_ticket.agent_requester()
    except principal_ticket.NoTicket:
        raise SystemExit(_NO_TICKET) from None
    if requester is not None and requester != acting_as:
        raise SystemExit("refused: --as does not match the requester's principal ticket.")
    return acting_as, requester is not None


def cmd_files_publish(args: argparse.Namespace) -> None:
    user, agent = acting_user(args.acting_as)
    if args.path == "-":
        if not args.name:
            raise SystemExit("publish from stdin ('-') needs --name")
        data = sys.stdin.buffer.read()
    else:
        data = Path(args.path).read_bytes()
    name = args.name or PurePath(args.path).name

    async def run():
        principal, registry, storage = await _context(user, args.mode, agent=agent)
        return await publish(
            principal,
            data,
            filename=name,
            content_type=args.content_type,
            conversation=args.conversation,
            registry=registry,
            storage=storage,
        )

    try:
        result = asyncio.run(run())
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(f"files publish: {exc}") from None
    print(json.dumps(result, ensure_ascii=False))
    if not result["verified"]:
        raise SystemExit(1)


def cmd_files_get(args: argparse.Namespace) -> None:
    user, agent = acting_user(args.acting_as)
    out = args.out or "-"
    if out == "-" and sys.stdout.isatty():
        raise SystemExit("files get writes the file's bytes: give --out PATH")

    async def run():
        principal, registry, storage = await _context(user, args.mode, agent=agent)
        return await fetch(principal, args.asset_id, registry=registry, storage=storage)

    try:
        asset, data = asyncio.run(run())
    except LookupError as exc:
        raise SystemExit(str(exc)) from None
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(f"files get: {exc}") from None
    if out == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    else:
        Path(out).write_bytes(data)
    print(
        json.dumps(
            {
                "asset_id": asset.id,
                "filename": asset.filename,
                "content_type": asset.content_type,
                "bytes": len(data),
                "verified": True,
            },
            ensure_ascii=False,
        ),
        file=sys.stderr,
    )


def register_files_subparser(subparsers: argparse._SubParsersAction) -> None:
    """Register ``hermes files`` and its actions."""
    parser = subparsers.add_parser(
        "files",
        help="Publish a file to, or get one from, a person's Files page (Storage + file_assets)",
    )
    parser.add_argument("--mode", choices=["dev", "prod"], default=None)
    parser.add_argument(
        "--as",
        dest="acting_as",
        required=True,
        help="Principal user_id who owns the file (from chat: the requester)",
    )
    sub = parser.add_subparsers(dest="files_command", required=True)
    publish_p = sub.add_parser(
        "publish",
        help="Upload one file, register it on /files and verify its sha256",
    )
    publish_p.add_argument("path", help="The file, or '-' to read it from stdin")
    publish_p.add_argument("--name", help="File name to register (default: the path's name)")
    publish_p.add_argument("--content-type")
    publish_p.add_argument(
        "--conversation", help="Label shown on /files (e.g. 'invoices/2026-09 summary')"
    )
    publish_p.set_defaults(func=cmd_files_publish)
    get_p = sub.add_parser(
        "get",
        help="Download one file the person can see (inbox attachment, upload) and verify its sha256",
    )
    get_p.add_argument("asset_id", help="File id from `hermes incomings show` or /files")
    get_p.add_argument("--out", help="Where to write the bytes ('-' or absent: stdout)")
    get_p.set_defaults(func=cmd_files_get)
