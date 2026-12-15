"""Projects step 5 — schedule wiring, health and doctor (design §3.2, §9.2).

A repeatable project's schedule IS a ``hermes cron`` job in the **host
profile's** cron store (§3.2). We do not write a scheduler: ``cron/jobs.py``
already ships parsing, next-run computation, claiming and per-profile
isolation (#4707). This module is the bridge — it targets the host profile's
``jobs.json`` by re-pointing ``cron.jobs``' module-level paths for the
duration of one call, then reads the results back into the project record:

- ``schedule``     — the schedule text the user gave (authoritative copy of
                     intent; the cron store is authoritative for firing);
- ``cron_job_id``  — the job in the host profile's store (two halves of one
                     link; ``doctor`` round-trips it, because a broken
                     schedule is invisible otherwise — it simply never runs);
- ``next_run_at``  — a display cache refreshed on read. Never make a
                     scheduling decision from it.

Health (§9.2) is derived on read, never stored, and ``stalled`` exists
because the failure mode of an automated project is **silence** — which
looks identical to success on a list page. ``doctor`` names every broken
link so the silence has somewhere to surface.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, List, Optional

from hermes_cli import projects_db
from hermes_cli.sqlite_util import write_txn

logger = logging.getLogger(__name__)

# Default period assumed for a repeatable project whose schedule cannot be
# parsed (staleness = two of these, §9.2). Weekly is the honest guess.
_DEFAULT_PERIOD_SECONDS = 7 * 86400


class SchedulePreconditionError(ValueError):
    """A §3.1/§3.2 precondition is missing (no playbook, no host profile…).

    Subclasses ``ValueError`` so careless callers still catch it; the API
    maps it to 409 — distinct from the 422 an invalid schedule string
    earns.
    """


# ---------------------------------------------------------------------------
# Targeting the host profile's cron store
# ---------------------------------------------------------------------------

# ``cron.jobs`` pins its store paths in module globals at import time
# (anchored on the ACTIVE profile's HERMES_HOME — that anchoring is the
# #4707 security boundary and must stay). The web server normally runs
# under the default profile, so wiring a job for another profile means
# re-pointing those globals for the duration of one operation. The lock
# serialises the swap; ``cron.jobs``' own locks protect the store itself.
_CRON_SWAP_LOCK = threading.Lock()
_PENDING_SCHEDULE_LOCK = threading.Lock()


def _host_profile_cron_dir(profile: str) -> Path:
    """The host profile's ``cron`` directory (its HERMES_HOME / cron)."""
    from hermes_cli import profiles

    return profiles.get_profile_dir(profile) / "cron"


@contextmanager
def _cron_in_profile(profile: str) -> Iterator[None]:
    """Re-target ``cron.jobs`` at *profile*'s cron store for one call."""
    from cron import jobs as cron_jobs

    cron_dir = _host_profile_cron_dir(profile)
    saved = (
        cron_jobs.HERMES_DIR,
        cron_jobs.CRON_DIR,
        cron_jobs.JOBS_FILE,
        cron_jobs.OUTPUT_DIR,
    )
    with _CRON_SWAP_LOCK:
        cron_jobs.HERMES_DIR = cron_dir.parent
        cron_jobs.CRON_DIR = cron_dir
        cron_jobs.JOBS_FILE = cron_dir / "jobs.json"
        cron_jobs.OUTPUT_DIR = cron_dir / "output"
        try:
            yield
        finally:
            (
                cron_jobs.HERMES_DIR,
                cron_jobs.CRON_DIR,
                cron_jobs.JOBS_FILE,
                cron_jobs.OUTPUT_DIR,
            ) = saved


