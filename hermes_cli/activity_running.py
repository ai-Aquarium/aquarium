"""What is running right now — the feed behind agent-home's activity bar.

``GET /api/activity/running`` (wired in ``web_server``) returns one compact
row per live item: agent-home chat turns, project runs, kanban cards (in a
project or not), cron jobs, triage turns and folder syncs. ``running`` is
anything working right now; ``waiting`` is unfinished project work that
continues later (a run with nothing at work, a card blocked or in review).
A run whose card is listed as running is not listed again. Each source is
read by *status* (never by walking every project) and scoped exactly like
the page the row links to:

* chats — the caller's chat scope (``_chat_scope_for``: the owner sees all,
  everyone else only the conversations they own);
* project runs and cards — ``projects_api._can_read`` on the project, and the
  board's principal card filter (a private card is its owner's alone);
* cron jobs — owner/admin see every job; anyone else only a job driving a
  project they can read;
* cards outside any project — the board's principal card filter;
* triage turns and folder syncs — their owner, and the owner/admin.

``GET /api/activity/scheduled`` counts what waits on time with the same
helpers (``scheduled_summary``).

Gateway channel chats (Telegram etc.) are not listed: the only signal is the
sessions ``last_active < 300s`` heuristic, which says "recently active", not
"running", and long-lived channel sessions would show a misleading run time.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlencode, quote

logger = logging.getLogger(__name__)

#: Upper bound on rows returned; the bar is one scrolling row.
MAX_ITEMS = 50
_PER_SOURCE_LIMIT = 200


def _item(
    kind: str,
    item_id: str,
    name: str,
    started_at: Optional[float],
    href: Optional[str],
    profile: Optional[str],
    status: str,
    owner: Optional[str] = None,
    count: Optional[int] = None,
) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if owner:
        extra["owner_user_id"] = owner
    if count is not None and count >= 1:
        extra["count"] = int(count)
    return {
        **extra,
        "kind": kind,
        "id": item_id,
        "name": (name or "").strip()[:120] or kind,
        "started_at": float(started_at) if started_at else None,
        "href": href,
        "profile": profile or None,
        "status": status,
    }


def _chat_href(session_id: str, profile: Optional[str]) -> str:
    params = {"session": session_id}
    if profile and profile != "default":
        params["profile"] = profile
    return "/chat?" + urlencode(params)


def _compression_lineage(db, session_id: str) -> list[str]:
    """``session_id`` and the sessions it continues after compression, newest
    first: a project links a chat by the id it started with."""
    lineage = [session_id]
    get = getattr(db, "get_session", None)
    if get is None:
        return lineage
    current = session_id
    for _ in range(50):
        parent = (get(current) or {}).get("parent_session_id")
        if not parent or parent in lineage:
            break
        if (get(parent) or {}).get("end_reason") != "compression":
            break
        lineage.append(parent)
        current = parent
    return lineage


def _project_chat_projects(refs: Iterable[str]) -> dict[str, dict[str, Any]]:
    """``{conversation id: {id, slug, name, owner_user_id}}`` for conversations
    among *refs* that are an active project's chat."""
    from hermes_cli import projects_db
    from hermes_cli.projects_chat_api import CHAT_LABEL, GROUP_LABEL

    refs = list(dict.fromkeys(refs))
    if not refs:
        return {}
    marks = ",".join("?" * len(refs))
    with projects_db.connect_closing() as conn:
        rows = conn.execute(
            "SELECT l.ref, p.id, p.slug, p.name, p.owner_user_id FROM project_links l "
            "JOIN projects p ON p.id = l.project_id "
            f"WHERE l.kind = 'conversation' AND l.label IN (?, ?) AND p.archived = 0 "
            f"AND l.ref IN ({marks})",
            (CHAT_LABEL, GROUP_LABEL, *refs),
        ).fetchall()
    return {
        r[0]: {"id": r[1], "slug": r[2], "name": r[3], "owner_user_id": r[4]}
        for r in rows
    }


def _project_chat_slugs(refs: Iterable[str]) -> dict[str, str]:
    """``{conversation id: project slug}`` for the conversations among *refs*
    that are a project's chat. Those live on the project page, not ``/chat``."""
    return {ref: info["slug"] for ref, info in _project_chat_projects(refs).items()}


def _project_href(slug: str, *rest: Any) -> str:
    return "/" + "/".join(
        ["projects", quote(slug, safe="")] + [quote(str(p), safe="") for p in rest]
    )


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


