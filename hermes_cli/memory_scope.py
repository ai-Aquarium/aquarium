"""``hermes memory scope``: file existing memories under a project (FG-39).

Nothing is re-tagged by migration. ``backfill`` tags the memories written in
one project's sessions (its runs and project chats), only when asked and only
for that project; without ``--apply`` it prints what would change.
"""

from __future__ import annotations

import argparse
import asyncio


def cmd_memory_scope(args: argparse.Namespace) -> None:
    if getattr(args, "scope_command", None) != "backfill":
        raise SystemExit("Usage: hermes memory scope backfill --project <slug> [--apply]")

    from hermes_cli.config import load_config
    from hermes_cli.datastore import get_store
    from hermes_cli.project_memory import project_session_ids, resolve_project
    from plugins.memory.supabase_pgvector.store import PgvectorMemoryStore

    project = resolve_project(args.project)
    if project is None:
        raise SystemExit(f"No project '{args.project}'.")
    sessions = project_session_ids(project.id)
    mode = getattr(args, "mode", None)
    app_store = get_store("supabase-app", mode) if mode else get_store("supabase-app")
    store = PgvectorMemoryStore(app_store, config=load_config())
    counts = asyncio.run(store.backfill_project(project, sessions, apply=args.apply))
    verb = "filed" if args.apply else "would file"
    print(
        f"\n  {project.name}: {len(sessions)} sessions; {verb} {counts['memories']} "
        f"memories under the project ({counts['private']} of them private, which "
        "the project's creator and the admins will then read)."
    )
    if not args.apply and counts["memories"]:
        print("  Re-run with --apply to make the change.")
    print()


def register_scope_subparser(memory_sub: argparse._SubParsersAction) -> None:
    parser = memory_sub.add_parser(
        "scope", help="File existing memories under a project"
    )
    parser.add_argument("--mode", choices=["dev", "prod"], default=None)
    actions = parser.add_subparsers(dest="scope_command")
    backfill = actions.add_parser(
        "backfill",
        help="Tag the memories of one project's sessions (dry run unless --apply)",
    )
    backfill.add_argument("--project", required=True, help="Project id or slug")
    backfill.add_argument(
        "--apply", action="store_true", help="Make the change (default: dry run)"
    )