def _iso_to_epoch(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        from hermes_time import now as hermes_now

        dt = dt.replace(tzinfo=hermes_now().tzinfo)
    return int(dt.timestamp())


def _host_of(profiles: List[dict]) -> Optional[str]:
    """The host profile from the project's profiles rows — the ``role='host'``
    row, mirroring ``projects_run.host_profile_name``."""
    for p in profiles:
        if p.get("role") == "host":
            return p["profile"]
    return profiles[0]["profile"] if profiles else None


def _host_profile_for(conn: sqlite3.Connection, project_id: str) -> Optional[str]:
    return _host_of(projects_db.get_project_profiles(conn, project_id))


def resolve_cron_job(project, profiles: List[dict]) -> Optional[dict]:
    """The project's cron job from the host profile's store, or ``None``.

    ``None`` covers every failure mode at once — no host profile, no
    ``cron_job_id``, job deleted, store unreadable — because the caller
    (health, doctor) only cares that the link does not round-trip.
    """
    host = _host_of(profiles)
    job_id = getattr(project, "cron_job_id", None)
    if not host or not job_id:
        return None
    try:
        from cron import jobs as cron_jobs

        with _cron_in_profile(host):
            return cron_jobs.get_job(job_id)
    except Exception:  # pragma: no cover - defensive: fail open
        logger.debug("projects: cron store unreadable for %s", host, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# PUT / DELETE — the wiring itself (§3.2)
# ---------------------------------------------------------------------------


_STANDING_FREQUENCY_PATTERNS = (
    re.compile(r"\bhourly\b", re.IGNORECASE),
    re.compile(
        r"\bevery\s+(?:\d+\s+)?(?:hour|hr|hrs|minute|min|mins|day|week|month)s?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bevery\s+(?:morning|evening|night|weekday|weekend|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:daily|weekly|monthly)\b", re.IGNORECASE),
    re.compile(r"\b(?:once|twice)\s+(?:an?\s+)?(?:hour|day|week|month)\b", re.IGNORECASE),
    re.compile(r"\bper\s+hour\b", re.IGNORECASE),
    re.compile(
        r"每小時|每小时|每\s*\d+\s*(?:小時|小时|分鐘|分钟|天|日|週|周)|"
        r"每天|每日|每週|每周|每月|(?:逢|每)星期[一二三四五六日天]"
    ),
)


def standing_frequency_warning(
    cadence: Optional[str], *texts: Optional[str]
) -> Optional[str]:
    """Warn when a ``standing`` project's brief names a run frequency.

    ``standing`` projects never carry a schedule (they are reviewed every
    ``review_every``); recurring scheduled runs belong on ``repeatable``.
    """
    if (cadence or "").strip() != "standing":
        return None
    combined = "\n".join(str(t or "") for t in texts if t)
    if not combined.strip():
        return None
    for pat in _STANDING_FREQUENCY_PATTERNS:
        m = pat.search(combined)
        if m:
            return (
                f"Warning: cadence is 'standing' (never ends, periodic review "
                f"only — no schedule), but the brief mentions a run frequency "
                f"({m.group(0)!r}). For scheduled runs, use "
                f"--cadence repeatable --schedule \"<cron or interval>\"."
            )
    return None


def validate_recurring_schedule(schedule: str) -> str:
    """Validate a recurring schedule string (cron or interval) and return
    its trimmed text. Raises ``ValueError`` (mapped to API 422) on empty,
    unparseable, or one-shot schedules."""
    text = str(schedule or "").strip()
    if not text:
        raise ValueError("schedule must not be empty")
    from cron import jobs as cron_jobs

    parsed = cron_jobs.parse_schedule(text)
    if parsed.get("kind") == "once":
        raise ValueError(
            "a repeatable project needs a recurring schedule (cron "
            "expression or 'every 30m'), not a one-shot"
        )
    return text


def schedule_paused_fields(job: Optional[dict]) -> dict[str, Any]:
    """The paused state of a project's attached cron job, for API payloads."""
    if job is not None and (
        job.get("state") == "paused" or not job.get("enabled", True)
    ):
        return {
            "schedule_paused": True,
            "schedule_paused_at": _iso_to_epoch(job.get("paused_at")),
            "schedule_paused_reason": job.get("paused_reason") or None,
        }
    return {
        "schedule_paused": False,
        "schedule_paused_at": None,
        "schedule_paused_reason": None,
    }


def validate_pause_reason(reason: Any) -> str:
    """Pause reasons are required (3–200 chars after stripping)."""
    text = str(reason or "").strip()
    if len(text) < 3 or len(text) > 200:
        raise ValueError("reason is required and must be 3–200 characters")
    return text


def set_project_schedule(
    conn: sqlite3.Connection,
    *,
    project,
    schedule: str,
    profiles: List[dict],
    changed_by: Optional[str] = None,
    allow_pending: bool = False,
) -> dict:
    """Create or update the host profile's cron job for *project*.

    Refuses — naming what is missing — without: a ``repeatable`` cadence,
    a host profile enrolled in the project, and an **active playbook**
    (§3.1: a schedule with no method is a timer that produces nothing),
    unless ``allow_pending=True``, in which case a missing active playbook
    stores ``pending_schedule`` to be wired by :func:`apply_pending_schedule`
    on activation. One-shot schedules are refused: a repeatable project fires
    forever.
    """
    if getattr(project, "status", "") == "needs_completion":
        # L2: an imported legacy project is quarantined until a human
        # completes it — a schedule on such a row would fire runs with no
        # goal, no outputs and no host profile to run them in.
        missing = []
        if not str(getattr(project, "goal", "") or "").strip():
            missing.append("a goal")
        if not _host_of(profiles):
            missing.append("a host profile")
        if not projects_db.get_project_outputs(conn, project.id):
            missing.append("at least one output")
        raise SchedulePreconditionError(
            "this project was imported from a legacy store and needs "
            "completion before it can be scheduled — missing "
            + ", ".join(missing or ["the mandatory fields"])
        )
    if getattr(project, "cadence", "one_off") != "repeatable":
        raise SchedulePreconditionError(
            "only a repeatable project can carry a schedule — set cadence "
            "to 'repeatable' first"
        )
    host = _host_of(profiles)
    if not host:
        raise SchedulePreconditionError(
            "a repeatable project needs a host profile before it can be "
            "scheduled"
        )
    has_playbook = projects_db.get_playbook(conn, project.id) is not None
    if not has_playbook and not allow_pending:
        raise SchedulePreconditionError(
            "a schedule needs an active playbook — save and activate a "
            "method first (§3.1)"
        )

    text = validate_recurring_schedule(schedule)
    from cron import jobs as cron_jobs

    parsed = cron_jobs.parse_schedule(text)  # ValueError → API 422

    if not has_playbook:
        projects_db.update_project_fields(
            conn,
            project.id,
            {"pending_schedule": text},
        )
        return {
            "schedule": None,
            "pending_schedule": text,
            "pending": True,
            "cron_job_id": None,
            "next_run_at": None,
            "schedule_display": parsed.get("display") or text,
            **schedule_paused_fields(None),
        }

    prompt = f"hermes projects run {project.slug} --trigger schedule"
    origin = {
        "kind": "project",
        "project_id": project.id,
        "project_slug": project.slug,
        "set_by": changed_by,
    }
    name = f"Project: {project.name}"
    workdir = getattr(project, "primary_path", None) or None

    with _cron_in_profile(host):
        if project.cron_job_id and cron_jobs.get_job(project.cron_job_id):
            job = cron_jobs.update_job(
                project.cron_job_id,
                {"schedule": parsed, "schedule_display": parsed.get("display", text)},
            )
        else:
            from cron import scheduler

            _person, refused = scheduler.resolve_run_principal(
                getattr(project, "owner_user_id", None),
                hermes_home=_host_profile_cron_dir(host).parent,
            )
            if refused:
                raise SchedulePreconditionError(
                    f"the schedule would never run in profile {host}: {refused}"
                )
            job = cron_jobs.create_job(
                prompt=prompt,
                schedule=text,
                name=name,
                origin=origin,
                deliver="local",
                workdir=workdir,
                owner_user_id=getattr(project, "owner_user_id", None),
            )
    job_id = job["id"]
    paused = schedule_paused_fields(job)
    next_run_at = None if paused["schedule_paused"] else _iso_to_epoch(job.get("next_run_at"))

    fields: dict[str, Any] = {
        "schedule": text,
        "pending_schedule": None,
        "cron_job_id": job_id,
        "next_run_at": next_run_at,
    }
    projects_db.update_project_fields(conn, project.id, fields)
    return {
        "schedule": text,
        "cron_job_id": job_id,
        "next_run_at": next_run_at,
        "schedule_display": job.get("schedule_display") or text,
        **paused,
    }


def pause_project_schedule(
    conn: sqlite3.Connection,
    *,
    project,
    profiles: List[dict],
    reason: Any,
    changed_by: Optional[str] = None,
) -> dict:
    """Pause the project's attached cron job with a mandatory reason."""
    del changed_by
    text = validate_pause_reason(reason)
    host = _host_of(profiles)
    job_id = getattr(project, "cron_job_id", None)
    if not host or not job_id:
        raise SchedulePreconditionError("this project has no active schedule to pause")
    from cron import jobs as cron_jobs

    with _cron_in_profile(host):
        job = cron_jobs.pause_job(job_id, reason=text)
    if job is None:
        raise SchedulePreconditionError(
            f"cron job '{job_id}' was not found in profile '{host}'"
        )
    projects_db.update_project_fields(
        conn, project.id, {"next_run_at": None, "schedule_pending_at": None}
    )
    paused = schedule_paused_fields(job)
    return {
        "schedule": getattr(project, "schedule", None) or job.get("schedule_display") or "",
        "cron_job_id": job["id"],
        "next_run_at": None,
        "schedule_display": job.get("schedule_display") or getattr(project, "schedule", None) or "",
        **paused,
        "paused": True,
        "paused_at": paused["schedule_paused_at"],
        "paused_reason": paused["schedule_paused_reason"] or text,
    }


def resume_project_schedule(
    conn: sqlite3.Connection,
    *,
    project,
    profiles: List[dict],
    changed_by: Optional[str] = None,
) -> dict:
    """Resume the project's paused cron job and clear any schedule_resume prompt."""
    del changed_by
    host = _host_of(profiles)
    job_id = getattr(project, "cron_job_id", None)
    if not host or not job_id:
        raise SchedulePreconditionError("this project has no schedule to resume")
    from cron import jobs as cron_jobs

    with _cron_in_profile(host):
        job = cron_jobs.resume_job(job_id)
    if job is None:
        raise SchedulePreconditionError(
            f"cron job '{job_id}' was not found in profile '{host}'"
        )
    next_run_at = _iso_to_epoch(job.get("next_run_at"))
    projects_db.update_project_fields(conn, project.id, {"next_run_at": next_run_at})
    projects_db.clear_schedule_resume_prompts(conn, project_id=project.id)
    paused = schedule_paused_fields(job)
    return {
        "schedule": getattr(project, "schedule", None) or job.get("schedule_display") or "",
        "cron_job_id": job["id"],
        "next_run_at": next_run_at,
        "schedule_display": job.get("schedule_display") or getattr(project, "schedule", None) or "",
        **paused,
        "paused": False,
        "paused_at": None,
        "paused_reason": None,
    }


def clear_project_schedule(
    conn: sqlite3.Connection, *, project
) -> bool:
    """Remove the cron job and the project-side halves of the link.

    ``False`` when there was nothing wired. Removing the job (not pausing
    it) keeps the store honest — the cadence-change path is the one that
    pauses, because that job may be re-attached (§3.1).
    """
    removed = False
    host = _host_profile_for(conn, project.id)
    if project.cron_job_id and host:
        try:
            from cron import jobs as cron_jobs

            with _cron_in_profile(host):
                removed = cron_jobs.remove_job(project.cron_job_id)
        except Exception:  # pragma: no cover - defensive: fail open
            logger.debug(
                "projects: could not remove cron job %s", project.cron_job_id,
                exc_info=True,
            )
    had_pending = bool(getattr(project, "pending_schedule", None))
    projects_db.update_project_fields(
        conn,
        project.id,
        {
            "schedule": None, "pending_schedule": None,
            "cron_job_id": None, "next_run_at": None,
            "schedule_pending_at": None,
        },
    )
    projects_db.clear_schedule_resume_prompts(conn, project_id=project.id)
    return removed or had_pending


def apply_pending_schedule(
    conn: sqlite3.Connection,
    *,
    project,
    changed_by: Optional[str] = None,
) -> Optional[dict]:
    """Wire a project's ``pending_schedule`` once a playbook is active.

    Called from plan-activation paths (``POST /playbook/{rev}/activate``,
    ``POST /playbook/{rev}/first-run``, ``POST /changes/{id}/approve``, and
    task launch). Serialises concurrent activation calls so only one cron
    job is created, keeps ``pending_schedule`` intact until
    :func:`set_project_schedule` commits, and promotes a non-archived
    ``planning`` project to ``active`` once the cron job is installed so
    scheduled runs are accepted by :func:`projects_run.start_run`. Never
    fails activation if a cron precondition refuses — leaves
    ``pending_schedule`` intact and logs a warning instead.
    """
    with _PENDING_SCHEDULE_LOCK:
        fresh = projects_db.get_project(conn, project.id)
        if fresh is None or fresh.archived:
            return None
        pending = (getattr(fresh, "pending_schedule", None) or "").strip()
        if not pending or fresh.cadence != "repeatable" or fresh.cron_job_id:
            return None
        profiles = projects_db.get_project_profiles(conn, fresh.id)
        try:
            result = set_project_schedule(
                conn,
                project=fresh,
                schedule=pending,
                profiles=profiles,
                changed_by=changed_by,
            )
        except (SchedulePreconditionError, ValueError) as exc:
            logger.warning(
                "projects: could not apply pending schedule %r for %s: %s",
                pending, fresh.slug, exc,
            )
            return None
        with write_txn(conn):
            cur = conn.execute(
                "UPDATE projects SET status = 'active', completed_at = NULL "
                "WHERE id = ? AND status = 'planning' AND archived = 0",
                (fresh.id,),
            )
        if cur.rowcount == 1:
            projects_db.record_project_activity(
                conn,
                fresh.id,
                "brief_edited",
                actor=changed_by,
                detail={"fields": ["status"]},
            )
        projects_db.record_project_activity(
            conn,
            fresh.id,
            "schedule_set",
            actor=changed_by,
            detail={"schedule": result["schedule"], "from_pending": True},
        )
        return result


def scheduled_run_refusal(conn: sqlite3.Connection, project) -> Optional[str]:
    """Why a waiting scheduled run may no longer start, or ``None``.

    The run starts outside the cron path, so it re-checks what that path
    checks: the schedule still exists and its owner is still an active
    person (``cron.scheduler.resolve_run_principal``)."""
    host = _host_profile_for(conn, project.id)
    if not project.cron_job_id or not host:
        return "the project no longer has a schedule"
    try:
        from cron import jobs as cron_jobs
        from cron.scheduler import resolve_run_principal

        with _cron_in_profile(host):
            job = cron_jobs.get_job(project.cron_job_id)
            if job is None:
                return "the project's schedule was removed"
            if schedule_paused_fields(job)["schedule_paused"]:
                return "the project's schedule is paused"
            _principal, refusal = resolve_run_principal(job.get("owner_user_id"))
    except Exception as exc:  # noqa: BLE001 — fail closed
        return f"could not check the schedule's owner ({exc})"
    return refusal


def detach_project_schedule(
    conn: sqlite3.Connection, *, project, reason: str, changed_by: Optional[str] = None
) -> None:
    """Pause and detach without deleting (§3.1: cadence leaving
    ``repeatable`` never silently deletes the job). The ``schedule`` text
    stays on the record so re-scheduling is one PUT away; a directive
    entry names who changed it.
    """
    host = _host_profile_for(conn, project.id)
    if project.cron_job_id and host:
        try:
            from cron import jobs as cron_jobs

            with _cron_in_profile(host):
                cron_jobs.pause_job(project.cron_job_id, reason=reason)
        except Exception:  # pragma: no cover - defensive: fail open
            logger.debug(
                "projects: could not pause cron job %s", project.cron_job_id,
                exc_info=True,
            )
    projects_db.update_project_fields(
        conn, project.id,
        {
            "pending_schedule": None,
            "cron_job_id": None, "next_run_at": None, "schedule_pending_at": None,
        },
    )
    projects_db.clear_schedule_resume_prompts(conn, project_id=project.id)
    if changed_by:
        try:
            projects_db.add_project_directive(
                conn,
                project_id=project.id,
                kind="directive",
                body=f"Schedule paused and detached: {reason}.",
                author_user_id=changed_by,
            )
        except ValueError:  # pragma: no cover - directive cap: never block
            logger.debug("projects: directive cap — detach note dropped")


def maybe_raise_schedule_resume(
    conn: sqlite3.Connection, *, run: Optional[dict]
) -> bool:
    """Record a ``schedule_resume`` Needs You prompt when a run finishes
    while its project's attached schedule is paused (deduped once per run).

    Fail-open on cron store I/O so run closure is never broken.
    """
    if not run:
        return False
    project = projects_db.get_project(conn, run["project_id"])
    if project is None or project.archived or not project.cron_job_id:
        return False
    profiles = projects_db.get_project_profiles(conn, project.id)
    job = resolve_cron_job(project, profiles)
    paused = schedule_paused_fields(job)
    if not paused["schedule_paused"]:
        return False
    return projects_db.record_schedule_resume_prompt(
        conn,
        project_id=project.id,
        run_id=str(run["id"]),
        run_no=int(run.get("run_no") or 0),
        run_outcome=run.get("outcome") or run.get("status"),
        schedule_display=(
            (job or {}).get("schedule_display")
            or getattr(project, "schedule", None)
            or None
        ),
        paused_at=paused["schedule_paused_at"],
        paused_reason=paused["schedule_paused_reason"],
    )


def refresh_next_run(conn: sqlite3.Connection, project) -> Optional[int]:
    """Refresh the ``next_run_at`` display cache from the cron store.

    The cron store stays authoritative (§3.2): this only copies. A job
    that no longer resolves clears the cache (and doctor names why); a
    paused job shows no next run. Fail-open — an unreadable store leaves
    the cached value alone.
    """
    host = _host_profile_for(conn, project.id)
    if not (host and project.cron_job_id):
        return project.next_run_at
    try:
        from cron import jobs as cron_jobs

        with _cron_in_profile(host):
            job = cron_jobs.get_job(project.cron_job_id)
    except Exception:  # pragma: no cover - defensive: fail open
        logger.debug("projects: cron store unreadable", exc_info=True)
        return project.next_run_at
    if job is None or job.get("state") == "paused" or not job.get("enabled", True):
        value = None
    else:
        value = _iso_to_epoch(job.get("next_run_at"))
    try:
        projects_db.update_project_fields(
            conn, project.id, {"next_run_at": value}
        )
    except sqlite3.Error:  # pragma: no cover - defensive
        logger.debug("projects: next_run_at cache write failed", exc_info=True)
    return value


# ---------------------------------------------------------------------------
# Period estimation — for the two-period staleness check (§9.2)
# ---------------------------------------------------------------------------


def schedule_period_seconds(
    schedule_text: Optional[str], *, default: int = _DEFAULT_PERIOD_SECONDS
) -> int:
    """Best-effort seconds between fires; ``default`` when unparseable.

    Never load-bearing: it only sizes the staleness window. ``every Nm``
    gives N minutes; a cron expression is measured between two consecutive
    fires (floored at an hour — a monthly schedule's gap is its period);
    anything else falls back to a week.
    """
    text = str(schedule_text or "").strip()
    if not text:
        return default
    lowered = text.lower()
    try:
        from cron import jobs as cron_jobs

        if lowered.startswith("every "):
            minutes = cron_jobs.parse_duration(text[6:].strip())
            return max(minutes * 60, 60)
        parsed = cron_jobs.parse_schedule(text)
    except ValueError:
        return default
    if parsed.get("kind") == "interval":
        return max(int(parsed.get("minutes", 0)) * 60, 60)
    if parsed.get("kind") == "cron":
        try:
            from croniter import croniter

            base = datetime.now()
            it = croniter(parsed["expr"], base)
            first = it.get_next(datetime)
            second = it.get_next(datetime)
            return max(int((second - first).total_seconds()), 3600)
        except Exception:
            return default
    return default


def _review_period_seconds(review_every: Optional[str]) -> int:
    m = re.fullmatch(r"(\d+)\s*([dwm])", str(review_every or "").strip())
    if not m:
        return 7 * 86400
    n = int(m.group(1))
    return n * (86400 if m.group(2) == "d" else 7 * 86400 if m.group(2) == "w" else 30 * 86400)


# ---------------------------------------------------------------------------
# Health (§9.2) — derived on read, never stored
# ---------------------------------------------------------------------------


def _epoch_from_timestamp(value) -> int:
    """Best-effort epoch seconds from a stored timestamp. The cron store
    writes ISO strings, the projects store writes epoch ints; an
    unparseable value is 0, which simply leaves the anchor unset."""
    if value in (None, ""):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value)).timestamp())
    except ValueError:
        return 0