def chat_items(
    runs: Iterable[dict],
    scope: Optional[str],
    open_db: Callable[[Optional[str]], Any],
    owners: Optional[set] = None,
) -> list[dict]:
    """Live agent-home turns the caller may see.

    *runs* are snapshots of in-flight ``_CHAT_RUNS`` entries
    (``run_id``/``session_id``/``profile``/``started_at``); *scope* is the
    caller's chat scope (``None`` = every conversation); ``owners`` narrows
    it to conversations those people own. Rows carry their owner.
    """
    by_profile: dict[Optional[str], list[dict]] = {}
    for run in runs:
        by_profile.setdefault(run.get("profile") or None, []).append(run)
    out: list[dict] = []
    for profile, group in by_profile.items():
        try:
            db = open_db(profile)
        except Exception:
            logger.debug("activity: session DB for %s unavailable", profile, exc_info=True)
            continue
        visible: list[tuple] = []
        try:
            seen: set[str] = set()
            for run in group:
                sid = run["session_id"]
                if sid in seen:
                    continue
                seen.add(sid)
                owner = db.session_owner_user_id(sid)
                if scope is not None and owner != scope:
                    continue
                if owners is not None and owner not in owners:
                    continue
                title = db.get_session_title(sid) or "Chat"
                visible.append((sid, title, run, owner, _compression_lineage(db, sid)))
        finally:
            try:
                db.close()
            except Exception:
                pass
        try:
            projects = _project_chat_projects(r for v in visible for r in v[4])
        except Exception:
            logger.debug("activity: project chat links unavailable", exc_info=True)
            projects = {}
        for sid, title, run, owner, lineage in visible:
            proj = next((projects[r] for r in lineage if r in projects), None)
            if proj is not None:
                out.append(
                    _item(
                        "project",
                        proj["id"],
                        proj["name"],
                        run.get("started_at"),
                        _project_href(proj["slug"]),
                        profile,
                        "running",
                        owner or proj.get("owner_user_id"),
                        count=1,
                    )
                )
            else:
                out.append(
                    _item(
                        "chat",
                        sid,
                        title,
                        run.get("started_at"),
                        _chat_href(sid, profile),
                        profile,
                        "running",
                        owner,
                    )
                )
    return merge_items(out)


# ---------------------------------------------------------------------------
# Projects: runs + running cards
# ---------------------------------------------------------------------------


#: Card statuses that mean the card is about to run (the dispatcher or the
#: specifier picks it up next), so its run is still at work.
_STARTING = ("running", "ready", "triage")
#: Project card statuses that continue later, on someone's say-so.
_HELD = ("blocked", "review")


def _board_cards(principal, statuses: tuple[str, ...], project_only: bool) -> list[dict]:
    """Cards in ``statuses`` on every board, principal-filtered like
    ``kanban_db.list_tasks`` (one indexed status query per board)."""
    from hermes_cli import kanban_db

    try:
        boards = [b.get("slug") or kanban_db.DEFAULT_BOARD for b in kanban_db.list_boards(include_archived=False)]
    except Exception:
        logger.debug("activity: board discovery failed", exc_info=True)
        boards = [kanban_db.DEFAULT_BOARD]
    marks = ",".join("?" for _ in statuses)
    sql = (
        "SELECT t.id, t.title, t.project_id, t.assignee, t.status, t.owner_user_id, "
        "COALESCE((SELECT MAX(r.started_at) FROM task_runs r "
        "          WHERE r.task_id = t.id AND r.status = 'running'), "
        "         t.started_at, t.created_at) AS started_at "
        f"FROM tasks t WHERE t.status IN ({marks})"
    )
    params: list[Any] = list(statuses)
    if project_only:
        sql += " AND t.project_id IS NOT NULL"
    if principal is not None and not getattr(principal, "is_owner", False):
        sql += " AND (t.visibility = 'shared' OR t.visibility = ?)"
        params.append(principal.private_visibility)
    sql += f" ORDER BY started_at DESC LIMIT {_PER_SOURCE_LIMIT}"
    out: list[dict] = []
    for board in boards:
        try:
            with kanban_db.connect_closing(board=board) as bconn:
                for row in bconn.execute(sql, params).fetchall():
                    card = dict(row)
                    card["board"] = board
                    out.append(card)
        except Exception:
            logger.debug("activity: board %s unreadable", board, exc_info=True)
    return out


def _running_cards(principal) -> list[dict]:
    """Running cards on every board, in a project or not."""
    return _board_cards(principal, ("running",), project_only=False)