def _run_stall_config() -> dict:
    """Lazy import — ``projects_run`` is the config owner (§ Gap B/C: doctor
    and the sweep must read the same threshold or they'll disagree about
    what "stale" means)."""
    try:
        from hermes_cli import projects_run

        return projects_run.projects_runtime_config()
    except Exception:  # noqa: BLE001 — config is advisory here
        return {"run_stall_seconds": 7200}


def _stalest_open_run(pconn, project, runs: List[dict], *, now: int) -> Optional[dict]:
    """The ``running`` run (if any) with no card/session activity for
    longest past ``run_stall_seconds`` — ``None`` when every open run is
    either not stale or not ``running``. Read-only, fail-open: any error
    here reads as "nothing to report", never as a crash.
    """
    try:
        from hermes_cli import projects_reconcile
    except Exception:  # noqa: BLE001
        return None
    cfg = _run_stall_config()
    threshold = cfg.get("run_stall_seconds", 7200)
    worst: Optional[dict] = None
    for run in runs:
        if run.get("status") != "running":
            continue
        try:
            last = projects_reconcile.run_last_activity_at(pconn, project, run)
        except Exception:  # noqa: BLE001
            continue
        if not last:
            continue
        age = now - last
        if age <= threshold:
            continue
        if _run_waits_on_human(pconn, project, run):
            continue  # waiting on a person is not a stall
        if worst is None or age > worst["age"]:
            worst = {"run": run, "age": age}
    return worst


def _run_waits_on_human(pconn, project, run: dict) -> bool:
    """Fail-open: an unreadable board reads as "not waiting"."""
    try:
        from hermes_cli import kanban_db, projects_run

        task_ids = [rc["task_id"] for rc in projects_db.get_run_cards(pconn, run["id"])]
        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            return bool(projects_run.run_human_waits(bconn, task_ids))
    except Exception:  # noqa: BLE001
        return False


def _project_human_waits(project) -> List[dict]:
    """Fail-open: an unreadable board reads as "nothing waiting"."""
    try:
        from hermes_cli import kanban_db, projects_run

        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            return projects_run.project_human_waits(bconn, project)
    except Exception:  # noqa: BLE001
        return []


_SCHEDULE_PAUSED_DOCTOR_SECONDS = 86400  # 24 hours

_DETACHED_PROJECT_RUN_RE = re.compile(
    r"(?:^|[\s'\"`/;|&(])hermes\s+(?:--\S+(?:=\S+|\s+\S+)\s+)*projects\s+"
    r"(?:--\S+(?:=\S+|\s+\S+)\s+)*run\s+([A-Za-z0-9][A-Za-z0-9_-]{0,127})\b",
    re.IGNORECASE,
)


def _format_utc_date(epoch: int) -> str:
    dt = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
    return f"{dt.day} {dt.strftime('%b %Y')}"