def _run_state(pconn, project, run: dict) -> tuple[str, set[str], set[str]]:
    """``(status, running card ids, all card ids)`` of an open run.

    ``running`` while a card of the run is at work, or — unless the run is
    held on a person (a blocked card, a review checkpoint) — about to start,
    or before it has cards (being planned). Otherwise it is unfinished with
    nothing at work: ``waiting`` to continue later."""
    from hermes_cli import kanban_db, projects_run

    if run["status"] != "running":
        return run["status"], set(), set()
    try:
        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            cards = projects_run.run_cards_brief(pconn, bconn, run)
            ids = {c["task_id"] for c in cards}
            at_work = {c["task_id"] for c in cards if c["status"] == "running"}
            if at_work:
                return "running", at_work, ids
            if cards and (
                projects_run.run_human_waits(bconn, list(ids))
                or projects_run.checkpoint_wait_info(pconn, project, run, cards)
            ):
                return "waiting", at_work, ids
    except Exception:
        logger.debug("activity: run %s hold check failed", run.get("id"), exc_info=True)
        return "running", set(), set()
    if not cards or any(c["status"] in _STARTING for c in cards):
        return "running", at_work, ids
    return "waiting", at_work, ids


def project_items(principal, enrolled: Iterable[str]) -> list[dict]:
    """Actively running project work (grouped to one ``project`` chip per
    project with a ``count``) and standalone running cards (outside any
    project) the caller can read. Waiting/blocked/in-review items are omitted."""
    from hermes_cli import kanban_db, projects_db
    from hermes_cli.projects_api import _can_read, _member_role_sync

    enrolled_set = set(enrolled)
    cards = _running_cards(principal)
    out: list[dict] = []
    # project_id -> list of (started_at, profile) for each actively running unit
    grouped: dict[str, list[tuple[Optional[float], Optional[str]]]] = {}
    with projects_db.connect_closing() as conn:
        runs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, project_id, run_no, status, started_at, profile "
                "FROM project_runs WHERE status = 'running' "
                f"ORDER BY started_at DESC LIMIT {_PER_SOURCE_LIMIT}"
            ).fetchall()
        ]
        wanted = (
            {r["project_id"] for r in runs}
            | {c["project_id"] for c in cards if c["project_id"]}
        )
        readable: dict[str, Any] = {}
        for pid in wanted:
            project = projects_db.get_project(conn, pid)
            if project is None or project.archived:
                continue
            role = _member_role_sync(conn, project.id, principal.user_id)
            profiles = projects_db.get_project_profiles(conn, project.id)
            if _can_read(project, role, principal, enrolled_set, profiles):
                readable[project.id] = project

        def _own_board(card: dict):
            """The card's readable project, when the card is on its board."""
            project = readable.get(card["project_id"])
            # A card counts only on its project's own board.
            if project is None or (project.board_slug or kanban_db.DEFAULT_BOARD) != card["board"]:
                return None
            return project

        listed = [c for c in cards if not c["project_id"] or _own_board(c) is not None]
        listed_ids = {c["id"] for c in listed}
        for run in runs:
            project = readable.get(run["project_id"])
            if project is None:
                continue
            status, at_work, _ids = _run_state(conn, project, run)
            if status != "running":
                continue
            # Its working card(s) are counted below; do not double-count the run.
            if at_work & listed_ids:
                continue
            grouped.setdefault(project.id, []).append((run["started_at"], run.get("profile")))

    for card in listed:
        project = _own_board(card) if card["project_id"] else None
        if project is not None:
            grouped.setdefault(project.id, []).append((card["started_at"], card.get("assignee")))
        else:
            out.append(
                _item(
                    "card", card["id"], card["title"], card["started_at"],
                    None, card.get("assignee"), "running", card.get("owner_user_id"),
                )
            )

    for pid, entries in grouped.items():
        project = readable[pid]
        starts = [float(s) for s, _p in entries if s]
        earliest = min(starts) if starts else None
        profile = next((p for _s, p in entries if p), None)
        out.append(
            _item(
                "project",
                project.id,
                project.name,
                earliest,
                _project_href(project.slug),
                profile,
                "running",
                project.owner_user_id,
                count=len(entries),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Cron
# ---------------------------------------------------------------------------


def cron_dirs() -> list[tuple[str, Path]]:
    """``(profile, cron_dir)`` for every profile with a running-marker dir.

    A cheap directory scan — ``profiles.list_profiles`` also counts skills
    and probes gateways, far too much for a 15 s poll.
    """
    from hermes_cli import profiles as profiles_mod

    out: list[tuple[str, Path]] = []
    try:
        default_cron = profiles_mod.get_profile_dir("default") / "cron"
        if (default_cron / "running").is_dir():
            out.append(("default", default_cron))
        root = profiles_mod._get_profiles_root()
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if (child / "cron" / "running").is_dir():
                    out.append((child.name, child / "cron"))
    except Exception:
        logger.debug("activity: cron dir scan failed", exc_info=True)
    return out


def readable_cron_projects(
    principal,
    enrolled: Iterable[str],
    job_ids: Iterable[str],
) -> dict[str, Any]:
    """``{cron_job_id: project}`` for the jobs in ``job_ids`` that drive a
    live project the caller can read. A job no readable project points at is
    left out: only instance admins see standalone cron jobs."""
    from hermes_cli import projects_db
    from hermes_cli.projects_api import _can_read, _member_role_sync

    ids = sorted({str(j) for j in job_ids if j})
    if not ids:
        return {}
    enrolled_set = set(enrolled)
    linked: dict[str, Any] = {}
    marks = ",".join("?" for _ in ids)
    with projects_db.connect_closing() as conn:
        rows = conn.execute(
            f"SELECT id FROM projects WHERE archived = 0 AND cron_job_id IN ({marks})",
            ids,
        ).fetchall()
        for row in rows:
            project = projects_db.get_project(conn, row["id"])
            if project is None:
                continue
            role = _member_role_sync(conn, project.id, principal.user_id)
            profiles = projects_db.get_project_profiles(conn, project.id)
            if _can_read(project, role, principal, enrolled_set, profiles):
                linked[project.cron_job_id] = project
    return linked


def cron_items(
    principal,
    enrolled: Iterable[str],
    dirs: Iterable[tuple[str, Path]],
    mine: Optional[str] = None,
    owns_unowned: bool = False,
) -> list[dict]:
    """Running cron jobs the caller may see; ``mine`` also shows that
    person's own standalone jobs (the owner/admin "just me" view).
    ``owns_unowned``: the caller is the install owner, whose a job with no
    ``owner_user_id`` is (it runs as them, like jobs from before FG-38)."""
    from cron.jobs import list_running_jobs
    from hermes_cli.projects_api import _instance_admin

    running: list[tuple[str, dict]] = []
    for profile, cron_dir in dirs:
        live = list_running_jobs(cron_dir)
        # A running marker carries no owner: the job record has it.
        stored = {j.get("id"): j.get("owner_user_id") for j in _read_jobs(cron_dir)} if live else {}
        for job in live:
            owner = job.get("owner_user_id") or stored.get(job["job_id"])
            running.append((profile, {**job, "owner_user_id": owner} if owner else job))
    if not running:
        return []

    admin = _instance_admin(principal)
    linked = readable_cron_projects(
        principal, enrolled, {job["job_id"] for _p, job in running}
    )

    out: list[dict] = []
    for profile, job in running:
        project = linked.get(job["job_id"])
        owner = job.get("owner_user_id") or (project.owner_user_id if project else None)
        if owner is None and owns_unowned:
            owner = mine
        if project is None and not admin and not (mine and owner == mine):
            continue
        out.append(
            _item(
                "cron", f"{profile}:{job['job_id']}", job["name"], job["started_at"],
                _project_href(project.slug) if project is not None else None,
                profile, "running", owner,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Triage turns and folder syncs
# ---------------------------------------------------------------------------


def _visible_to(owner: Optional[str], admin: bool, mine: Optional[str], whose: Optional[set]) -> bool:
    """A person's own row; every row for the owner/admin (narrowed to the
    picked people when ``whose`` is set)."""
    if mine is not None and owner == mine:
        return True
    return admin and (whose is None or owner in whose)


def triage_dirs() -> list[tuple[str, Path]]:
    """``(profile, triage running dir)`` for every profile with one."""
    from hermes_cli import profiles as profiles_mod
    from hermes_cli.triage_agent import RUNNING_DIR

    out: list[tuple[str, Path]] = []
    try:
        default = profiles_mod.get_profile_dir("default") / RUNNING_DIR
        if default.is_dir():
            out.append(("default", default))
        root = profiles_mod._get_profiles_root()
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if (child / RUNNING_DIR).is_dir():
                    out.append((child.name, child / RUNNING_DIR))
    except Exception:
        logger.debug("activity: triage dir scan failed", exc_info=True)
    return out


def triage_items(
    dirs: Iterable[tuple[str, Path]],
    admin: bool,
    mine: Optional[str],
    whose: Optional[set] = None,
) -> list[dict]:
    """Triage turns (email, WhatsApp, calendar, …) running right now."""
    from hermes_cli.triage_agent import list_running_triage

    out: list[dict] = []
    for profile, directory in dirs:
        for turn in list_running_triage(directory):
            owner = turn.get("owner_user_id")
            if not _visible_to(owner, admin, mine, whose):
                continue
            out.append(
                _item(
                    "triage", f"{profile}:{turn['id']}", turn.get("name") or "Triage",
                    turn.get("started_at"), None, profile, "running", owner,
                )
            )
    return out


def sync_items(admin: bool, mine: Optional[str], whose: Optional[set] = None) -> list[dict]:
    """Folder-link syncs (FG-40) running in this process right now."""
    from hermes_cli.folder_links import active_syncs

    out: list[dict] = []
    for sync in active_syncs():
        owner = sync.get("owner_user_id")
        if not _visible_to(owner, admin, mine, whose):
            continue
        out.append(
            _item(
                "sync", sync["id"], f"Sync · {sync.get('label') or 'folder'}",
                sync.get("started_at"), "/memory", None, "running", owner,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Scheduled: the landing "Scheduled N" button
# ---------------------------------------------------------------------------


def cron_job_dirs() -> list[tuple[str, Path]]:
    """``(profile, cron_dir)`` for every profile with a cron job store."""
    from hermes_cli import profiles as profiles_mod

    out: list[tuple[str, Path]] = []
    try:
        default_cron = profiles_mod.get_profile_dir("default") / "cron"
        if (default_cron / "jobs.json").is_file():
            out.append(("default", default_cron))
        root = profiles_mod._get_profiles_root()
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if (child / "cron" / "jobs.json").is_file():
                    out.append((child.name, child / "cron"))
    except Exception:
        logger.debug("activity: cron store scan failed", exc_info=True)
    return out


def _read_jobs(cron_dir: Path) -> list[dict]:
    """The jobs in *cron_dir*'s ``jobs.json``, read only.

    ``cron.jobs.load_jobs`` targets one profile's module globals and may
    rewrite the file; a count needs neither.
    """
    try:
        data = json.loads((cron_dir / "jobs.json").read_text(encoding="utf-8"), strict=False)
    except (OSError, ValueError):
        return []
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    return [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []


def _iso_epoch(value: Any) -> Optional[int]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) if value else None
    from hermes_cli.projects_schedule import _iso_to_epoch

    return _iso_to_epoch(value) if isinstance(value, str) else None


def _job_schedule_display(job: dict) -> Optional[str]:
    display = str(job.get("schedule_display") or "").strip()
    if display:
        return display
    schedule = job.get("schedule")
    if isinstance(schedule, dict):
        for key in ("display", "value", "expr", "run_at"):
            text = str(schedule.get(key) or "").strip()
            if text:
                return text
    elif isinstance(schedule, str):
        text = schedule.strip()
        if text:
            return text
    return None


def _scheduled_item(
    kind: str,
    item_id: str,
    name: Optional[str],
    *,
    schedule: Optional[str] = None,
    next_run_at: Optional[int] = None,
    profile: Optional[str] = None,
    owner_user_id: Optional[str] = None,
    owner_name: Optional[str] = None,
    project_id: Optional[str] = None,
    last_run_at: Optional[int] = None,
    last_status: Optional[str] = None,
    paused_at: Optional[int] = None,
    paused_reason: Optional[str] = None,
    paused: bool = False,
) -> dict[str, Any]:
    reason = str(paused_reason or "").strip()[:200] if paused else ""
    return {
        "kind": kind,
        "id": item_id,
        "name": (str(name or "").strip()[:120]) or item_id or kind,
        "schedule": (str(schedule).strip() or None) if schedule is not None else None,
        "next_run_at": int(next_run_at) if next_run_at else None,
        "profile": profile or None,
        "owner_user_id": owner_user_id or None,
        "owner_name": owner_name or None,
        "project_id": project_id or None,
        "last_run_at": int(last_run_at) if last_run_at else None,
        "last_status": last_status if last_status in ("ok", "error") else None,
        "state": "paused" if paused else "active",
        "paused_at": int(paused_at) if paused and paused_at else None,
        "paused_reason": reason or None,
    }


def _job_paused(job: dict) -> bool:
    """A paused (not finished) cron job: ``state: paused``, or disabled
    without having completed — the rule ``refresh_next_run`` and the cron
    store's own normalization use."""
    state = str(job.get("state") or "").strip()
    if state == "paused":
        return True
    return not job.get("enabled", True) and state != "completed"


def _project_job(host: Optional[str], job_id: Optional[str], cache: dict) -> Optional[dict]:
    """The project's attached job from its host profile's cron store (read
    only, one read per host), or None when it does not resolve."""
    if not (host and job_id):
        return None
    if host not in cache:
        from hermes_cli.projects_schedule import _host_profile_cron_dir

        try:
            jobs = _read_jobs(_host_profile_cron_dir(host))
        except Exception:
            logger.debug("activity: cron store unreadable for %s", host, exc_info=True)
            jobs = []
        cache[host] = {str(j.get("id")): j for j in jobs if j.get("id")}
    return cache[host].get(str(job_id))


def _scheduled_card_counts(principal) -> dict[tuple[str, str], int]:
    """``{(board, project_id): n}`` of cards parked in ``scheduled``,
    principal-filtered like ``_running_cards`` (exact counts, no row limit)."""
    from hermes_cli import kanban_db

    try:
        boards = [
            b.get("slug") or kanban_db.DEFAULT_BOARD
            for b in kanban_db.list_boards(include_archived=False)
        ]
    except Exception:
        logger.debug("activity: board discovery failed", exc_info=True)
        boards = [kanban_db.DEFAULT_BOARD]
    sql = (
        "SELECT t.project_id, COUNT(*) AS n FROM tasks t "
        "WHERE t.status = 'scheduled' AND t.project_id IS NOT NULL"
    )
    params: list[Any] = []
    if principal is not None and not getattr(principal, "is_owner", False):
        sql += " AND (t.visibility = 'shared' OR t.visibility = ?)"
        params.append(principal.private_visibility)
    sql += " GROUP BY t.project_id"
    out: dict[tuple[str, str], int] = {}
    for board in boards:
        try:
            with kanban_db.connect_closing(board=board) as bconn:
                for row in bconn.execute(sql, params).fetchall():
                    out[(board, row["project_id"])] = int(row["n"])
        except Exception:
            logger.debug("activity: board %s unreadable", board, exc_info=True)
    return out


def _scheduled_cards_for_projects(
    principal,
    readable_by_board: dict[str, list[str]],
    *,
    limit: int = MAX_ITEMS,
) -> list[dict]:
    """Up to *limit* scheduled card rows per board, restricted to the
    caller's already-authorized *readable_by_board* projects.

    Ordered to match ``scheduled_summary``'s tie-break (``LOWER(TRIM(title))``,
    ``title``, ``id``) so the top *limit* per board always covers the global
    top *limit* after merging with projects and cron jobs.
    """
    from hermes_cli import kanban_db

    out: list[dict] = []
    for board, project_ids in readable_by_board.items():
        if not project_ids:
            continue
        marks = ",".join("?" for _ in project_ids)
        sql = (
            "SELECT t.id, t.title, t.project_id, t.assignee, t.owner_user_id "
            "FROM tasks t "
            f"WHERE t.status = 'scheduled' AND t.project_id IN ({marks})"
        )
        params: list[Any] = list(project_ids)
        if principal is not None and not getattr(principal, "is_owner", False):
            sql += " AND (t.visibility = 'shared' OR t.visibility = ?)"
            params.append(principal.private_visibility)
        sql += " ORDER BY LOWER(TRIM(t.title)) ASC, t.title ASC, t.id ASC LIMIT ?"
        params.append(limit)
        try:
            with kanban_db.connect_closing(board=board) as bconn:
                for row in bconn.execute(sql, params).fetchall():
                    out.append(dict(row))
        except Exception:
            logger.debug("activity: board %s unreadable", board, exc_info=True)
    return out


def scheduled_summary(
    principal,
    enrolled: Iterable[str],
    job_dirs: Optional[Iterable[tuple[str, Path]]] = None,
    mine: Optional[str] = None,
    owners: Optional[Iterable[str]] = None,
    personal: Optional[tuple[Any, Iterable[str]]] = None,
    owns_unowned: bool = False,
) -> dict[str, Any]:
    """What is waiting on time, counted and listed for the caller.

    With ``owners`` (a widened "Whose data" view) only the picked people's
    schedules count, plus what ``personal`` (``(reader, enrolled)`` of the
    caller's own view) would count; each schedule once.

    * ``projects`` — active, unarchived projects with a schedule the caller
      can read (``_can_read``);
    * ``cards`` — cards parked in ``scheduled`` on their project's own
      board, in such a readable project (a private card is its owner's);
    * ``cron_jobs`` — enabled jobs no project is linked to, owner/admin
      only (anyone else 0: a job behind their project is under
      ``projects``); with ``mine``, also that person's own jobs, and with
      ``owns_unowned`` (``mine`` is the install owner) the jobs with no
      owner, which run as the install owner.

    ``next_run_at`` is the soonest of the counted schedules (epoch seconds,
    from the ``next_run_at`` display caches), or None. ``items`` lists the
    same counted schedules (soonest first, nulls last, then by name), capped
    at ``MAX_ITEMS`` (50) with ``items_truncated`` set when more matched.

    Paused schedules — a scheduled project whose attached cron job is
    paused, and paused standalone jobs, scoped exactly like active ones —
    never count toward the totals or ``next_run_at``: ``paused`` counts them
    and ``items`` lists them after every active item (``state: "paused"``,
    most recently paused first), filling only what the cap leaves.
    """
    from hermes_cli import kanban_db, projects_db
    from hermes_cli.projects_api import (
        _can_read,
        _has_active_schedule,
        _instance_admin,
        _member_role_sync,
    )
    from hermes_cli.projects_schedule import _host_of

    enrolled_set = set(enrolled)
    admin = _instance_admin(principal)
    picked = set(owners) if owners is not None else None
    reader, reader_enrolled = personal if personal else (None, ())
    reader_enrolled = set(reader_enrolled)
    card_counts = _scheduled_card_counts(principal)
    all_items: list[dict[str, Any]] = []
    cards = 0
    readable_cards_by_board: dict[str, list[str]] = {}
    host_jobs: dict[str, dict[str, dict]] = {}
    with projects_db.connect_closing() as conn:
        scheduled_ids = {
            r["id"]
            for r in conn.execute(
                "SELECT id FROM projects WHERE archived = 0 AND status = 'active' "
                "AND cron_job_id IS NOT NULL"
            ).fetchall()
        }
        linked_jobs = {
            r["cron_job_id"]
            for r in conn.execute(
                "SELECT cron_job_id FROM projects WHERE cron_job_id IS NOT NULL"
            ).fetchall()
        }
        wanted = scheduled_ids | {pid for _b, pid in card_counts}
        for pid in wanted:
            project = projects_db.get_project(conn, pid)
            if project is None or project.archived:
                continue
            role = _member_role_sync(conn, project.id, principal.user_id)
            profiles = projects_db.get_project_profiles(conn, project.id)
            if not _can_read(project, role, principal, enrolled_set, profiles):
                continue
            if picked is not None and project.owner_user_id not in picked and not (
                reader is not None
                and _can_read(project, role, reader, reader_enrolled, profiles)
            ):
                continue
            if pid in scheduled_ids and _has_active_schedule(project):
                host_profile = _host_of(profiles) or project.host_profile or None
                job = _project_job(_host_of(profiles), project.cron_job_id, host_jobs)
                paused = job is not None and _job_paused(job)
                all_items.append(
                    _scheduled_item(
                        "project",
                        project.id,
                        project.name,
                        schedule=project.schedule,
                        next_run_at=(
                            int(project.next_run_at)
                            if project.next_run_at and not paused else None
                        ),
                        profile=host_profile,
                        owner_user_id=project.owner_user_id,
                        project_id=project.id,
                        paused=paused,
                        paused_at=_iso_epoch(job.get("paused_at")) if paused else None,
                        paused_reason=job.get("paused_reason") if paused else None,
                    )
                )
            # A card counts only on its project's own board.
            board = project.board_slug or kanban_db.DEFAULT_BOARD
            count = card_counts.get((board, project.id), 0)
            if count:
                cards += count
                readable_cards_by_board.setdefault(board, []).append(project.id)

    for card in _scheduled_cards_for_projects(principal, readable_cards_by_board):
        all_items.append(
            _scheduled_item(
                "card",
                card["id"],
                card.get("title"),
                profile=card.get("assignee"),
                owner_user_id=card.get("owner_user_id"),
                project_id=card["project_id"],
            )
        )

    if admin or mine:
        for profile, cron_dir in (cron_job_dirs() if job_dirs is None else job_dirs):
            for job in _read_jobs(cron_dir):
                if job.get("id") in linked_jobs:
                    continue
                paused = _job_paused(job)
                if not paused and not job.get("enabled", True):
                    continue
                owner = job.get("owner_user_id") or (mine if owns_unowned else None)
                if picked is not None:
                    if owner != mine and not (admin and owner in picked):
                        continue
                elif not admin and owner != mine:
                    continue
                job_id = str(job.get("id") or "").strip()
                origin = job.get("origin") if isinstance(job.get("origin"), dict) else None
                origin_project_id = (
                    str(origin.get("project_id") or origin.get("project_slug") or "").strip() or None
                    if origin and origin.get("kind") == "project"
                    else None
                )
                all_items.append(
                    _scheduled_item(
                        "job",
                        job_id,
                        job.get("name"),
                        schedule=_job_schedule_display(job),
                        next_run_at=None if paused else _iso_epoch(job.get("next_run_at")),
                        profile=profile,
                        owner_user_id=owner,
                        project_id=origin_project_id,
                        last_run_at=_iso_epoch(job.get("last_run_at")),
                        last_status=job.get("last_status"),
                        paused=paused,
                        paused_at=_iso_epoch(job.get("paused_at")) if paused else None,
                        paused_reason=job.get("paused_reason") if paused else None,
                    )
                )

    paused_items = [i for i in all_items if i["state"] == "paused"]
    all_items = [i for i in all_items if i["state"] != "paused"]
    paused_items.sort(
        key=lambda i: (
            i["paused_at"] is None,
            -(i["paused_at"] or 0),
            (i["name"] or "").lower(),
            i["name"] or "",
            i["id"],
        )
    )
    all_items.sort(
        key=lambda i: (
            i["next_run_at"] is None,
            i["next_run_at"] if i["next_run_at"] is not None else 0,
            (i["name"] or "").lower(),
            i["name"] or "",
            i["id"],
        )
    )
    projects = sum(1 for i in all_items if i["kind"] == "project")
    cron_jobs = sum(1 for i in all_items if i["kind"] == "job")
    total = projects + cards + cron_jobs
    next_run_at = all_items[0]["next_run_at"] if all_items else None
    paused = len(paused_items)
    items = all_items[:MAX_ITEMS]
    items += paused_items[: MAX_ITEMS - len(items)]

    return {
        "total": total,
        "projects": projects,
        "cards": cards,
        "cron_jobs": cron_jobs,
        "next_run_at": next_run_at,
        "paused": paused,
        "items": items,
        "items_truncated": total + paused > MAX_ITEMS,
    }


def _parse_started_at(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value else None
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


async def site_sync_items(
    principal,
    *,
    reader: Any = None,
    others: Optional[set] = None,
) -> list[dict]:
    """Running site-to-schema refreshes on sites the caller may access."""
    from hermes_cli import site_sources as ss

    try:
        sites = await ss.list_sites(profile=ss.current_profile())
    except Exception:
        logger.debug("activity: site sources unavailable", exc_info=True)
        return []
    if not sites:
        return []

    try:
        if reader is not None:
            reader_grants = (
                {} if ss._is_profile_admin(reader) else await ss.grants_of(reader.user_id)
            )
            principal_grants = (
                reader_grants
                if not others
                else (
                    {}
                    if ss._is_profile_admin(principal)
                    else await ss.grants_of(principal.user_id)
                )
            )
            accessible = [
                site
                for site in sites
                if ss.access_level(site, reader, reader_grants.get(site.id)) is not None
                or (
                    others
                    and site.owner_user_id in others
                    and ss.access_level(site, principal, principal_grants.get(site.id))
                    is not None
                )
            ]
        else:
            grants = (
                {} if ss._is_profile_admin(principal) else await ss.grants_of(principal.user_id)
            )
            accessible = [
                site
                for site in sites
                if ss.access_level(site, principal, grants.get(site.id)) is not None
            ]
    except Exception:
        logger.debug("activity: site grants unavailable", exc_info=True)
        return []

    if not accessible:
        return []

    async def _runs_for(site) -> list[tuple[Any, dict]]:
        try:
            rows = await ss.list_running_runs(site)
        except Exception:
            logger.debug("activity: site %s runs unavailable", site.id, exc_info=True)
            return []
        return [(site, r) for r in rows if r.get("status") == "running"]

    results = await asyncio.gather(*(_runs_for(s) for s in accessible))
    out: list[dict] = []
    for pair_list in results:
        for site, run in pair_list:
            out.append(
                _item(
                    "site_sync",
                    f"{site.id}:{run['id']}",
                    site.name or site.slug,
                    _parse_started_at(run.get("started_at")),
                    f"/sites/{quote(str(site.id), safe='')}?tab=runs",
                    site.profile,
                    "running",
                    site.owner_user_id,
                )
            )
    return out


def merge_items(items: list[dict]) -> list[dict]:
    """Merge ``project`` rows with the same project id (summing ``count`` and
    taking the earliest ``started_at``), and deduplicate other rows by
    ``(kind, id)``."""
    out: list[dict] = []
    by_key: dict[tuple[str, str], dict] = {}
    for item in items:
        key = (item["kind"], item["id"])
        existing = by_key.get(key)
        if existing is None:
            copy = dict(item)
            by_key[key] = copy
            out.append(copy)
            continue
        if item["kind"] == "project":
            existing["count"] = int(existing.get("count") or 1) + int(item.get("count") or 1)
            a, b = existing.get("started_at"), item.get("started_at")
            if a and b:
                existing["started_at"] = min(a, b)
            elif b:
                existing["started_at"] = b
            if not existing.get("profile") and item.get("profile"):
                existing["profile"] = item["profile"]
            if not existing.get("owner_user_id") and item.get("owner_user_id"):
                existing["owner_user_id"] = item["owner_user_id"]
    return out


def finalize(items: list[dict]) -> list[dict]:
    """Newest first, bounded."""
    items.sort(key=lambda i: i.get("started_at") or 0, reverse=True)
    return items[:MAX_ITEMS]