def _read_profile_cron_jobs(profile: str) -> List[dict]:
    """Read ``jobs.json`` for *profile* directly without mutating ``cron.jobs`` globals."""
    try:
        jobs_file = _host_profile_cron_dir(profile) / "jobs.json"
        if not jobs_file.is_file():
            return []
        data = json.loads(jobs_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, list):
        jobs = data
    elif isinstance(data, dict):
        jobs = data.get("jobs")
    else:
        return []
    return [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []


def _job_runs_project_slug(
    job: dict, slug: str, *, profile_home: Optional[Path] = None
) -> bool:
    """Return True if ``job``'s prompt or script runs ``hermes projects run <slug>``."""
    target = str(slug or "").strip().lower()
    if not target:
        return False
    texts: List[str] = []
    if job.get("prompt"):
        texts.append(str(job["prompt"]))
    if job.get("script"):
        script_str = str(job["script"])
        texts.append(script_str)
        if profile_home is not None:
            try:
                from tools.path_security import validate_within_dir

                scripts_dir = profile_home / "scripts"
                script_path = scripts_dir / script_str.strip()
                if (
                    not script_str.strip().startswith(("/", "~"))
                    and validate_within_dir(script_path, scripts_dir) is None
                    and script_path.is_file()
                ):
                    texts.append(
                        script_path.read_text(encoding="utf-8", errors="ignore")[:65536]
                    )
            except OSError:
                pass
    for text in texts:
        for m in _DETACHED_PROJECT_RUN_RE.finditer(text):
            if m.group(1).strip().lower() == target:
                return True
    return False


def find_detached_cron_jobs(project, profiles: List[dict]) -> List[dict]:
    """Return cron jobs outside ``project``'s own attachment whose prompt/script
    runs ``hermes projects run <project.slug>``. Fail-open on store I/O."""
    slug = getattr(project, "slug", None)
    if not slug:
        return []
    attached_id = getattr(project, "cron_job_id", None)
    project_id = getattr(project, "id", None)
    profile_names: List[str] = []
    host = _host_of(profiles)
    if host:
        profile_names.append(host)
    for row in profiles or []:
        name = row.get("profile")
        if name and name not in profile_names:
            profile_names.append(name)
    if not profile_names:
        profile_names = ["default"]

    found: List[dict] = []
    seen_ids: set[tuple[str, str]] = set()
    for prof in profile_names:
        profile_home = _host_profile_cron_dir(prof).parent
        jobs = _read_profile_cron_jobs(prof)
        for job in jobs:
            jid = str(job.get("id") or "")
            if attached_id and jid == attached_id:
                continue
            origin = job.get("origin")
            if (
                isinstance(origin, dict)
                and origin.get("kind") == "project"
                and project_id
                and origin.get("project_id") == project_id
            ):
                continue
            if _job_runs_project_slug(job, slug, profile_home=profile_home):
                key = (prof, jid)
                if key not in seen_ids:
                    seen_ids.add(key)
                    found.append({"profile": prof, "job": job})
    return found


def derive_health(
    project,
    *,
    card_rollup: dict,
    profiles: List[dict],
    runs: List[dict],
    cron_job: Optional[dict] = None,
    now: Optional[int] = None,
    pconn=None,
) -> str:
    """``stalled`` outranks ``attention``: silence beats noise.

    ``cron_job`` is the resolved job row — ``None`` means the link did not
    round-trip. Callers that cannot afford the store read on every row may
    pass the project with ``cron_job_id`` cleared; the list route resolves
    the job only for scheduled projects.

    ``pconn``, when given, additionally checks every ``running`` run for
    staleness (Gap B/C — a run stuck since a lost process restart looked
    identical to a working one otherwise, for *any* cadence, not just
    ``repeatable``'s schedule-silence check above). Omitted by callers that
    don't have a connection handy; the check is simply skipped then, same
    fail-open posture as everything else here.
    """
    now = int(now if now is not None else time.time())
    cadence = getattr(project, "cadence", "one_off")

    # ---- stalled --------------------------------------------------------
    if pconn is not None:
        stalled_run = _stalest_open_run(pconn, project, runs, now=now)
        if stalled_run is not None:
            cfg = _run_stall_config()
            if stalled_run["age"] > cfg["run_stall_seconds"] * 4:
                return "stalled"
    if cadence == "repeatable":
        if not any(p.get("role") == "host" for p in profiles):
            # The host row left project_profiles — never silently re-home.
            return "stalled"
        if getattr(project, "cron_job_id", None) and cron_job is None:
            # A broken link is invisible otherwise — it simply never runs.
            return "stalled"
        period = schedule_period_seconds(getattr(project, "schedule", None))
        last_start = max(
            (int(r.get("started_at") or 0) for r in runs), default=0
        )
        # A schedule that has never fired is measured from when it was
        # wired: the cron job's own creation, falling back to the project
        # record. Silence since then IS the failure mode (§9.2).
        anchor = last_start or _epoch_from_timestamp(
            (cron_job or {}).get("created_at")
        ) or int(getattr(project, "created_at", 0) or 0)
        if anchor and anchor < now - 2 * period:
            return "stalled"

    # ---- attention -------------------------------------------------------
    if pconn is not None and stalled_run is not None:
        return "attention"
    if card_rollup.get("blocked"):
        return "attention"
    if any(r.get("status") in ("waiting", "blocked") for r in runs):
        return "attention"
    if (
        cadence == "one_off"
        and getattr(project, "due_at", None)
        and int(project.due_at) < now
        and getattr(project, "status", "") not in ("done", "archived")
    ):
        return "attention"
    if cadence == "standing":
        period = _review_period_seconds(getattr(project, "review_every", None))
        anchor = int(
            getattr(project, "last_reviewed_at", None)
            or getattr(project, "created_at", 0)
            or 0
        )
        if anchor and anchor < now - period:
            return "attention"
    if cadence == "repeatable" and cron_job is not None:
        paused = schedule_paused_fields(cron_job)
        paused_at = paused["schedule_paused_at"]
        if (
            paused["schedule_paused"]
            and paused_at is not None
            and (now - paused_at) > _SCHEDULE_PAUSED_DOCTOR_SECONDS
        ):
            return "attention"
    if profiles and find_detached_cron_jobs(project, profiles):
        return "attention"
    closed = [r for r in runs if r.get("status") in ("done", "failed")]
    if closed:
        last = closed[0]  # runs are newest-first (run_no DESC)
        outcome = str(last.get("outcome") or "")
        if "no_output" in outcome or "partial" in outcome:
            return "attention"
        score = last.get("score_user")
        if score is not None and int(score) <= 2:
            return "attention"
    return "ok"


# ---------------------------------------------------------------------------
# Doctor (§15 failure mode 1) — name the silence
# ---------------------------------------------------------------------------

_SEVERITY = {
    "needs_completion": "attention",
    "no_active_playbook": "attention",
    "no_schedule": "info",
    "host_profile_missing": "stalled",
    "cron_job_missing": "stalled",
    "stalled_repeatable": "stalled",
    "standing_overdue": "attention",
    "one_off_overdue": "attention",
    "board_missing": "attention",
    "run_stalled": "attention",
    "waiting_on_you": "attention",
    "schedule_paused": "attention",
    "detached_schedule": "attention",
}


def doctor_findings(
    conn: sqlite3.Connection,
    project,
    *,
    profiles: List[dict],
    runs: List[dict],
    cron_job: Optional[dict] = None,
    now: Optional[int] = None,
) -> List[dict]:
    """Every diagnosable break on one project, newest-first irrelevant.

    Codes map to §9.2 health levels so the UI can colour them; ``info``
    is a nudge, not a fault (a repeatable with no schedule yet).
    """
    now = int(now if now is not None else time.time())
    cadence = getattr(project, "cadence", "one_off")
    findings: List[dict] = []

    def _add(code: str, detail: str) -> None:
        findings.append(
            {"code": code, "severity": _SEVERITY[code], "detail": detail}
        )

    if getattr(project, "status", "") == "needs_completion":
        # L2: surface the quarantine on the list page — the row shows
        # "needs completion" instead of an empty goal.
        missing = []
        if not str(getattr(project, "goal", "") or "").strip():
            missing.append("a goal")
        if not projects_db.get_project_outputs(conn, project.id):
            missing.append("at least one output")
        if not any(p.get("role") == "host" for p in profiles):
            missing.append("a host profile")
        _add(
            "needs_completion",
            "imported from a legacy store — needs completion before it can "
            "be activated or scheduled: missing "
            + ", ".join(missing or ["the mandatory fields"]),
        )

    if cadence == "repeatable":
        if projects_db.get_playbook(conn, project.id) is None:
            _add(
                "no_active_playbook",
                "no active playbook — a schedule would fire a run with no method",
            )
        if not getattr(project, "schedule", None) and not getattr(
            project, "cron_job_id", None
        ):
            _add("no_schedule", "repeatable but not scheduled yet")
        if not any(p.get("role") == "host" for p in profiles):
            _add(
                "host_profile_missing",
                "no host profile row — the run would have nowhere to execute, "
                "and the schedule is not re-homed silently (§3.2)",
            )
        if getattr(project, "cron_job_id", None) and cron_job is None:
            _add(
                "cron_job_missing",
                f"cron job '{project.cron_job_id}' no longer resolves in the "
                "host profile's store — the project will never run again on its own",
            )
        if cron_job is not None:
            paused = schedule_paused_fields(cron_job)
            paused_at = paused["schedule_paused_at"]
            if (
                paused["schedule_paused"]
                and paused_at is not None
                and (now - paused_at) > _SCHEDULE_PAUSED_DOCTOR_SECONDS
            ):
                date_str = _format_utc_date(paused_at)
                reason_text = paused["schedule_paused_reason"] or "no reason given"
                _add(
                    "schedule_paused",
                    f"schedule paused since {date_str} ({reason_text})",
                )
        period = schedule_period_seconds(getattr(project, "schedule", None))
        last_start = max((int(r.get("started_at") or 0) for r in runs), default=0)
        if last_start and last_start < now - 2 * period:
            days = (now - last_start) // 86400
            _add(
                "stalled_repeatable",
                f"last run {days}d ago — more than two schedule periods",
            )
    elif cadence == "standing":
        period = _review_period_seconds(getattr(project, "review_every", None))
        anchor = int(
            getattr(project, "last_reviewed_at", None)
            or getattr(project, "created_at", 0)
            or 0
        )
        if anchor and anchor < now - period:
            _add(
                "standing_overdue",
                f"last reviewed {(now - anchor) // 86400}d ago (review every {project.review_every or '7d'})",
            )
    elif cadence == "one_off":
        if (
            getattr(project, "due_at", None)
            and int(project.due_at) < now
            and getattr(project, "status", "") not in ("done", "archived")
        ):
            _add("one_off_overdue", "past its due date and not done")

    # A cron job outside the project's own attachment running this project
    # (applies to every cadence, standing included).
    for item in find_detached_cron_jobs(project, profiles):
        job = item["job"]
        jid = job.get("id") or "unknown"
        if cadence == "standing":
            _add(
                "detached_schedule",
                f"standing project has a separate cron job '{jid}' running "
                f"'hermes projects run {project.slug}' — change cadence to "
                f"repeatable and attach the schedule with "
                f"'hermes projects schedule {project.slug} set'",
            )
        else:
            _add(
                "detached_schedule",
                f"cron job '{jid}' runs 'hermes projects run {project.slug}' "
                f"outside this project's schedule — attach it with "
                f"'hermes projects schedule {project.slug} set'",
            )

    # Unresolvable link the doctor can check today: the project's own board.
    board = getattr(project, "board_slug", None)
    if board:
        try:
            from hermes_cli import kanban_db

            with kanban_db.connect_closing(board=board) as bconn:
                bconn.execute("SELECT 1 FROM tasks LIMIT 1")
        except Exception:
            _add("board_missing", f"board '{board}' does not resolve")

    # A stuck run looks identical to a working one on the list page —
    # for EVERY cadence, not just repeatable's schedule-silence check
    # above. Gap B/C (plans/2026-09-13-project-run-resilience-plan.md):
    # found via a run that sat `running` for 13+ hours after a process
    # restart with `doctor` reporting nothing wrong.
    stalled_run = _stalest_open_run(conn, project, runs, now=now)
    if stalled_run is not None:
        hours = stalled_run["age"] // 3600
        _add(
            "run_stalled",
            f"run {stalled_run['run'].get('run_no')} has shown no "
            f"card/session activity for {hours}h — likely orphaned",
        )

    waits = _project_human_waits(project)
    if waits:
        first = waits[0]
        detail = (
            f"\"{first.get('title') or first['task_id']}\" is waiting on you — "
            "answer or unblock it"
        )
        if len(waits) > 1:
            detail += f" (and {len(waits) - 1} more card(s))"
        _add("waiting_on_you", detail)

    return findings


def fire_project_schedule(job: dict, principal=None) -> dict:
    """Open the scheduled run a project's cron job stands for (§3.2).

    The scheduler calls this in its own process instead of handing the
    job's ``hermes projects run <slug> --trigger schedule`` prompt to an
    agent: the agent's restricted terminal refuses ``projects run``, and a
    mechanical fire needs no model turn. ``principal`` is the job's
    resolved owner (``None`` on a single-user install); the run is opened
    under the same rules as ``POST /{slug}/runs`` with ``trigger=schedule``.

    Returns ``{"status": "opened", "run": …}`` or
    ``{"status": "waiting_for_slot", "detail": …}``; raises
    :class:`SchedulePreconditionError` when the job may not open a run.
    """
    from hermes_cli import kanban_db, projects_run

    origin = job.get("origin") if isinstance(job.get("origin"), dict) else {}
    ref = origin.get("project_id") or origin.get("project_slug")
    if not ref:
        raise SchedulePreconditionError("the job names no project")
    with projects_db.connect_closing() as conn:
        project = projects_db.get_project(conn, str(ref))
    if project is None:
        raise SchedulePreconditionError(f"project {ref} no longer exists")
    if project.cron_job_id != job.get("id"):
        raise SchedulePreconditionError(
            f"this job is no longer project {project.slug}'s schedule"
        )
    if project.archived:
        raise SchedulePreconditionError(
            f"project {project.slug} is archived — restore it before it runs"
        )

    accessible = None
    triggered_by = getattr(project, "owner_user_id", None)
    if principal is not None:
        from cron.scheduler import _run_coro
        from hermes_cli import profile_capabilities

        triggered_by = principal.user_id
        accessible = _run_coro(
            profile_capabilities.accessible_profile_names(principal, project=project)
        )

    with projects_db.connect_closing() as conn:
        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            try:
                result = projects_run.start_run(
                    conn,
                    bconn,
                    project=project,
                    trigger="schedule",
                    triggered_by=triggered_by,
                    accessible=accessible,
                )
            except projects_run.ScheduledRunWaiting as exc:
                return {"status": "waiting_for_slot", "detail": str(exc)}
            except ValueError as exc:
                raise SchedulePreconditionError(str(exc)) from exc
    return {"status": "opened", **result}
