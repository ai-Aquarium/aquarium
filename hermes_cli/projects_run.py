"""Projects runs + playbook engine (design ed.3.2 §4–§7).

This module is the *execution* half of Projects; ``projects_api.py`` is the
HTTP seam over it. Everything here is deliberately built on shipped seams:

- The sequencing engine is the board's: playbook steps become cards with
  ``project_id`` + ``task_links`` parents, and ``recompute_ready()`` owns
  todo → ready promotion. Projects writes zero scheduling logic (§7.1).
- The run's own session — when a playbook has ``mode: 'inline'`` steps —
  spawns through ``agent.seeded_session.spawn_seeded_session()``, the ONLY
  session-spawn path this feature may use (§6).
- Guidance is compiled into the seed prompt at spawn time, never injected
  mid-conversation (§5.1): the system prompt is frozen for the life of a
  conversation and per-conversation caching is sacred.
- Toolsets/skills are a **narrowing filter, never a grant** (§4.1): the
  effective set is the intersection with what the host profile enables.

Approvals ride the shipped FG-10 surface (``hermes_cli.human_comms.
NotificationStore``) and run cost reads the shipped C8 ledger
(``hermes_cli.interactions``): a run binds a real trace at start so its
cost is queryable — never stored (§6).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as _dt
import json
import logging
import os
import re
import sqlite3
import statistics
import time
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from hermes_cli import kanban_db, projects_clarify_context, projects_db, run_activity

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config (config.yaml ``projects:`` — never env vars, AGENTS.md)
# ---------------------------------------------------------------------------

DEFAULT_MAX_SKILLS = 5
DEFAULT_GUIDANCE_MAX_DIRECTIVES = 20
DEFAULT_GUIDANCE_MAX_CHARS = 4000
DEFAULT_BRIEF_MAX_CHARS = 1200
# A `running` run with no card/session activity for longer than this looks
# orphaned rather than slow (Gap B/C — see plans/2026-09-13-project-run-
# resilience-plan.md). 2h is long enough to never fire on a legitimately
# long inline session, short enough to catch a restart-orphaned run same-day.
DEFAULT_RUN_STALL_SECONDS = 7200
# How often the gateway's embedded watcher sweeps open runs for capacity
# refill + staleness (Gap B). Independent of dispatch_interval_seconds —
# this is a much cheaper, much less frequent pass.
DEFAULT_RECONCILE_INTERVAL_SECONDS = 300

_CONFIG_CACHE: Optional[Dict[str, Any]] = None


def projects_runtime_config() -> Dict[str, Any]:
    """The ``projects:`` section of config.yaml with fail-open defaults."""
    global _CONFIG_CACHE
    if _CONFIG_CACHE is not None:
        return _CONFIG_CACHE
    raw: Dict[str, Any] = {}
    try:
        from hermes_cli.config import load_config

        cfg = load_config() or {}
        section = cfg.get("projects")
        if isinstance(section, dict):
            raw = section
    except Exception:  # noqa: BLE001 — config is advisory here
        raw = {}
    out = {
        "max_skills": _int_or(raw.get("max_skills"), DEFAULT_MAX_SKILLS),
        "guidance_max_directives": _int_or(
            raw.get("guidance_max_directives"), DEFAULT_GUIDANCE_MAX_DIRECTIVES
        ),
        "guidance_max_chars": _int_or(
            raw.get("guidance_max_chars"), DEFAULT_GUIDANCE_MAX_CHARS
        ),
        "brief_max_chars": _int_or(
            raw.get("brief_max_chars"), DEFAULT_BRIEF_MAX_CHARS
        ),
        "run_stall_seconds": _int_or(
            raw.get("run_stall_seconds"), DEFAULT_RUN_STALL_SECONDS
        ),
        "reconcile_interval_seconds": _int_or(
            raw.get("reconcile_interval_seconds"),
            DEFAULT_RECONCILE_INTERVAL_SECONDS,
        ),
        # False in a profile gateway that serves one outside service: the
        # sweep covers every project on the box, so it belongs in the main
        # gateway, whose settings reach the box's stores.
        "reconcile_in_gateway": raw.get("reconcile_in_gateway", True) is not False,
    }
    _CONFIG_CACHE = out
    return out


def _int_or(value: Any, default: int) -> int:
    try:
        n = int(value)
        return n if n > 0 else default
    except (TypeError, ValueError):
        return default


def _epoch_day(ts: Any) -> str:
    try:
        return _dt.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return "?"


# ---------------------------------------------------------------------------
# §4.1 — toolsets / skills: intersection, never union
# ---------------------------------------------------------------------------

def parse_csv_field(value: Any) -> List[str]:
    """A project's ``toolsets``/``skills`` columns are comma lists."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = str(value).split(",")
    out: List[str] = []
    for item in items:
        s = str(item).strip()
        if s and s not in out:
            out.append(s)
    return out


def parse_skill_field(value: Any) -> List[str]:
    """A project's ``skills`` list, as skill names.

    Grants written before skill names were validated against the loader's
    names may still carry its slash-command form (``/docx-editing``).
    """
    out: List[str] = []
    for item in parse_csv_field(value):
        s = item.lstrip("/").strip()
        if s and s not in out:
            out.append(s)
    return out


def resolve_toolsets(
    requested: Sequence[str], enabled: Sequence[str]
) -> tuple[List[str], List[str]]:
    """``host profile enabled ∩ project requested`` (§4.1 rule 1).

    Returns ``(effective, dropped)``. A name the host profile does not
    enable is dropped — never granted — and the drop must be recorded on
    the run, because a silently narrower run looks like a broken agent.
    Empty ``requested`` means "whatever the host profile normally does".
    """
    if not requested:
        return list(enabled), []
    enabled_set = set(enabled)
    effective = [t for t in requested if t in enabled_set]
    dropped = [t for t in requested if t not in enabled_set]
    return effective, dropped


#: Always-present tool surface for a narrowed card worker — without these
#: the worker cannot even touch its own workspace or ask for help. The
#: floor is intersected with profile-enabled too (§4.1 is never a union):
#: a profile that genuinely lacks ``terminal`` does not get it granted.
#: ``kanban`` guarantees the lifecycle tools (complete/block/comment) are
#: loaded even on configurations where HERMES_KANBAN_TASK's auto-append
#: path changes.
CARD_TOOLSET_FLOOR: tuple[str, ...] = (
    "kanban",
    "file",
    "terminal",
    "clarify",
    "todo",
)


def resolve_card_toolsets(
    requested: Sequence[str], enabled: Sequence[str]
) -> tuple[Optional[List[str]], List[str]]:
    """The tool surface stamped on one run card.

    ``requested`` is the step's declared ``toolsets`` falling back to the
    project's ``toolsets`` column — empty means "no opinion", the worker
    keeps the profile's full surface (``None``). Otherwise the effective
    set is ``enabled ∩ requested`` plus the :data:`CARD_TOOLSET_FLOOR`
    members the profile enables. Returns ``(stamped_or_None, dropped)``.
    """
    if not requested:
        return None, []
    effective, dropped = resolve_toolsets(requested, enabled)
    for floor in CARD_TOOLSET_FLOOR:
        if floor in enabled and floor not in effective:
            effective.append(floor)
    return effective or None, dropped


def resolve_step_model_override(step: dict, assignee: str) -> Optional[str]:
    """Resolve the concrete ``model_override`` to stamp on a step's card.

    An explicit ``step["model_override"]`` wins. Otherwise ``model_tier == "fast"``
    resolves to the assignee profile's configured fast/auxiliary model (if any).
    ``"default"`` / ``"reasoning"`` / unset returns ``None`` so the worker uses
    its profile's primary model.
    """
    explicit = step.get("model_override")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    tier = str(step.get("model_tier") or "").strip().lower()
    if tier == "fast" and assignee:
        try:
            from hermes_cli import profile_capabilities

            card = profile_capabilities.capability_card(assignee, board_conn=None)
            fast = str(card.get("fast_model") or "").strip()
            if fast:
                return fast
        except Exception:  # noqa: BLE001 — fall back to profile primary model
            pass
    return None


def resolve_skills(
    requested: Sequence[str],
    available: Sequence[str],
    max_skills: int = DEFAULT_MAX_SKILLS,
) -> tuple[List[str], List[str], bool]:
    """Skills are prompt bytes: cap + resolve through the host loader
    (§4.1 rule 2). Returns ``(effective, dropped, truncated)``."""
    if not requested:
        return [], [], False
    available_set = set(available)
    kept = [s for s in requested if s in available_set]
    dropped = [s for s in requested if s not in available_set]
    truncated = len(kept) > max_skills
    return kept[:max_skills], dropped, truncated


# ---------------------------------------------------------------------------
# §5.2 — the compiled guidance block
# ---------------------------------------------------------------------------

def compile_guidance(
    project: projects_db.Project,
    *,
    run_no: int,
    outputs: List[dict],
    deliveries_by_output: Dict[str, List[dict]],
    sample_links: List[dict],
    directives: List[dict],
    last_run: Optional[dict] = None,
    cfg: Optional[Dict[str, Any]] = None,
    clarify_lines: Optional[List[str]] = None,
    run_note: Optional[str] = None,
) -> str:
    """Assemble the §5.2 block in its fixed order.

    Hard rules enforced here:
    - empty optional sections are omitted **with their heading**;
    - outputs come before instructions and are never truncated —
      truncation eats the brief, then the directives, then the agreed
      scope (``clarify_lines``) instead;
    - directives are capped, newest first, dated and attributed;
    - the compiled block is capped at ``guidance_max_chars``.
    """
    cfg = cfg or projects_runtime_config()
    lines: List[str] = []

    lines.append(f"## Project: {project.name}")
    lines.append(f"Goal: {project.goal}")
    cadence = "one-off" if project.cadence == "one_off" else "repeatable"
    lines.append(
        f"Run {run_no} · {cadence} · autonomy: {project.autonomy or 'supervised'}"
    )
    dod = (project.definition_of_done or "").strip()
    lines.append(
        f"Definition of done: {dod or 'all required outputs accepted'}"
    )

    brief_lines: List[str] = []
    description = (project.description or "").strip()
    if description:
        limit = cfg["brief_max_chars"]
        if len(description) > limit:
            description = (
                description[:limit].rstrip()
                + f"\n…[truncated — see `hermes projects show {project.slug}` "
                "for the rest]"
            )
        brief_lines = ["", "### Brief", description]

    audience_lines: List[str] = []
    audience = (project.target_audience or "").strip()
    if audience:
        audience_lines = ["", "### Audience", audience]

    output_lines: List[str] = ["", "### Outputs expected of this run"]
    any_output = False
    for out in outputs:
        any_output = True
        deliveries = deliveries_by_output.get(out["id"]) or []
        delivered_run = next(
            (d for d in deliveries if d.get("run_no")), None
        )
        flags: List[str] = []
        if out.get("required"):
            flags.append("required")
        if out.get("recurring"):
            flags.append("recurring")
        suffix = f" ({', '.join(flags)})" if flags else ""
        if delivered_run is not None:
            output_lines.append(
                f"- [x] {out['title']} (delivered run {delivered_run['run_no']})"
            )
        else:
            spec = (out.get("spec") or "").strip()
            spec_part = f" — {spec}" if spec else ""
            output_lines.append(f"- [ ] {out['title']}{spec_part}{suffix}")
    if not any_output:
        output_lines = []

    sample_lines: List[str] = []
    if sample_links:
        sample_lines = ["", "### Samples to match"]
        for link in sample_links:
            label = link.get("label") or link.get("ref")
            sample_lines.append(f"- {label} → {link.get('ref')}")

    scope_lines: List[str] = ["", *clarify_lines] if clarify_lines else []

    directive_lines: List[str] = []
    cap = cfg["guidance_max_directives"]
    active = [d for d in directives if d.get("active")]
    active = active[:cap]  # already newest-first from the store
    if active:
        directive_lines = ["", "### Standing instructions (newest first)"]
        for i, d in enumerate(active, 1):
            directive_lines.append(
                f"{i}. {d['body']} [{d.get('author_user_id') or '?'}, "
                f"{_epoch_day(d.get('created_at'))}]"
            )

    note_lines: List[str] = []
    if run_note and run_note.strip():
        # One-off steering for this run only — never truncated by the cap.
        note_lines = ["", "### This run only", run_note.strip()[:2000]]

    retro_lines: List[str] = []
    if last_run and (last_run.get("retro") or "").strip():
        retro_lines = ["", "### What we learnt last run"]
        score = last_run.get("score_user") or last_run.get("score_self")
        score_part = f" (score: {score}/5)" if score else ""
        note = (last_run.get("score_note") or "").strip()
        note_part = f' — "{note}"' if note else ""
        retro_lines.append(
            f"Run {last_run.get('run_no')}:{score_part}{note_part} "
            f"{last_run['retro'].strip()}"
        )

    # Fixed order: header/brief/audience first, outputs before instructions,
    # samples after outputs, the agreed scope, then directives, then the retro.
    header = lines
    block_parts = [
        "\n".join(header),
        *[
            "\n".join(part)
            for part in (
                brief_lines,
                audience_lines,
                output_lines,
                sample_lines,
                scope_lines,
                directive_lines,
                note_lines,
                retro_lines,
            )
            if part
        ],
    ]
    block = "\n".join(block_parts)

    # Cap: never the outputs list. Eat the brief, then the directives,
    # then the agreed scope.
    limit = cfg["guidance_max_chars"]
    if len(block) > limit and brief_lines:
        over = len(block) - limit
        brief_lines = [
            "",
            "### Brief",
            description[: max(0, len(description) - over)].rstrip()
            + "\n…[truncated to fit the guidance budget]",
        ]
        block = _rejoin(
            header, brief_lines, audience_lines, output_lines,
            sample_lines, scope_lines, directive_lines, note_lines, retro_lines,
        )
    if len(block) > limit and directive_lines:
        while len(block) > limit and len(directive_lines) > 3:
            directive_lines.pop()
        directive_lines.append("…[further standing instructions omitted]")
        block = _rejoin(
            header, brief_lines, audience_lines, output_lines,
            sample_lines, scope_lines, directive_lines, note_lines, retro_lines,
        )
    if len(block) > limit and scope_lines:
        scope_lines = _trim_scope_lines(scope_lines, len(block) - limit)
        block = _rejoin(
            header, brief_lines, audience_lines, output_lines,
            sample_lines, scope_lines, directive_lines, note_lines, retro_lines,
        )
    return block


def _trim_scope_lines(scope_lines: List[str], over: int) -> List[str]:
    """Shed ``over`` chars from the agreed-scope section: Q→A lines go
    newest-first, then the understanding is shortened. A heading left with
    nothing under it is dropped; nothing left at all returns ``[]``."""
    marker = projects_clarify_context.OMITTED_MARKER
    scope_h = projects_clarify_context.SCOPE_HEADING
    qa_heads = (
        projects_clarify_context.CLARIFICATIONS_HEADING,
        projects_clarify_context.PENDING_HEADING,
    )
    target = len("\n".join(scope_lines)) - over
    lines = [ln for ln in scope_lines if ln != marker]
    trimmed = len(lines) != len(scope_lines)

    def _pair_indices() -> List[int]:
        section, found = None, []
        for i, ln in enumerate(lines):
            if ln.startswith("### "):
                section = ln
            elif section in qa_heads and ln.startswith("- "):
                found.append(i)
        return found

    pairs = _pair_indices()
    while pairs and len("\n".join(lines + [marker])) > target:
        del lines[pairs.pop()]
        trimmed = True

    out: List[str] = []
    for j, ln in enumerate(lines):
        if ln in qa_heads:
            nxt = lines[j + 1] if j + 1 < len(lines) else ""
            if not nxt.startswith("- "):
                if out and out[-1] == "":
                    out.pop()
                continue
        out.append(ln)
    if scope_h not in out and not any(ln in qa_heads for ln in out):
        return []
    if trimmed:
        out.append(marker)
    if len("\n".join(out)) > target and scope_h in out:
        i = out.index(scope_h) + 1
        if i < len(out):
            note = "…[truncated to fit the guidance budget]"
            keep = len(out[i]) - (len("\n".join(out)) - target) - len(note)
            out[i] = out[i][: max(0, keep)].rstrip() + note
    return out


def _rejoin(*parts: List[str]) -> str:
    return "\n".join("\n".join(p) for p in parts if p)


# ---------------------------------------------------------------------------
# §7 — playbook instantiation onto the board
# ---------------------------------------------------------------------------

def held_step_keys(steps: Sequence[dict]) -> set:
    """Keys that succeed a ``checkpoint`` step — held until the human
    passes the checkpoint (§7.1)."""
    checkpoints = {s["key"] for s in steps if s.get("checkpoint")}
    return {
        s["key"] for s in steps if set(s.get("depends_on") or []) & checkpoints
    }


_CLONE_REVIEW_RE = re.compile(r"\breview\b.*\bspec\b", re.IGNORECASE)
_CLONE_BUILD_KEYS = ("create-app", "build-from-spec")


def _clone_review_keys(steps: Sequence[dict]) -> set:
    return {
        s["key"] for s in steps
        if s["key"] == "review-spec" or _CLONE_REVIEW_RE.search(str(s.get("title") or ""))
    }


def clone_link_holds(
    project: projects_db.Project, steps: Sequence[dict], status_by_key: Dict[str, str]
) -> tuple:
    """``(held step keys, undecided links)`` for a project that clones a web app.

    The build must not start before an owner or admin has decided what
    links that cannot be copied as-is do (Needs you). No autonomy level or Continue
    waives this. While "Review spec" is unfinished its successors are held
    too, because the spec, and so the open questions, may not exist yet.
    """
    review = _clone_review_keys(steps)
    held = {s["key"] for s in steps if set(s.get("depends_on") or []) & review}
    if not review:
        held = {s["key"] for s in steps if s["key"] in _CLONE_BUILD_KEYS}
    if not held:
        return set(), []
    from hermes_cli.app_clone_links import pending_link_decisions
    from hermes_cli.app_clone_store import AppCloneStore, app_clones_db_path

    if not app_clones_db_path().exists():
        return set(), []
    store = AppCloneStore()
    clones = [
        c
        for ref in (project.slug, project.id)
        for c in store.list(project=ref, limit=500)
        if c.status not in ("declined", "failed", "expired")
    ]
    if not clones:
        return set(), []
    pending = [link for c in clones for link in pending_link_decisions(c)]
    if pending or any(status_by_key.get(k) not in (None, "done", "archived") for k in review):
        return held, pending
    return set(), []


def undecided_clone_links(
    project: projects_db.Project, steps: Sequence[dict], status_by_key: Dict[str, str]
) -> List[dict]:
    """Links that stop a Continue: undecided ones, once "Review spec" is up for review
    and its successors have not started."""
    review = _clone_review_keys(steps)
    if not any(status_by_key.get(k) in ("done", "blocked") for k in review):
        return []
    held, pending = clone_link_holds(project, steps, status_by_key)
    return pending if any(status_by_key.get(k) == "triage" for k in held) else []


def checkpoint_wait_info(
    conn, project: projects_db.Project, run: dict, cards: List[dict]
) -> Optional[dict]:
    """Which checkpoint is holding this run right now, if any (§7.1).

    A supervised run whose checkpoint step(s) are done while their
    successors still sit in triage is held on the human's continue — the
    row itself keeps saying ``running`` (nothing turns it to ``waiting``
    when a checkpoint card finishes), so both *whether* it's held and
    *which* card is causing it are derived here from the playbook + board
    state, never stored. ``cards`` is the run's own card list, each with
    at least ``step_key``, ``task_id``, ``status``, ``title`` — the same
    shape ``_run_payload`` (projects_api.py) and the reconcile sweep
    already build.

    Returns ``None`` when nothing is currently held, otherwise the
    checkpoint card (the one a human needs to look at) plus every
    successor step still waiting on it — a playbook can chain more than
    one checkpoint, though one is the common case.
    """
    if run.get("status") not in ("running", "waiting") or not cards:
        return None
    if (getattr(project, "autonomy", None) or "supervised") != "supervised":
        return None
    playbook = projects_db.get_playbook(conn, project.id, rev=run.get("playbook_rev"))
    steps = (playbook or {}).get("steps") or []
    held = held_step_keys(steps)
    if not held:
        return None
    checkpoints = {s["key"] for s in steps if s.get("checkpoint")}
    deps_of = {s["key"]: set(s.get("depends_on") or []) for s in steps}
    status_of = {c.get("step_key"): c.get("status") for c in cards}
    task_of = {c.get("step_key"): c.get("task_id") for c in cards}
    title_of = {c.get("step_key"): c.get("title") for c in cards}
    # A held successor is waiting *right now* iff its OWN gating
    # checkpoint(s) are done — an EARLIER regression here checked whether
    # every checkpoint anywhere in the playbook was done before
    # considering anything held, so a playbook with two checkpoints (this
    # project's) had its first, already-finished checkpoint's hold masked
    # by the second, still-open one — the run looked "not held" and got
    # auto-failed as stale a second time even though a card was
    # genuinely, correctly waiting on a human (2026-09-14 recurrence).
    held_now = [
        key
        for key in held
        if status_of.get(key) == "triage"
        and (gating := deps_of.get(key, set()) & checkpoints)
        and all(status_of.get(c) == "done" for c in gating)
    ]
    # A checkpoint card can itself be the thing waiting on a human:
    # `blocked` is the deliberate review-required handoff the worker
    # prompt teaches (sticky until an operator unblocks it), and a
    # checkpoint still in `triage` after its own deps settled is awaiting
    # approval to start. Same hold, different shape — without it the
    # stale-run sweep auto-fails a correctly paused run (found in
    # production 2026-10-02: the review checkpoint blocked for human
    # review, the run was auto-failed two hours later mid-wait, and every
    # card then completed under a "failed" run).
    engaged = sorted(
        key
        for key in checkpoints
        if status_of.get(key) == "blocked"
        or (
            status_of.get(key) == "triage"
            and all(
                status_of.get(d) in ("done", "archived")
                for d in deps_of.get(key, set())
            )
        )
    )
    if not held_now and not engaged:
        return None
    # The specific checkpoint step(s) gating the currently-held successors
    # — the thing a human actually needs to go look at.
    causing = sorted(
        set(engaged)
        | {
            dep
            for key in held_now
            for dep in deps_of.get(key, set())
            if dep in checkpoints
        }
    )
    held_keys = sorted(
        set(held_now)
        | {
            key
            for key in held
            for dep in engaged
            if dep in deps_of.get(key, set())
            and status_of.get(key) not in ("done", "archived", "failed", "cancelled")
        }
    )
    step_of = {s["key"]: s for s in steps}
    checkpoint_key = causing[0] if causing else None
    checkpoint_step = step_of.get(checkpoint_key) if checkpoint_key else None
    raw_gate_name = (checkpoint_step or {}).get("gate_name")
    gate_name = (
        raw_gate_name.strip()
        if isinstance(raw_gate_name, str) and raw_gate_name.strip()
        else None
    )
    raw_gate_criteria = (checkpoint_step or {}).get("gate_criteria")
    gate_criteria = (
        raw_gate_criteria.strip()
        if isinstance(raw_gate_criteria, str) and raw_gate_criteria.strip()
        else None
    )
    return {
        "checkpoint_step_key": checkpoint_key,
        "checkpoint_step_keys": causing,
        "checkpoint_task_id": task_of.get(checkpoint_key),
        "checkpoint_title": title_of.get(checkpoint_key),
        "gate_name": gate_name,
        "gate_criteria": gate_criteria,
        "held_step_keys": held_keys,
        "held_task_ids": [task_of[k] for k in held_keys if task_of.get(k)],
    }


def run_awaits_continue(conn, project, run: dict, cards: List[dict]) -> bool:
    """Cheap boolean form of :func:`checkpoint_wait_info` — what the run
    page's existing ``awaiting_continue`` flag has always meant."""
    return checkpoint_wait_info(conn, project, run, cards) is not None


def host_profile_name(pconn, project_id: str) -> Optional[str]:
    profiles = projects_db.get_project_profiles(pconn, project_id)
    for p in profiles:
        if p.get("role") == "host":
            return p["profile"]
    return profiles[0]["profile"] if profiles else None


def check_step_assignees(pconn, project: projects_db.Project, steps: Sequence[dict]) -> None:
    """Raise ``ValueError`` when a card step names a profile the project
    does not have — a bad playbook stalls visibly instead of running under
    a surprise profile (§7.1). Checked before any card is written."""
    profile_names = {
        p["profile"] for p in projects_db.get_project_profiles(pconn, project.id)
    }
    host = host_profile_name(pconn, project.id)
    for step in steps:
        if step.get("mode") == "inline":
            continue
        assignee = step.get("assignee") or host
        if assignee and profile_names and assignee not in profile_names:
            raise ValueError(
                f"step {step['key']!r}: assignee {assignee!r} is not one of "
                f"the project's profiles {sorted(profile_names)}"
            )


class AssigneeNotAccessible(ValueError):
    """A plan names a profile the project lacks and the approver cannot
    access, so approving it may not attach that profile (FG-34)."""


def plan_profiles_to_attach(
    pconn, project: projects_db.Project, steps: Sequence[dict], accessible: Sequence[str]
) -> List[str]:
    """The profiles ``steps`` assign that ``project`` lacks, all of which
    the approver can access (``accessible``); raises
    :class:`AssigneeNotAccessible` naming the first one they cannot."""
    attached = {
        p["profile"] for p in projects_db.get_project_profiles(pconn, project.id)
    }
    host = host_profile_name(pconn, project.id)
    allowed = set(accessible)
    missing: List[str] = []
    for step in steps:
        if step.get("mode") == "inline":
            continue
        name = step.get("assignee") or host
        if not name or name in attached or name in missing:
            continue
        if name not in allowed:
            raise AssigneeNotAccessible(
                f"step {step.get('key')!r} is assigned to profile {name!r}, which "
                "is not part of this project and which you cannot access — "
                "assign the step to another profile, or ask a box admin to "
                "add the profile to the project"
            )
        missing.append(name)
    return missing


def attach_plan_profiles(
    pconn,
    project: projects_db.Project,
    steps: Sequence[dict],
    *,
    accessible: Sequence[str],
    added_by: Optional[str],
) -> List[str]:
    """Attach every profile ``steps`` assign that ``project`` lacks, as the
    approver ``added_by`` (FG-34 decision 1). Checks all of them first, so
    an inaccessible one (:class:`AssigneeNotAccessible`) attaches nothing.
    Returns the names attached. Runs before :func:`check_step_assignees`."""
    names = plan_profiles_to_attach(pconn, project, steps, accessible)
    for name in names:
        projects_db.add_project_profile(
            pconn, project_id=project.id, profile=name, role="member",
            added_by=added_by,
        )
    return names


_ASSIGNMENT_EVENT = "assignment"


def record_card_assignment(bconn, task_id: str, assignment: dict) -> None:
    """Store a card's C-3 assignment fields (FG-34) as a task event; the
    latest one is the card's current ``assignment``."""
    kanban_db.append_event(bconn, task_id, _ASSIGNMENT_EVENT, assignment)


def card_assignment(events: Sequence[Any]) -> Optional[dict]:
    """The latest assignment record among a card's ``events``, or ``None``
    for a card written before FG-34 (or by hand)."""
    for event in reversed(list(events)):
        if event.kind == _ASSIGNMENT_EVENT and isinstance(event.payload, dict):
            return dict(event.payload)
    return None


def mark_card_assignment_manual(
    bconn, task_id: str, *, prior_assignee: Optional[str], assignee: Optional[str]
) -> Optional[dict]:
    """A person changed the card's assignee: if the planner (or its
    fallback) had picked it, record the hand edit. A card without an
    assignment record is left exactly as it was. Returns the new record."""
    if (prior_assignee or None) == (assignee or None):
        return None
    current = card_assignment(kanban_db.list_events(bconn, task_id))
    if current is None:
        return None
    updated = projects_db.manual_assignment(
        {k: v for k, v in current.items() if k != "assignee"},
        current.get("assignee") or prior_assignee,
    )
    updated = {"assignee": assignee, **updated}
    record_card_assignment(bconn, task_id, updated)
    return updated


def card_outputs_section(
    project: projects_db.Project, outputs: Sequence[dict], *, last_step: bool
) -> str:
    """The project's declared outputs and how to deliver one, for a card's
    body. A card worker never sees the run's guidance block, and a file it
    made only counts as an output once it is delivered — without this the
    run closes ``no_output`` on files nobody linked."""
    if not outputs:
        return ""
    lines = ["## Project outputs"]
    for out in outputs:
        spec = (out.get("spec") or "").strip()
        flags = "required" if out.get("required") else "optional"
        lines.append(
            f"- `{out['id']}` {out['title']}"
            + (f" — {spec}" if spec else "")
            + f" ({flags})"
        )
    if last_step:
        lines.append(
            "This is the last step of the run: before you complete, deliver "
            "the file (or link) for every output above that this run produced."
        )
    else:
        lines.append(
            "If this step makes the final file for one of these outputs, "
            "deliver it before you complete."
        )
    lines.append(
        f"Deliver with: `hermes projects outputs {project.slug} deliver "
        "<output-id> --ref <absolute path or download URL>` — one call per "
        "file. Listing a file in kanban_complete artifacts does not deliver it."
    )
    return "\n".join(lines)


RUN_CONTEXT_MAX_CHARS = 5000
_RUN_CONTEXT_PLAN_CHARS = 3000
_RUN_CONTEXT_NOTE_CHARS = 1000
_RUN_CONTEXT_HANDOFF_CHARS = 1200
_RUN_CONTEXT_MAX_DIRECTIVES = 10
_RUN_CONTEXT_LOOKBACK_RUNS = 5


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n…[truncated]"


def previous_step_handoffs(
    pconn, bconn, *, project_id: str, run_no: int
) -> Dict[str, Tuple[int, str]]:
    """``step_key -> (run_no, summary)``: the newest completed handoff each
    step left in one of the last few runs before ``run_no``."""
    found: Dict[str, Tuple[int, str]] = {}
    earlier = [
        r for r in projects_db.list_project_runs(
            pconn, project_id, limit=_RUN_CONTEXT_LOOKBACK_RUNS + 1
        )
        if int(r["run_no"]) < int(run_no)
    ][:_RUN_CONTEXT_LOOKBACK_RUNS]
    for prev in earlier:
        for rc in projects_db.get_run_cards(pconn, prev["id"]):
            key = rc.get("step_key")
            if not key or key in found:
                continue
            done = [
                r for r in kanban_db.list_runs(bconn, rc["task_id"])
                if r.outcome == "completed" and (r.summary or "").strip()
            ]
            if done:
                done.sort(key=lambda r: r.ended_at or r.started_at or 0)
                found[key] = (int(prev["run_no"]), done[-1].summary.strip())
    return found


def run_context_section(
    *,
    playbook_body: str,
    run_note: Optional[str],
    directives: Sequence[dict],
    handoff: Optional[Tuple[int, str]] = None,
) -> str:
    """What every card of a run shares, for the card's body: a fresh worker
    sees only its card, so without this it re-discovers the plan's paths and
    rules on its own. Fixed when the card is written, never refreshed."""
    parts: List[str] = []
    note = _clip(run_note or "", _RUN_CONTEXT_NOTE_CHARS)
    if note:
        parts.append(f"### This run only\n{note}")
    plan = _clip(playbook_body, _RUN_CONTEXT_PLAN_CHARS)
    if plan:
        parts.append(f"### The plan\n{plan}")
    active = [d for d in directives if d.get("active")][:_RUN_CONTEXT_MAX_DIRECTIVES]
    if active:
        parts.append(
            "### Standing instructions (newest first)\n"
            + "\n".join(f"{i}. {d['body'].strip()}" for i, d in enumerate(active, 1))
        )
    if handoff:
        prev_no, summary = handoff
        parts.append(
            f"### This step's handoff in run {prev_no}\n"
            "_What the previous run learnt here — reuse it, re-verify what "
            "may have changed._\n"
            + _clip(summary, _RUN_CONTEXT_HANDOFF_CHARS)
        )
    if not parts:
        return ""
    return _clip(
        "## Run context\n"
        "_Shared by every card of this run. Use it instead of searching for "
        "paths, scripts or rules._\n\n" + "\n\n".join(parts),
        RUN_CONTEXT_MAX_CHARS,
    )


_MATCH_STOPWORDS = frozenset(
    "a an and the of for per to in on by with from at or each all every "
    "file files output outputs final copy version working draft repro".split()
)


def _match_words(text: str) -> set:
    words = re.findall(r"[a-z]+|\d+", (text or "").lower())
    return {w for w in words if len(w) >= 2 and not w.isdigit()} - _MATCH_STOPWORDS


def auto_deliver_run_files(pconn, bconn, *, project: projects_db.Project, run: dict) -> List[str]:
    """Link the files the run's last cards reported to the outputs nobody
    delivered this run, when the match is unambiguous: a file is delivered
    to an output when its name shares a word with that output's title and
    with no other undelivered output's title. Notes and logs are skipped.
    Returns the new delivery ids; never raises."""
    try:
        return _auto_deliver_run_files(pconn, bconn, project=project, run=run)
    except Exception:  # noqa: BLE001 — closing the run must never fail on this
        log.warning(
            "projects: auto-delivery failed for %s run %s",
            project.slug, run.get("run_no"), exc_info=True,
        )
        return []


def _auto_deliver_run_files(pconn, bconn, *, project, run) -> List[str]:
    from hermes_cli import projects_outputs_api as outputs_api

    delivered = {
        d["output_id"]
        for d in projects_db.get_output_deliveries(pconn, run_id=run["id"])
    }
    open_outputs = [
        o for o in projects_db.get_project_outputs(pconn, project.id)
        if o["id"] not in delivered
    ]
    if not open_outputs:
        return []
    card_ids = [rc["task_id"] for rc in projects_db.get_run_cards(pconn, run["id"])]
    in_run = set(card_ids)
    parents = {
        tid for tid in card_ids
        for child in kanban_db.child_ids(bconn, tid) if child in in_run
    }
    board = project.board_slug or None
    title_words = {o["id"]: _match_words(o["title"]) for o in open_outputs}
    made: List[str] = []
    for tid in card_ids:
        if tid in parents:
            continue
        task = kanban_db.get_task(bconn, tid)
        if task is None or task.status != "done":
            continue
        roots = outputs_api._managed_roots(task, board)
        for f in outputs_api._claimed_files(task, kanban_db.list_runs(bconn, tid)):
            name = os.path.basename(f["path"])
            if outputs_api.classify(name, attached=False) == "note":
                continue
            stem = name.rsplit(".", 1)[0]
            words = _match_words(stem)
            hits = [oid for oid, tw in title_words.items() if words & tw]
            if len(hits) != 1:
                continue
            found = outputs_api._served_or_kept(f["path"], task, roots)
            if found is None:
                continue
            try:
                link_kind, link_ref = outputs_api.retain_delivery(
                    project, "workspace", str(found), task_id=tid
                )
            except ValueError:
                continue
            made.append(projects_db.record_output_delivery(
                pconn,
                output_id=hits[0],
                run_id=run["id"],
                task_id=tid,
                link_kind=link_kind,
                link_ref=link_ref,
                profile=task.assignee,
                label=name,
                note=(
                    f"Linked automatically when run {run.get('run_no')} "
                    "closed: the file name matches this output."
                ),
            ))
            projects_db.update_project_output(pconn, hits[0], status="delivered")
    return made


def app_source_dir(slug: str) -> str:
    """Where ``hermes tool new`` puts a local app's source."""
    from hermes_constants import get_hermes_home

    return str(get_hermes_home() / "tools" / slug)


def card_app_section(slug: str) -> str:
    """The card-body rules for a step that works in local app ``slug``."""
    return (
        f"**App:** this card works in the local app `{slug}`; its source "
        f"(`{app_source_dir(slug)}`) is your workspace. Work and commit on its "
        "`dev` branch: builds use only committed code. Tables and seed data "
        "are SQL files in `supabase/migrations/`; "
        f"`hermes tool build {slug}` applies them to the app's own database, "
        "so never ask for or look for a database URL, password or token. "
        f"Done when `npm ci && npm run check` passes and `hermes tool build {slug}` "
        f"succeeds; the preview is at `/apps-dev/{slug}`. A SQL file or a "
        "spec on its own does not deliver the app."
    )


def instantiate_run_cards(
    bconn,
    pconn,
    *,
    project: projects_db.Project,
    run_id: str,
    run_no: int,
    steps: Sequence[dict],
    created_by: str,
    card_toolsets: Optional[Dict[str, List[str]]] = None,
    owner_user_id: Optional[str] = None,
    playbook_body: str = "",
    run_note: Optional[str] = None,
) -> Dict[str, Any]:
    """Write every step as a card carrying ``project_id`` + parent links,
    then record the run → card mapping (§7.1). Cards are always CREATED in
    ``triage`` — promotion is a separate, autonomy-aware step — and never
    ``ready``/``running`` at creation (the store would refuse it anyway).

    ``card_toolsets`` maps step keys to the tool surface already resolved
    for that card (see :func:`resolve_card_toolsets`); absent or a missing
    key means the worker gets the assignee profile's full CLI surface.

    ``owner_user_id`` is the person each card's worker runs for; it defaults
    to ``created_by``.

    Returns ``{"cards": {step_key: task_id}, "inline": [step, ...]}``.
    """
    card_ids: Dict[str, str] = {}
    inline_steps: List[dict] = []
    check_step_assignees(pconn, project, steps)
    host = host_profile_name(pconn, project.id)
    outputs = projects_db.get_project_outputs(pconn, project.id)
    depended_on = {d for s in steps for d in (s.get("depends_on") or [])}
    directives = projects_db.list_project_directives(pconn, project.id)
    handoffs = previous_step_handoffs(
        pconn, bconn, project_id=project.id, run_no=run_no
    )

    for step in steps:
        if step.get("mode") == "inline":
            inline_steps.append(step)
            continue
        assignee = step.get("assignee") or host
        body = step.get("body") or ""
        outputs_note = card_outputs_section(
            project, outputs, last_step=step["key"] not in depended_on
        )
        context_note = run_context_section(
            playbook_body=playbook_body,
            run_note=run_note,
            directives=directives,
            handoff=handoffs.get(step["key"]),
        )
        model_override = resolve_step_model_override(step, assignee)
        app = step.get("app")
        if app:
            body = f"{body}\n\n{card_app_section(app)}".strip()
        tid = kanban_db.create_task(
            bconn,
            title=step["title"],
            body=(
                f"{body}\n\n(project: {project.slug} · run {run_no} · "
                f"step `{step['key']}`)"
                + (f"\n\n{outputs_note}" if outputs_note else "")
                + (f"\n\n{context_note}" if context_note else "")
            ).strip(),
            assignee=assignee,
            created_by=created_by,
            triage=True,
            board=project.board_slug or None,
            project_id=project.id,
            owner_user_id=owner_user_id or created_by,
            visibility="shared",
            toolsets=(card_toolsets or {}).get(step["key"]),
            model_override=model_override,
            **({"workspace_kind": "dir", "workspace_path": app_source_dir(app)} if app else {}),
        )
        card_ids[step["key"]] = tid
        assignment = projects_db.step_assignment(step)
        if assignment:
            record_card_assignment(bconn, tid, {"assignee": assignee, **assignment})

    for step in steps:
        if step.get("mode") == "inline":
            continue
        child = card_ids[step["key"]]
        for dep in step.get("depends_on") or []:
            parent = card_ids.get(dep)
            if parent:
                kanban_db.link_tasks(bconn, parent_id=parent, child_id=child)

    for key, tid in card_ids.items():
        projects_db.link_run_card(pconn, run_id, tid, step_key=key)

    return {"cards": card_ids, "inline": inline_steps}


def _run_in_flight(bconn, task_ids: Sequence[str]) -> int:
    """This run's cards in ``running`` + ``ready`` — what ``max_in_progress``
    caps. Per run, so one busy run never holds a concurrent run back."""
    if not task_ids:
        return 0
    placeholders = ",".join("?" for _ in task_ids)
    row = bconn.execute(
        f"SELECT COUNT(*) FROM tasks WHERE id IN ({placeholders}) "
        "AND status IN ('running', 'ready')",
        list(task_ids),
    ).fetchone()
    return int(row[0])


def promote_run_cards(
    bconn,
    pconn,
    *,
    project: projects_db.Project,
    run_id: str,
    steps: Sequence[dict],
    autonomy: str,
    held: set,
    force_held: bool = False,
    keep_held: frozenset = frozenset(),
) -> List[str]:
    """Move this run's triage cards to ``todo`` per §4.

    - ``manual``: nothing is ever promoted by a run — a human holds every
      gate. There is no path that silently promotes a manual project.
    - ``supervised``: steps not held by a checkpoint are promoted; the
      checkpoint's successors wait for an explicit continue.
    - ``autonomous``: every step (checkpoints still raise an approval on
      completion — autonomy never waives FG-10).

    ``force_held`` is set by the human "continue" act, which passes the
    checkpoint and releases its successors. ``keep_held`` names held steps
    that stay held even then: successors of a checkpoint the human has not
    reviewed yet (:func:`continue_run`).

    A card the board's unblock-loop breaker parked in ``triage``
    (:func:`kanban_db.is_block_loop_parked`) is never promoted here in any
    autonomy mode: it re-blocked for the same cause until the breaker gave
    up, and re-queueing it only starts the same loop again. It waits for a
    person (and the re-plan, :func:`handle_parked_cards`). The human
    ``force_held`` acts (Continue, Resume) do release it, clearing the loop
    counter (:func:`kanban_db.release_parked_task`).

    The ``max_in_progress`` cap is enforced here — the project's own
    promotion step, never by patching the shared dispatcher: count this
    run's cards in running + ready, promote at most up to the cap. The cap
    is per run; concurrent runs each get their own.

    Candidate order matters when the cap is narrower than the playbook:
    ``get_run_cards()`` has no natural order (SQLite returns
    ``project_run_cards`` rows by primary key, i.e. by ``task_id`` — random
    relative to the playbook). Promoting whichever triage card happens to
    sort first can pick a step whose own dependency was never promoted,
    which then can never reach ``ready`` — deadlocking the run on a step
    that is not even the one blocking progress, while the real
    dependency-free root never gets a turn (found in production, 2026-09).
    So candidates are (a) split into dependency-satisfied vs. not, ready
    ones first, and (b) ordered by playbook position as the deterministic
    tie-break within each group, instead of by the incidental DB order.
    """
    if autonomy == "manual":
        return []
    by_key = {s["key"]: s for s in steps if s.get("mode") != "inline"}
    run_cards = projects_db.get_run_cards(pconn, run_id)
    key_of = {rc["task_id"]: rc.get("step_key") for rc in run_cards}

    cap = project.max_in_progress
    room = None
    if cap:
        room = max(0, int(cap) - _run_in_flight(bconn, list(key_of.keys())))
        if room == 0:
            return []

    task_ids = list(key_of.keys())
    status_by_task: Dict[str, str] = {}
    if task_ids:
        placeholders = ",".join("?" for _ in task_ids)
        rows = bconn.execute(
            f"SELECT id, status, block_recurrences FROM tasks "
            f"WHERE id IN ({placeholders})",
            task_ids,
        ).fetchall()
        status_by_task = {row["id"]: row["status"] for row in rows}
        parked = {row["id"] for row in rows if kanban_db.is_block_loop_parked(row)}
    else:
        parked = set()
    # A step key can have a superseded (archived) card next to the live one
    # after an automatic re-plan; the live card's status is the step's.
    status_by_key: Dict[str, str] = {}
    for tid, status in status_by_task.items():
        key = key_of.get(tid)
        if key and (status != "archived" or key not in status_by_key):
            status_by_key[key] = status

    def _deps_satisfied(step_key: str) -> bool:
        step = by_key.get(step_key)
        deps = (step.get("depends_on") if step else None) or []
        return all(status_by_key.get(dep) == "done" for dep in deps)

    link_held, undecided_links = clone_link_holds(project, steps, status_by_key)
    if force_held and not undecided_links:
        link_held = set()  # Continue releases a blocked review card right after this

    eligible: List[tuple] = []
    for rc in run_cards:
        key = key_of.get(rc["task_id"]) or rc.get("step_key")
        if key is None or key not in by_key:
            continue
        if key in held and (not force_held or key in keep_held):
            continue
        if key in link_held:
            continue
        if status_by_task.get(rc["task_id"]) != "triage":
            continue
        if rc["task_id"] in parked and not force_held:
            continue
        eligible.append((rc["task_id"], key))

    order_index = {s["key"]: i for i, s in enumerate(steps)}
    eligible.sort(key=lambda pair: order_index.get(pair[1], len(steps)))
    eligible.sort(key=lambda pair: 0 if _deps_satisfied(pair[1]) else 1)

    promoted: List[str] = []
    for task_id, _key in eligible:
        if room is not None and len(promoted) >= room:
            break
        if task_id in parked:
            if kanban_db.release_parked_task(bconn, task_id, actor="human"):
                promoted.append(task_id)
        elif kanban_db.specify_triage_task(bconn, task_id):
            promoted.append(task_id)
    return promoted


# ---------------------------------------------------------------------------
# §6.1 — deliveries, outcome and closure
# ---------------------------------------------------------------------------

def derive_run_outcome(
    pconn, *, project_id: str, run_id: str
) -> tuple[str, str]:
    """Machine-set outcome on close (§6.1 table), from deliveries."""
    outputs = projects_db.get_project_outputs(pconn, project_id)
    deliveries = projects_db.get_output_deliveries(pconn, run_id=run_id)
    delivered_ids = {d["output_id"] for d in deliveries}
    required = [o for o in outputs if o.get("required")]
    required_done = [o for o in required if o["id"] in delivered_ids]
    if required:
        if len(required_done) == len(required):
            return "delivered", (
                f"all {len(required)} required output(s) delivered"
            )
        if required_done:
            missing = ", ".join(
                o["title"] for o in required if o["id"] not in delivered_ids
            )
            return "partial", (
                f"delivered {len(required_done)} of {len(required)} "
                f"required output(s); missing: {missing}"
            )
        return "no_output", (
            "run completed but delivered no required output — the outputs "
            "exist to record that; deliver them or drop them"
        )
    if delivered_ids:
        return "delivered", f"{len(delivered_ids)} output(s) delivered"
    return "done", "no outputs were expected of this run"


def close_run(
    pconn,
    *,
    run: dict,
    status: str = "done",
    summary: Optional[str] = None,
    error: Optional[str] = None,
    outcome: Optional[str] = None,
) -> dict:
    """Close a run: terminal status + outcome; the spawn-time toolset
    prelude in ``summary`` survives an agent-supplied summary."""
    if outcome is None and status == "done":
        _, outcome = derive_run_outcome(pconn, project_id=run["project_id"], run_id=run["id"])
    prelude = (run.get("summary") or "").strip()
    merged = None
    if summary:
        merged = f"{prelude}\n\n{summary}".strip() if prelude else summary
    elif prelude:
        merged = prelude
    projects_db.close_project_run(
        pconn, run["id"], status=status, outcome=outcome,
        summary=merged, error=error,
    )
    closed = projects_db.get_project_run_by_id(pconn, run["id"])
    if status == "failed" and closed is not None:
        # A failed task closes the to-do it was started from (Start task).
        from hermes_cli import todo_task

        todo_task.on_run_closed(closed)
    if closed is not None and status != "cancelled":
        try:
            from hermes_cli import projects_schedule

            projects_schedule.maybe_raise_schedule_resume(pconn, run=closed)
        except Exception:
            log.debug("projects: schedule_resume check failed", exc_info=True)
    _expire_closed_run_approvals(pconn, closed)
    return closed


# ---------------------------------------------------------------------------
# The run's human seams: approvals (FG-10) and cost (C8 ledger)
# ---------------------------------------------------------------------------

def _approval_store(app_store, *, config):
    """Seam over the FG-10 store construction so the default is testable."""
    from hermes_cli.human_comms import NotificationStore

    return NotificationStore(app_store, config=config)


async def _push_approval(*, title: str, body: str, url: str, tag: str) -> None:
    """Best-effort Web Push for a just-raised approval (§7.1/§12).

    The in-app notification bell already has the item the moment
    ``store.create`` returns — this is the *courtesy* that means a person
    doesn't have to have the app open to find out. Reuses the app
    platform's existing push sender (VAPID keys + device subscriptions
    already live there for chat delivery); a missing/unconfigured plugin,
    no enrolled devices, or a transport failure is never an error here —
    the approval itself is already durably stored either way.
    """
    try:
        from plugins.platforms.app.push import send_push
    except Exception:
        return  # the app platform plugin isn't installed on this box
    try:
        await send_push(tag, title=title, body=body, url=url)
    except Exception:
        log.debug("projects: push notification for %r failed", tag, exc_info=True)


#: Every run approval's dedupe key starts with this (``needs_you.parse_project_key``).
RUN_APPROVAL_PREFIX = "proj:"

_ENDED_RUN_STATUSES = ("done", "failed", "cancelled")


def run_approval_key(
    slug: str, run_no: Any, kind: str, suffix: Optional[str] = None
) -> str:
    """``proj:<slug>:run:<n>:<kind>[:<suffix>]`` — one hold of one run."""
    key = f"{RUN_APPROVAL_PREFIX}{slug}:run:{run_no}:{kind}"
    return f"{key}:{suffix}" if suffix else key


async def _open_approval_store():
    from hermes_cli.config import load_config
    from hermes_cli.datastore import get_store

    resolved = load_config() or {}
    app_store = get_store("supabase-app", "prod", config=resolved)
    store = _approval_store(app_store, config=resolved)
    await store.initialize()
    return store


def _run_coroutine(make: Callable[[], Any]) -> Any:
    """Run ``make()`` to completion from sync code, even on an event-loop thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(make())
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(make())).result()


def raise_approval(
    project: projects_db.Project,
    run: dict,
    reason: str,
    *,
    kind: str = "checkpoint",
    dedupe_suffix: Optional[str] = None,
    url: Optional[str] = None,
    title: Optional[str] = None,
) -> None:
    """Checkpoint / budget-stop approval through the shipped FG-10 surface,
    with a best-effort push notification alongside it.

    Raised with ``reversible=False`` so C6 never auto-answers it (§4: a
    supervised run holds until a human passes the checkpoint). There is no
    fail-open on the *approval* itself — a swallowed approval is worse
    than a failed start, so a store failure logs at ERROR and propagates.
    The push is a courtesy on top and never raises: a person who never
    enrolled a device (or is offline) still has the durable approval row
    and the run page itself, which is why §12's UI must never depend on
    the push having been delivered.

    ``dedupe_suffix`` distinguishes more than one hold of the same
    ``kind`` within a run (e.g. a playbook with two checkpoints) — without
    it every hold of that kind in the run collapses onto one dedupe key.
    ``url`` is the deep link the push opens straight into; defaults to the
    run's own page.
    """
    target = project.owner_user_id
    if not target:
        raise RuntimeError(
            f"project '{project.slug}' has no owner_user_id — cannot raise "
            "a run approval"
        )
    run_no = run.get("run_no")
    link = url or f"/projects/{project.slug}/runs/{run_no}"
    dedupe_key = run_approval_key(project.slug, run_no, kind, dedupe_suffix)
    approval_title = title or f"Project '{project.name}' run {run_no} needs you ({kind})"

    async def _raise() -> None:
        store = await _open_approval_store()
        result = await store.create(
            kind="approval",
            target_user_id=target,
            title=approval_title,
            body=reason,
            reversible=False,
            dedupe_key=dedupe_key,
        )
        # A re-raise onto an already-pending item is not a new event — the
        # human already has one notification for it; pushing again would
        # just be noise for something they haven't acted on yet.
        if getattr(result, "created", True):
            await _push_approval(title=approval_title, body=reason, url=link, tag=dedupe_key)

    try:
        asyncio.run(_raise())
    except Exception:
        log.error(
            "projects: approval NOT raised for %s run %s (%s) — the "
            "approval surface failed; refusing to continue silently",
            project.slug, run.get("run_no"), reason, exc_info=True,
        )
        raise


def _run_approval_is_stale(pconn, parsed: dict, board, memo: dict) -> bool:
    """Whether the hold one run approval asks about is gone.

    Each kind is held by something on the run or its board; once that
    clears the approval is a question nobody can answer any more:

    - any kind: the project or run no longer exists, or the run ended
      (``stalled_run`` is the exception — it *reports* the run's failure, so
      it lasts while the run stays failed, and goes once it is resumed);
    - ``budget``: the run is no longer ``waiting`` on its budget stop;
    - ``checkpoint``: its step no longer holds the run (the un-suffixed
      "this run has checkpoints" notice from older versions always yields
      to the live per-step one);
    - ``waiting_on_you``: the card no longer waits on a person.

    A card or card list that cannot be found on the board opened for the
    project (it moved boards) keeps the approval: unknown is not gone.
    """
    slug, run_no, kind, suffix = (
        parsed["slug"], parsed["run_no"], parsed["kind"], parsed["suffix"],
    )
    projects = memo.setdefault("projects", {})
    if slug not in projects:
        projects[slug] = projects_db.get_project(pconn, slug)
    project = projects[slug]
    if project is None:
        return True
    runs = memo.setdefault("runs", {})
    if (slug, run_no) not in runs:
        runs[(slug, run_no)] = projects_db.get_project_run(pconn, project.id, run_no)
    run = runs[(slug, run_no)]
    if run is None:
        return True
    status = run.get("status")
    if kind == "stalled_run":
        return status != "failed"
    if status in _ENDED_RUN_STATUSES:
        return True
    if kind == "budget":
        return status != "waiting"
    if kind == "checkpoint":
        waits = memo.setdefault("checkpoints", {})
        if (slug, run_no) not in waits:
            cards = run_cards_brief(pconn, board(project), run)
            if not any(c.get("status") for c in cards):
                waits[(slug, run_no)] = None
            else:
                info = checkpoint_wait_info(pconn, project, run, cards)
                waits[(slug, run_no)] = set(
                    (info or {}).get("checkpoint_step_keys") or ()
                )
        holding = waits[(slug, run_no)]
        return holding is not None and suffix not in holding
    if kind == "waiting_on_you" and suffix:
        task = kanban_db.get_task(board(project), suffix)
        return task is not None and not _is_human_wait(task)
    return False


def stale_run_approval_keys(pconn, keys: Iterable[str], *, bconn=None) -> set:
    """The run-approval dedupe keys among ``keys`` whose hold is gone.

    ``bconn`` is the board the keys' runs live on when the caller already
    holds it; otherwise each project's board is opened as needed. A key
    that cannot be judged (a read failed) is kept: hiding a real hold is
    worse than showing a stale one for one more sweep.
    """
    from hermes_cli.needs_you import parse_project_key

    stale: set = set()
    memo: dict = {}
    with contextlib.ExitStack() as stack:
        boards: dict = {}

        def board(project):
            if bconn is not None:
                return bconn
            name = project.board_slug or None
            if name not in boards:
                boards[name] = stack.enter_context(
                    kanban_db.connect_closing(board=name)
                )
            return boards[name]

        for key in keys:
            parsed = parse_project_key(key)
            if parsed is None:
                continue
            try:
                if _run_approval_is_stale(pconn, parsed, board, memo):
                    stale.add(key)
            except Exception:  # noqa: BLE001 — unsure means keep it
                log.debug("projects: could not judge approval %s", key, exc_info=True)
    return stale


def without_stale_run_approvals(items: Sequence[Any]) -> List[Any]:
    """``items`` (notifications) minus run approvals whose hold is gone.

    The read-side guard: a list is never wrong just because the write that
    expires the row has not happened yet. Fails open (returns everything).
    """
    keys = [
        getattr(i, "dedupe_key", None) or "" for i in items
    ]
    if not any(k.startswith(RUN_APPROVAL_PREFIX) for k in keys):
        return list(items)
    try:
        with projects_db.connect_closing() as pconn:
            stale = stale_run_approval_keys(pconn, keys)
    except Exception:  # noqa: BLE001
        log.warning("projects: could not check run approvals", exc_info=True)
        return list(items)
    return [i for i, k in zip(items, keys) if k not in stale]


def expire_stale_run_approvals(
    pconn,
    *,
    project: Optional[projects_db.Project] = None,
    run_no: Optional[int] = None,
    bconn=None,
) -> List[str]:
    """Settle as ``expired`` the pending run approvals whose hold is gone.

    Scoped to one run (``project`` + ``run_no``), one project, or every
    project. Called when a run's state moves (Continue, a card settling,
    the run closing) and by the periodic sweep, which also clears rows
    left by older versions. Never raises: the approval is a pointer to the
    run, and a failed settle must not fail the run transition behind it.
    """
    prefix = RUN_APPROVAL_PREFIX
    if project is not None:
        prefix = f"{RUN_APPROVAL_PREFIX}{project.slug}:run:"
        if run_no is not None:
            prefix = f"{prefix}{run_no}:"

    async def _pending() -> List[str]:
        store = await _open_approval_store()
        rows = await store.list_pending_with_key_prefix(prefix)
        return [r.dedupe_key for r in rows if r.dedupe_key]

    try:
        pending = _run_coroutine(_pending)
        if not pending:
            return []
        stale = sorted(stale_run_approval_keys(pconn, pending, bconn=bconn))
        if not stale:
            return []

        async def _expire() -> int:
            store = await _open_approval_store()
            return await store.expire_pending(stale)

        _run_coroutine(_expire)
    except Exception:  # noqa: BLE001
        log.warning(
            "projects: could not expire stale run approvals (%s)", prefix,
            exc_info=True,
        )
        return []
    log.info("projects: expired %d stale run approval(s): %s", len(stale), stale)
    return stale


def _expire_closed_run_approvals(pconn, closed: Optional[dict]) -> None:
    if not closed:
        return
    project = projects_db.get_project(pconn, closed["project_id"])
    if project is not None:
        expire_stale_run_approvals(pconn, project=project, run_no=closed["run_no"])


_COST_AMOUNT_RE = re.compile(r"amount_usd=([0-9]*\.?[0-9]+)")


def _cost_from_interactions(interactions) -> Optional[float]:
    """Sum a trace's ``cost`` events. The ledger stores no cost column: the
    adapters emit ``kind='cost'`` with ``amount_usd=…`` in the summary."""
    total = 0.0
    seen = False
    for item in interactions:
        if item.kind != "cost":
            continue
        match = _COST_AMOUNT_RE.search(item.summary or "")
        if match:
            seen = True
            total += float(match.group(1))
    return total if seen else None


def _owner_principal(project: projects_db.Project):
    """A read principal scoped to the project owner — the trace's actor."""
    from hermes_cli.access import Principal

    owner = project.owner_user_id or ""
    return Principal(user_id=owner, display=owner, role="member")


def _default_cost_reader(trace_id: str, principal) -> Optional[float]:
    """The shipped reader: ``InteractionLedger.get_trace`` (§6 — cost is
    never stored). Fail-open: a broken observability path reads as "not
    recorded"; a run must never fail because observability is off."""

    async def _read() -> Optional[float]:
        from hermes_cli.config import load_config
        from hermes_cli.datastore import SupabaseAppStore, get_store
        from hermes_cli.interactions import InteractionLedger

        resolved = load_config() or {}
        store = get_store("supabase-app", "prod", config=resolved)
        if not isinstance(store, SupabaseAppStore) or not store.dsn:
            return None
        ledger = InteractionLedger(store, config=resolved)
        interactions, _rollup = await ledger.get_trace(trace_id, principal)
        return _cost_from_interactions(interactions)

    try:
        return asyncio.run(_read())
    except Exception:  # noqa: BLE001 — cost is observability, never fatal
        log.warning(
            "projects: cost read failed for trace %s — not recorded",
            trace_id, exc_info=True,
        )
        return None


def run_cost(
    trace_id: Optional[str],
    *,
    reader: Optional[Callable] = None,
    principal=None,
):
    """Cost of a run, read from the C8 ledger — never stored (§6).

    Fail-open contract: no trace, no ledger, or no read principal →
    ``None`` ("not recorded"); a run must never fail because observability
    is off. An injected ``reader`` always wins — it is the test/override
    seam and may map an untraced run to a number.
    """
    if reader is not None:
        try:
            return reader(trace_id)
        except Exception:  # noqa: BLE001
            return None
    if not trace_id:
        return None
    if principal is None:
        return None
    return _default_cost_reader(trace_id, principal)


def budget_gate(
    project: projects_db.Project, run: dict, *, reader: Optional[Callable] = None
) -> Optional[str]:
    """``budget_usd_per_run`` crossed → the run stops promoting and waits;
    one approval is raised. Never kills a card mid-flight (§4)."""
    budget = project.budget_usd_per_run
    if not budget:
        return None
    cost = run_cost(
        run.get("trace_id"), reader=reader, principal=_owner_principal(project)
    )
    if cost is None or float(cost) <= float(budget):
        return None
    reason = (
        f"run {run.get('run_no')} of project '{project.name}' has spent "
        f"${float(cost):.2f}; budget is ${float(budget):.2f} per run — continue?"
    )
    raise_approval(project, run, reason, kind="budget")
    return reason


# ---------------------------------------------------------------------------
# §6 — the run lifecycle orchestration
# ---------------------------------------------------------------------------

def _mint_run_trace(project: projects_db.Project, *, run_no: int, config):
    """Mint the run's C8 trace — off-gateway surfaces pass ``mode='prod'``.

    Returns ``(trace, ledger)``; ``(None, None)`` when action tracking is
    disabled or the app store is not configured — then the run row carries
    no trace and the budget gate has no numbers to enforce with.
    """
    try:
        from hermes_cli import interactions

        return interactions.create_trace(
            config=config,
            actor_user_id=project.owner_user_id or "",
            session_key=f"projects:{project.slug}:run-{run_no}",
            platform="projects",
            mode="prod",
        )
    except Exception:  # noqa: BLE001 — observability must never break a run
        log.warning(
            "projects: C8 trace mint failed for %s run %s — budget not "
            "enforceable for this run",
            project.slug, run_no, exc_info=True,
        )
        return None, None


def start_run(
    pconn,
    bconn,
    *,
    project: projects_db.Project,
    trigger: str = "manual",
    triggered_by: Optional[str] = None,
    playbook_rev: Optional[int] = None,
    spawn_inline: Optional[Callable] = None,
    cost_reader: Optional[Callable] = None,
    auto_approve: bool = False,
    accessible: Optional[Sequence[str]] = None,
    first_only: bool = False,
    activate: bool = False,
    batch_id: Optional[str] = None,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """Open a run and bring up its cards + guidance (§6 pipeline).

    ``accessible`` (FG-34) is the starter's profile access set: profiles
    the plan names that the project lacks are attached first, as
    ``triggered_by`` (:func:`attach_plan_profiles` raises
    :class:`AssigneeNotAccessible` for one outside it). Without it the
    plan must use the project's own profiles.

    ``auto_approve`` (Task mode's Start) records that the person approved
    every card of the run by starting it. Cards the concurrency cap keeps
    in triage are then queued, not waiting on anyone: ``refill_run_cards``
    releases them as slots free. ``manual`` autonomy ("Every step") still
    asks per card, and checkpoint holds still wait for Continue.

    ``first_only`` opens run 1 or refuses (:class:`projects_db.FirstRunTaken`)
    before anything reaches the board.
    ``activate`` (with ``playbook_rev``) makes the revision and a
    ``planning`` project active in the run's own transaction.

    The run pins its ``playbook_rev`` (§7.2), compiles the guidance block
    once (§5.1), instantiates the playbook onto the board, promotes per
    autonomy, and — when the playbook has ``mode: 'inline'`` steps —
    spawns ONE seeded session for them through the shared spawn path.
    """
    if project.status not in (("planning", "active") if activate else ("active",)):
        raise ValueError(
            f"project '{project.slug}' is '{project.status}': only an active "
            "project may run"
        )

    if trigger == "schedule":
        try:
            projects_db.check_active_run_room(pconn, project.id)
        except projects_db.RunAlreadyOpen as exc:
            projects_db.update_project_fields(
                pconn, project.id, {"schedule_pending_at": int(time.time())}
            )
            log.info(
                "projects: scheduled run of %s waits for a free slot (%s)",
                project.slug, exc,
            )
            raise ScheduledRunWaiting(exc) from exc

    playbook = projects_db.get_playbook(pconn, project.id, rev=playbook_rev)
    if playbook is None:
        raise ValueError(
            f"project '{project.slug}' has no playbook"
            + (f" revision {playbook_rev}" if playbook_rev else " — save one first")
        )
    steps = playbook.get("steps") or []
    if not steps:
        raise ValueError("the playbook has no steps")
    if accessible is not None:
        attach_plan_profiles(
            pconn, project, steps, accessible=accessible, added_by=triggered_by
        )

    host = host_profile_name(pconn, project.id)
    if not host:
        raise ValueError("the project has no profiles — add one before running")

    if batch_id is not None and projects_db.get_iteration_batch(
        pconn, project.id, batch_id
    ) is None:
        raise ValueError(f"unknown batch {batch_id}")

    run = projects_db.open_project_run(
        pconn,
        project_id=project.id,
        trigger=trigger,
        triggered_by=triggered_by,
        profile=host,
        playbook_rev=playbook["rev"],
        auto_approve=auto_approve and (project.autonomy or "supervised") != "manual",
        first_only=first_only,
        activate=activate,
        batch_id=batch_id,
        note=note,
    )
    if trigger == "schedule" and project.schedule_pending_at:
        projects_db.update_project_fields(
            pconn, project.id, {"schedule_pending_at": None}
        )
    if activate:
        project = projects_db.get_project(pconn, project.id)

    # §6 + C8: the run binds a REAL trace so its cost is readable through
    # the ledger (never stored). Without tracing there is no trace id and
    # the budget gate has nothing to enforce with.
    try:
        from hermes_cli.config import load_config

        full_cfg = load_config() or {}
    except Exception:  # noqa: BLE001 — observability config is advisory
        full_cfg = {}
    trace, ledger = _mint_run_trace(project, run_no=run["run_no"], config=full_cfg)
    if trace is not None:
        projects_db.update_project_run(pconn, run["id"], trace_id=trace.trace_id)
        run = dict(run, trace_id=trace.trace_id)

    # §4.1 — narrowing filter; drops are recorded on the run, never silent.
    cfg = projects_runtime_config()
    enabled = _enabled_toolsets_for_profile(host)
    requested = parse_csv_field(project.toolsets)
    effective, ts_dropped = resolve_toolsets(requested, enabled)
    available = _available_skill_names(host)
    req_skills = parse_skill_field(project.skills)
    eff_skills, sk_dropped, sk_truncated = resolve_skills(
        req_skills, available, cfg["max_skills"]
    )
    prelude_bits: List[str] = []
    if ts_dropped:
        prelude_bits.append(
            "Toolsets requested but NOT enabled by host profile "
            f"'{host}' (dropped): {', '.join(ts_dropped)}"
        )
    # Per-card tool surface: a step's declared ``toolsets`` narrows the
    # worker's prompt (fewer tool schemas per API call). Step wins over
    # the project's ``toolsets`` column; neither = full profile surface.
    # Resolved against each step's assignee profile (cached per profile).
    card_toolsets: Dict[str, List[str]] = {}
    enabled_by_profile: Dict[str, List[str]] = {host: enabled}
    for step in steps:
        if step.get("mode") == "inline":
            continue
        step_assignee = step.get("assignee") or host
        if step_assignee not in enabled_by_profile:
            enabled_by_profile[step_assignee] = _enabled_toolsets_for_profile(
                step_assignee
            )
        step_enabled = enabled_by_profile[step_assignee]
        step_own = parse_csv_field(step.get("toolsets"))
        stamped, step_dropped = resolve_card_toolsets(
            step_own or requested, step_enabled
        )
        if stamped is not None:
            card_toolsets[step["key"]] = stamped
        # Inherited drops are already named by the project-level line
        # above; only a step's own request earns a per-step note.
        if step_own and step_dropped:
            prelude_bits.append(
                f"Step '{step['key']}' toolsets not enabled by "
                f"profile '{step_assignee}' (dropped): {', '.join(step_dropped)}"
            )
    if sk_dropped:
        prelude_bits.append(
            f"Skills not found in host profile (dropped): {', '.join(sk_dropped)}"
        )
    if sk_truncated:
        prelude_bits.append(
            f"Skills capped at {cfg['max_skills']} (projects.max_skills); "
            "the remainder was not preloaded"
        )
    if prelude_bits:
        projects_db.update_project_run(
            pconn, run["id"], summary="; ".join(prelude_bits)
        )
        run = projects_db.get_project_run_by_id(pconn, run["id"])

    guidance = compile_guidance(
        project,
        run_no=run["run_no"],
        outputs=projects_db.get_project_outputs(pconn, project.id),
        deliveries_by_output=_deliveries_by_output(pconn, project.id),
        sample_links=_sample_links(pconn, project.id),
        directives=projects_db.list_project_directives(pconn, project.id),
        last_run=_previous_run(pconn, project.id, run["run_no"]),
        cfg=cfg,
        clarify_lines=projects_clarify_context.clarify_context_lines(
            pconn, project.id
        ),
        run_note=run.get("note"),
    )

    made = instantiate_run_cards(
        bconn,
        pconn,
        project=project,
        run_id=run["id"],
        run_no=run["run_no"],
        steps=steps,
        created_by=triggered_by or "projects",
        card_toolsets=card_toolsets,
        owner_user_id=triggered_by or project.owner_user_id,
        playbook_body=playbook.get("body") or "",
        run_note=run.get("note"),
    )
    held = held_step_keys(steps)
    autonomy = project.autonomy or "supervised"
    if autonomy == "autonomous":
        # §4 table: autonomous has no checkpoint holds — every step moves.
        held = set()
    promoted = promote_run_cards(
        bconn,
        pconn,
        project=project,
        run_id=run["id"],
        steps=steps,
        autonomy=autonomy,
        held=held,
    )
    # No approval yet for the playbook's checkpoints: one is raised when a
    # checkpoint actually holds the run (notify_if_awaiting_checkpoint).

    session_info: Dict[str, Any] = {}
    if made["inline"]:
        from hermes_cli import interactions

        spawner = spawn_inline or _default_spawn_inline
        # The run's session binds the run's trace (contextvar), so its
        # tool calls + cost events land under it; ``copy_context()`` in
        # the spawn carries the binding into the session thread.
        with interactions.bind_trace(trace):
            session_info = spawner(
                project=project,
                run=run,
                guidance=guidance,
                inline_steps=made["inline"],
                enabled_toolsets=effective or None,
            )
        if session_info.get("session_id"):
            projects_db.update_project_run(
                pconn, run["id"], session_id=session_info["session_id"]
            )
    if trace is not None and ledger is not None:
        try:
            asyncio.run(ledger.flush(trace))
        except Exception:  # noqa: BLE001 — observability, never fatal
            log.warning(
                "projects: C8 trace flush failed for %s run %s — cost "
                "reads as not recorded",
                project.slug, run.get("run_no"), exc_info=True,
            )

    gate = budget_gate(project, run, reader=cost_reader)
    if gate:
        projects_db.update_project_run(pconn, run["id"], status="waiting")
        run = projects_db.get_project_run_by_id(pconn, run["id"])

    return {
        "run": projects_db.get_project_run_by_id(pconn, run["id"]),
        "guidance": guidance,
        "cards": made["cards"],
        "inline_steps": [s["key"] for s in made["inline"]],
        "promoted": promoted,
        "toolsets_effective": effective,
        "toolsets_dropped": ts_dropped,
        "skills_effective": eff_skills,
        "skills_dropped": sk_dropped,
        "session": session_info,
        "budget_gate": gate,
    }


def continue_run(
    pconn,
    bconn,
    *,
    project: projects_db.Project,
    run: dict,
    cost_reader: Optional[Callable] = None,
) -> Dict[str, Any]:
    """The human passes a checkpoint or answers a budget stop (§12):
    release the held successors of the checkpoints they reviewed, move a
    blocked checkpoint card back to ready, and resume a ``waiting`` run.

    Only checkpoints the human could have reviewed are passed: ``done``
    ones, and ``blocked`` ones this Continue releases. A successor of any
    other checkpoint stays held — releasing it early would let it start as
    soon as that checkpoint finishes, with no review. A checkpoint blocked
    on a pending tool approval is not passed; it is returned in
    ``awaiting_approval`` so the caller can say the run is still held."""
    if run["status"] in ("done", "failed", "cancelled"):
        raise ValueError(f"run {run['run_no']} is already {run['status']}")
    playbook = projects_db.get_playbook(pconn, project.id, rev=run["playbook_rev"])
    steps = (playbook or {}).get("steps") or []
    autonomy = project.autonomy or "supervised"
    held = set() if autonomy == "autonomous" else held_step_keys(steps)
    undecided_links = undecided_clone_links(
        project, steps, {c.get("step_key"): c.get("status") for c in run_cards_brief(pconn, bconn, run)}
    )
    if undecided_links:
        raise ValueError(
            f"{len(undecided_links)} link(s) of the original site still need a decision. An owner or "
            "admin must answer the link card in Needs you before the build can start."
        )
    keep_held: frozenset = frozenset()
    awaiting_approval: List[str] = []
    if held:
        keep_held, awaiting_approval = _unreviewed_checkpoint_holds(
            bconn, steps, run_cards_brief(pconn, bconn, run)
        )
    promoted = promote_run_cards(
        bconn,
        pconn,
        project=project,
        run_id=run["id"],
        steps=steps,
        autonomy=autonomy,
        held=held,
        force_held=True,
        keep_held=keep_held,
    )
    updated = run
    if run["status"] == "waiting":
        gate = budget_gate(project, run, reader=cost_reader)
        if gate:
            return {
                "run": run, "promoted": promoted, "unblocked": [],
                "budget_gate": gate, "awaiting_approval": awaiting_approval,
            }
        projects_db.update_project_run(pconn, run["id"], status="running")
        updated = projects_db.get_project_run_by_id(pconn, run["id"])
    unblocked = release_blocked_checkpoints(pconn, bconn, run=run, steps=steps)
    expire_stale_run_approvals(
        pconn, project=project, run_no=run["run_no"], bconn=bconn
    )
    return {
        "run": updated, "promoted": promoted, "unblocked": unblocked,
        "budget_gate": None, "awaiting_approval": awaiting_approval,
    }


def _unreviewed_checkpoint_holds(
    bconn, steps: Sequence[dict], cards: List[dict]
) -> tuple:
    """``(held step keys a Continue must not release, checkpoint task ids
    blocked on a pending tool approval)`` for :func:`continue_run`."""
    checkpoints = {s["key"] for s in steps if s.get("checkpoint")}
    status_of: Dict[str, Optional[str]] = {}
    for c in cards:
        key = c.get("step_key")
        if key and (c.get("status") != "archived" or key not in status_of):
            status_of[key] = c.get("status")
    blocked = [
        c for c in cards
        if c.get("step_key") in checkpoints and c.get("status") == "blocked"
    ]
    pending = (
        kanban_db.list_task_approvals(bconn, [c["task_id"] for c in blocked])
        if blocked else {}
    )
    awaiting = [c["task_id"] for c in blocked if pending.get(c["task_id"])]
    # Finished (``done``, or ``archived`` as the board's readiness check
    # also counts it), released now, or with no card at all (an inline
    # step) — the last keeps the pre-#1409 release instead of a hold no
    # Continue could ever lift.
    passed = {
        k for k in checkpoints
        if k not in status_of or status_of[k] in ("done", "archived")
    } | {c["step_key"] for c in blocked if not pending.get(c["task_id"])}
    keep = frozenset(
        s["key"]
        for s in steps
        if (set(s.get("depends_on") or []) & checkpoints) - passed
    )
    return keep, awaiting


def release_blocked_checkpoints(
    pconn, bconn, *, run: dict, steps: Sequence[dict],
) -> List[str]:
    """Move the run's ``blocked`` checkpoint cards back to ready.

    A review checkpoint's worker often stops the card itself ("review
    requested — press Continue to approve"), and :func:`checkpoint_wait_info`
    then shows the run as waiting on Continue. Continue must release that
    card too, or it only re-promotes successors that still depend on it and
    nothing moves (found in production 2026-10-22: three Continue presses did
    nothing until the card's own Make ready). A card blocked on a pending
    tool approval is left alone: answering the approval is what releases it.
    """
    checkpoints = {s["key"] for s in steps if s.get("checkpoint")}
    if not checkpoints:
        return []
    blocked = [
        c["task_id"]
        for c in run_cards_brief(pconn, bconn, run)
        if c.get("step_key") in checkpoints and c.get("status") == "blocked"
    ]
    if not blocked:
        return []
    pending = kanban_db.list_task_approvals(bconn, blocked)
    return [
        task_id
        for task_id in blocked
        if not pending.get(task_id) and kanban_db.unblock_task(bconn, task_id)
    ]


def resume_run(
    pconn, bconn, *, project: projects_db.Project, run: dict,
) -> Dict[str, Any]:
    """Continue a ``failed``/``cancelled`` run from wherever its cards
    already are — never re-instantiates the playbook.

    This is the human's answer to "the automatic recovery gave up (Gap B's
    stale-run sweep, or a manual Stop) but the work already done is still
    good — pick up where it left off," as distinct from "Repeat this run"
    (``start_run()`` on the same method), which creates a brand-new run and
    a brand-new card for every step, redoing completed work from scratch.
    Found necessary in production: a run auto-failed after 2h of no card
    activity while a card was genuinely just rate-limited (a third-party
    API daily quota), and the only recovery available was to hand-edit the
    kanban board — see plans/2026-09-13-project-run-resilience-plan.md.

    What it does, and nothing else:
    - Reopens the run row (``status`` -> ``running``, clears
      ``outcome``/``error``/``ended_at``). Completed cards are untouched —
      they are already ``done`` on the board and this never touches
      ``instantiate_run_cards()``.
    - Unblocks any of the run's cards still sitting ``blocked`` (a human
      clicking Resume is exactly the "someone looked at this, retry it"
      signal ``hermes kanban unblock`` requires).
    - Re-runs the run's own promotion step (``promote_run_cards``) with
      ``force_held=True`` — matching ``continue_run``'s own force, because
      a card can reach ``triage`` a second time via the board's block-loop
      breaker (``BLOCK_RECURRENCE_LIMIT``) even after its checkpoint was
      already passed once; without forcing, the checkpoint-successor check
      would refuse to re-promote a step that has every right to retry.
      The force is also what releases such a block-loop-parked card
      (clearing its loop counter); automatic promotion
      (``refill_run_cards``, the reconcile sweep) never does.

    Refuses (``ValueError``) a run that is not ``failed``/``cancelled`` —
    ``done`` has already delivered and reopening it has no defined next
    step; ``running``/``waiting`` are already live and have their own
    actions (Cancel/Stop, Continue). Also refuses (:class:`RunAlreadyOpen`)
    while the project already has ``max_active_runs`` active runs.
    """
    if run.get("status") not in ("failed", "cancelled"):
        raise ValueError(
            f"run {run.get('run_no')} is '{run.get('status')}' — only a "
            "failed or cancelled run can be resumed"
        )
    projects_db.check_active_run_room(pconn, project.id)
    projects_db.update_project_run(
        pconn, run["id"], status="running", outcome=None, error=None,
        ended_at=None, stopped_by=None,
    )
    reopened = projects_db.get_project_run_by_id(pconn, run["id"])

    run_cards = projects_db.get_run_cards(pconn, reopened["id"])
    tasks_by_id = {
        rc["task_id"]: kanban_db.get_task(bconn, rc["task_id"])
        for rc in run_cards
    }
    # Step keys that already have a live (non-archived) card — e.g. from an
    # earlier re-plan — must NOT have their superseded archived card restored.
    live_step_keys = {
        rc["step_key"]
        for rc in run_cards
        if rc.get("step_key")
        and tasks_by_id.get(rc["task_id"]) is not None
        and tasks_by_id[rc["task_id"]].status != "archived"
    }
    latest_archived_by_key: Dict[str, Any] = {}
    archived_keyless: List[str] = []
    for rc in run_cards:
        task = tasks_by_id.get(rc["task_id"])
        if task is None:
            continue
        if task.status == "blocked":
            kanban_db.unblock_task(bconn, rc["task_id"])
        elif task.status == "archived":
            key = rc.get("step_key")
            if not key:
                archived_keyless.append(task.id)
            elif key not in live_step_keys:
                prev = latest_archived_by_key.get(key)
                if prev is None or (task.created_at or 0) >= (prev.created_at or 0):
                    latest_archived_by_key[key] = task

    for task in latest_archived_by_key.values():
        kanban_db.restore_archived_task(bconn, task.id)
    for task_id in archived_keyless:
        kanban_db.restore_archived_task(bconn, task_id)

    playbook = projects_db.get_playbook(
        pconn, project.id, rev=reopened.get("playbook_rev")
    )
    steps = (playbook or {}).get("steps") or []
    autonomy = project.autonomy or "supervised"
    held = set() if autonomy == "autonomous" else held_step_keys(steps)
    promoted = promote_run_cards(
        bconn, pconn, project=project, run_id=reopened["id"], steps=steps,
        autonomy=autonomy, held=held, force_held=True,
    )
    expire_stale_run_approvals(
        pconn, project=project, run_no=reopened["run_no"], bconn=bconn
    )
    return {
        "run": projects_db.get_project_run_by_id(pconn, reopened["id"]),
        "promoted": promoted,
    }


_CLONE_BUILD_RE = re.compile(r"\bbuild\b", re.IGNORECASE)


def _clone_rebuild_keys(steps: Sequence[dict]) -> List[str]:
    """The clone's build step and every step after it, in dependency order; empty without one."""
    build = next((s for s in steps if s["key"] == "build-from-spec"), None) or next(
        (s for s in steps if _CLONE_BUILD_RE.search(str(s.get("title") or ""))), None
    )
    if build is None:
        return []
    keys = [build["key"]]
    for key in keys:
        keys += [s["key"] for s in steps if key in (s.get("depends_on") or []) and s["key"] not in keys]
    return keys


def clone_build_run(pconn, bconn, project: projects_db.Project) -> Optional[Dict[str, Any]]:
    """The newest run that built this project's clone: its ``run`` and the live ``cards``
    of the build step and everything after it, build first."""
    for run in projects_db.list_project_runs(pconn, project.id):
        playbook = projects_db.get_playbook(pconn, project.id, rev=run.get("playbook_rev"))
        keys = _clone_rebuild_keys((playbook or {}).get("steps") or [])
        live = {
            c["step_key"]: c
            for c in run_cards_brief(pconn, bconn, run)
            if c.get("step_key") in keys and c.get("status") != "archived"
        }
        if keys and keys[0] in live:
            return {"run": run, "cards": [live[k] for k in keys if k in live]}
    return None


def _clone_build_started(build: Dict[str, Any]) -> bool:
    """Any card counts: a rebuild that broke halfway leaves the build queued and later cards done."""
    return any(c["status"] not in ("triage", "todo", "ready") for c in build["cards"])


def check_clone_rebuild_room(pconn, build: Dict[str, Any]) -> None:
    """Refuse before anything is saved when the finished run could not be reopened."""
    if build["run"]["status"] in ("done", "failed", "cancelled") and _clone_build_started(build):
        try:
            projects_db.check_active_run_room(pconn, build["run"]["project_id"])
        except projects_db.RunAlreadyOpen as exc:
            raise ValueError(f"The clone can't be rebuilt right now: {exc}") from exc


def reopen_clone_build(pconn, bconn, *, project: projects_db.Project, build: Dict[str, Any]) -> None:
    """Reopen the finished run of a started build. This can be refused, so it comes before any card moves."""
    run = build["run"]
    if not _clone_build_started(build):
        return
    if run["status"] in ("failed", "cancelled"):
        resume_run(pconn, bconn, project=project, run=run)
    elif run["status"] == "done":
        projects_db.check_active_run_room(pconn, project.id)
        _set_run_running(pconn, run["id"])


def _set_run_running(pconn, run_id: str) -> None:
    projects_db.update_project_run(
        pconn, run_id, status="running", outcome=None, error=None, ended_at=None, stopped_by=None,
    )


def rebuild_clone(
    pconn, bconn, *, project: projects_db.Project, build: Dict[str, Any], note: str, author: str
) -> bool:
    """Run the clone's build step and everything after it again; False when that run is over
    and its build never started. Call :func:`reopen_clone_build` first.

    *note* tells the builder what changed. A build that has not started only gets the note.
    """
    run, cards = build["run"], build["cards"]
    kanban_db.add_comment(bconn, cards[0]["task_id"], author, note)
    if not _clone_build_started(build):
        return run["status"] not in ("done", "failed", "cancelled")
    for card in cards:
        kanban_db.requeue_task(bconn, card["task_id"], reason="clone link decision changed")
    # A sweep may have closed the reopened run while all its cards still read done.
    if projects_db.get_project_run_by_id(pconn, run["id"])["status"] == "done":
        _set_run_running(pconn, run["id"])
    kanban_db.recompute_ready(bconn)
    expire_stale_run_approvals(pconn, project=project, run_no=run["run_no"], bconn=bconn)
    return True


def refill_run_cards(
    pconn, bconn, *, project: projects_db.Project, run: dict
) -> List[str]:
    """Top up this run's promoted cards after a card frees ``max_in_progress``
    room (§4.1) — the completion-side counterpart to the one-shot promotion
    at ``start_run()``/``continue_run()``.

    ``promote_run_cards()`` is otherwise called from exactly those two
    places, so a run whose cap is smaller than its playbook (the default,
    ``max_in_progress=1``) promotes its first batch and then never promotes
    again on its own — it stalls until a human calls ``continue``, even
    with zero checkpoints involved. This is the hook that keeps a run
    self-propelling: called after a run-linked card leaves
    ``running``/``ready`` (done, blocked, or a dependency wait), it re-runs
    the same promotion the run started with.

    A held checkpoint's successors are never forced open here — that stays
    ``continue_run()``'s human act (``force_held`` defaults to ``False``).
    A no-op (``[]``) when the run is not ``running``, has no playbook, or
    has nothing left to promote.
    """
    if run.get("status") != "running":
        return []
    playbook = projects_db.get_playbook(pconn, project.id, rev=run.get("playbook_rev"))
    steps = (playbook or {}).get("steps") or []
    if not steps:
        return []
    autonomy = project.autonomy or "supervised"
    held = set() if autonomy == "autonomous" else held_step_keys(steps)
    return promote_run_cards(
        bconn,
        pconn,
        project=project,
        run_id=run["id"],
        steps=steps,
        autonomy=autonomy,
        held=held,
    )


def run_cards_brief(pconn, bconn, run: dict) -> List[dict]:
    """The minimal ``{step_key, task_id, status, title}`` shape
    :func:`checkpoint_wait_info` needs, built straight from the board —
    the same join ``_run_payload`` (projects_api.py) does at fuller detail,
    factored out here so the reconcile sweep and the completion hook don't
    need the HTTP layer to check a checkpoint hold."""
    cards = []
    for rc in projects_db.get_run_cards(pconn, run["id"]):
        task = kanban_db.get_task(bconn, rc["task_id"])
        cards.append(
            {
                "step_key": rc.get("step_key"),
                "task_id": rc["task_id"],
                "status": task.status if task else None,
                "title": task.title if task else None,
            }
        )
    return cards


#: Past runs sampled for ``step_historical_hints``: recent behaviour, and a
#: bound on what each project/run detail read costs.
STEP_HINT_RUNS = 20
STEP_HINT_MIN_SAMPLES = 2


def step_historical_hints(
    pconn, bconn, project, *, before_run_no: Optional[int] = None,
) -> Dict[str, dict]:
    """``{step_key: {median_duration_seconds, samples}}`` from ended runs.

    Informational only, never an ETA. ``before_run_no`` keeps a run's page to
    the runs that preceded it. Cost is left out: the ledger records it per
    run trace, so a per-step figure would need a trace read per card.
    Zero-length attempts are skipped, since closing a card by hand records
    one. Fail-open: an unreadable store means no hints, never a failed page.
    """
    try:
        cards = pconn.execute(
            "SELECT rc.task_id, rc.step_key FROM project_run_cards rc JOIN ("
            " SELECT id FROM project_runs WHERE project_id = ?"
            " AND ended_at IS NOT NULL AND (? IS NULL OR run_no < ?)"
            " ORDER BY run_no DESC LIMIT ?"
            ") r ON r.id = rc.run_id WHERE COALESCE(rc.step_key, '') != ''",
            (project.id, before_run_no, before_run_no, STEP_HINT_RUNS),
        ).fetchall()
        step_by_task = {row["task_id"]: row["step_key"] for row in cards}
        durations: Dict[str, List[int]] = {}
        task_ids = list(step_by_task)
        for i in range(0, len(task_ids), 500):
            chunk = task_ids[i : i + 500]
            for row in bconn.execute(
                "SELECT task_id, ended_at - started_at AS seconds FROM task_runs"
                " WHERE outcome = 'completed' AND ended_at > started_at"
                f" AND task_id IN ({','.join('?' for _ in chunk)})",
                chunk,
            ).fetchall():
                durations.setdefault(step_by_task[row["task_id"]], []).append(
                    int(row["seconds"])
                )
    except sqlite3.Error:
        log.warning("projects: step history unreadable for %s", project.id, exc_info=True)
        return {}
    return {
        key: {
            "median_duration_seconds": int(statistics.median(values)),
            "samples": len(values),
        }
        for key, values in durations.items()
        if len(values) >= STEP_HINT_MIN_SAMPLES
    }


def run_cards_all_settled(cards: List[dict]) -> bool:
    """True once every card linked to a run has left the working pipeline
    (``done`` or ``archived``) — nothing left for this run to promote or
    for a worker to still be doing."""
    return bool(cards) and all(c.get("status") in ("done", "archived") for c in cards)


def _ready_local_app_slugs(slugs: List[str]) -> Optional[set[str]]:
    """Return the subset of *slugs* that are built local apps in the dev registry.

    Returns ``None`` when the Supabase app datastore is not configured or
    unavailable, so callers skip unverified local preview deliveries instead of
    recording broken links.
    """
    try:
        import asyncio
        from concurrent.futures import ThreadPoolExecutor

        from hermes_cli.datastore import get_store
        from hermes_cli.tools_registry import ToolRegistry

        store = get_store("supabase-app", "dev")
        if not hasattr(store, "connect"):
            return None

        async def _check() -> set[str]:
            from hermes_cli.app_store import AppStore

            reg = ToolRegistry(store)
            await reg.initialize()
            app_store = AppStore(store)
            await app_store.initialize()
            ready: set[str] = set()
            for slug in slugs:
                tool = await reg.get(slug)
                if (
                    tool is not None
                    and getattr(tool, "hosting", None) == "local"
                    and getattr(tool, "build_state", None) == "ready"
                ):
                    rt_row = await app_store.get_runtime(tool.id)
                    if (rt_row or {}).get("lifecycle_state") in ("purged", "archived"):
                        continue
                    ready.add(slug)
            return ready

        try:
            asyncio.get_running_loop()
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, _check()).result()
        except RuntimeError:
            return asyncio.run(_check())
    except Exception:  # noqa: BLE001 - unconfigured or unreachable app store
        return None


def auto_deliver_run_apps(
    pconn, bconn, *, project: projects_db.Project, run: dict
) -> List[str]:
    """Ensure every built local app linked to the project (or named by a
    playbook step) has a ``/apps-dev/<slug>/`` delivery for *run* when the run
    closes. Idempotent; never raises."""
    try:
        from hermes_cli import projects_links_apps as app_links
        from hermes_cli.app_runtime import app_path, validate_slug

        slugs: List[str] = []
        seen: set[str] = set()
        for link in projects_db.get_project_links(pconn, project.id, kind=app_links.LINK_KIND):
            ref = (link.get("ref") or "").strip()
            if ref and ref not in seen:
                seen.add(ref)
                slugs.append(ref)
        playbook_slugs: set[str] = set()
        playbook = projects_db.get_playbook(pconn, project.id, rev=run.get("playbook_rev"))
        for step in (playbook or {}).get("steps") or []:
            app = (step.get("app") or "").strip() if isinstance(step, dict) else ""
            if app:
                playbook_slugs.add(app)
                if app not in seen:
                    seen.add(app)
                    slugs.append(app)
        if not slugs:
            return []
        valid_slugs: List[str] = []
        for slug in slugs:
            try:
                validate_slug(slug)
                valid_slugs.append(slug)
            except ValueError:
                continue
        if not valid_slugs:
            return []
        ready_local = _ready_local_app_slugs(valid_slugs)
        if not ready_local:
            return []
        made: List[str] = []
        existing = projects_db.get_output_deliveries(pconn, project_id=project.id)
        for slug in valid_slugs:
            if slug not in ready_local:
                continue
            dev_url = app_path(slug, "dev") + "/"
            valid_paths = {app_path(slug, "dev"), app_path(slug, "prod")}
            projects_db.add_project_link(
                pconn,
                project_id=project.id,
                kind=app_links.LINK_KIND,
                profile=app_links.DEFAULT_LINK_PROFILE,
                ref=slug,
                label=slug,
                added_by=run.get("started_by") or project.owner_user_id,
            )
            already_this_run = any(
                (d.get("link_ref") or "").rstrip("/") in valid_paths
                and d.get("run_id") == run["id"]
                for d in existing
            )
            if already_this_run:
                continue
            already_other_run = any(
                (d.get("link_ref") or "").rstrip("/") in valid_paths
                and d.get("run_id") is not None
                and d.get("run_id") != run["id"]
                for d in existing
            )
            if already_other_run and slug not in playbook_slugs:
                continue
            oid = app_links._app_output(pconn, project, slug, slug, None)
            did = projects_db.record_output_delivery(
                pconn,
                output_id=oid,
                run_id=run["id"],
                link_kind="url",
                link_ref=dev_url,
                profile=app_links.DEFAULT_LINK_PROFILE,
                label=f"{app_links.OUTPUT_TITLE_PREFIX}{slug}",
                note="dev",
            )
            out = next(
                (o for o in projects_db.get_project_outputs(pconn, project.id) if o["id"] == oid),
                None,
            )
            if out is not None and out["status"] in ("pending", "in_progress"):
                projects_db.update_project_output(pconn, oid, status="delivered")
            made.append(did)
        return made
    except Exception:
        logger.warning(
            "projects: app auto-delivery failed for %s run %s",
            project.slug, run.get("run_no"), exc_info=True,
        )
        return []


def maybe_close_completed_run(
    pconn, bconn, *, project: projects_db.Project, run: dict
) -> Optional[dict]:
    """Close a run as ``done`` the instant every one of its cards has
    settled (§6.1).

    Finishing the last card was never itself the event that closes the
    run — nothing else does either, so a fully-finished run just sits
    ``running`` forever with nothing left to promote. That reads as
    *stalled* on the run page (`_run_stalled`, projects_api.py, correctly
    says no worker is active — for once, the right reason: everything is
    actually done), not as the success it is (found in production,
    2026-09-14: "7 of 7 steps done" next to a red "Failed"/"Stalled"
    badge). A no-op (``None``) unless the run is still ``running`` and
    every one of its cards has genuinely settled.
    """
    if run.get("status") != "running":
        return None
    cards = run_cards_brief(pconn, bconn, run)
    if not run_cards_all_settled(cards):
        return None
    auto_deliver_run_files(pconn, bconn, project=project, run=run)
    auto_deliver_run_apps(pconn, bconn, project=project, run=run)
    # Delivery takes a while, and a clone's link change can requeue cards meanwhile.
    if not run_cards_all_settled(run_cards_brief(pconn, bconn, run)):
        return None
    return close_run(pconn, run=run)


#: Block kinds only a person can clear (kanban_db.VALID_BLOCK_KINDS).
HUMAN_BLOCK_KINDS = ("needs_input", "capability")


class ScheduledRunWaiting(ValueError):
    """A scheduled run found every active-run slot taken. The project is
    marked ``schedule_pending_at``; :func:`start_pending_scheduled_run`
    starts it once a slot frees."""

    def __init__(self, full: "projects_db.RunAlreadyOpen"):
        self.full = full
        super().__init__(
            f"scheduled run waits for a free slot — {full}. It starts as soon "
            "as an active run finishes, is cancelled or gets blocked."
        )


def start_pending_scheduled_run(
    pconn, bconn, *, project: projects_db.Project
) -> Optional[Dict[str, Any]]:
    """Start the scheduled run that waited for a free slot, if one is free.

    Returns the started run's result, or ``None`` when nothing is pending or
    every slot is still taken (the mark stays for the next sweep)."""
    fresh = projects_db.get_project(pconn, project.id)
    if fresh is None or not fresh.schedule_pending_at or fresh.status != "active":
        return None
    try:
        projects_db.check_active_run_room(pconn, fresh.id)
    except projects_db.RunAlreadyOpen:
        return None
    projects_db.update_project_fields(
        pconn, fresh.id, {"schedule_pending_at": None}
    )
    from hermes_cli import projects_schedule

    refusal = projects_schedule.scheduled_run_refusal(pconn, fresh)
    if refusal:
        log.info(
            "projects: waiting scheduled run of %s dropped — %s", fresh.slug, refusal
        )
        return None
    try:
        return start_run(pconn, bconn, project=fresh, trigger="schedule")
    except ScheduledRunWaiting:
        return None


def _human_wait(bconn, task) -> dict:
    wait = {
        "task_id": task.id,
        "title": task.title,
        "block_kind": task.block_kind,
        "reason": _latest_card_note(bconn, task.id),
        # The card page only offers its answer box when nothing awaits an
        # Allow/Deny — the run page mirrors that rule from this count.
        "pending_approvals": len(
            kanban_db.list_task_approvals(bconn, [task.id]).get(task.id, [])
        ),
    }
    if kanban_db.is_block_loop_parked(task):
        wait["parked"] = True
        wait["block_recurrences"] = int(task.block_recurrences or 0)
        wait["replan"] = parked_replan_state(bconn, task.id)
    return wait


def _is_human_wait(task) -> bool:
    return (
        task.status == "blocked" and task.block_kind in HUMAN_BLOCK_KINDS
    ) or kanban_db.is_block_loop_parked(task)


def project_human_waits(bconn, project: projects_db.Project) -> List[dict]:
    """Every card of this project blocked on a person, oldest first."""
    rows = bconn.execute(
        "SELECT id FROM tasks WHERE project_id = ? AND ("
        "(status = 'blocked' AND block_kind IN (?, ?)) "
        "OR (status = 'triage' AND block_recurrences >= ?)"
        ") ORDER BY created_at, id",
        (project.id, *HUMAN_BLOCK_KINDS, kanban_db.BLOCK_RECURRENCE_LIMIT),
    ).fetchall()
    waits = []
    for row in rows:
        task = kanban_db.get_task(bconn, row["id"])
        if task is not None and _is_human_wait(task):
            waits.append(_human_wait(bconn, task))
    return waits


def run_human_waits(bconn, task_ids: List[str]) -> List[dict]:
    """Cards blocked on a person anywhere in a run's dependency tree — the
    run's own cards, or a card they (transitively) depend on."""
    seen: set = set()
    stack = list(task_ids)
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(kanban_db.parent_ids(bconn, node))
    waits = []
    for task_id in sorted(seen):
        task = kanban_db.get_task(bconn, task_id)
        if task is not None and _is_human_wait(task):
            waits.append(_human_wait(bconn, task))
    return waits


def notify_waiting_on_you(
    project: projects_db.Project, run: dict, wait: dict, *, lead: str
) -> None:
    """One approval per waiting card (deduped by card), never raises."""
    reason = f"{lead} \"{wait.get('title') or wait['task_id']}\" is waiting on you."
    if wait.get("reason"):
        reason = f"{reason}\n\n{wait['reason']}"
    try:
        raise_approval(
            project, run, reason, kind="waiting_on_you",
            dedupe_suffix=wait["task_id"],
            url=f"/projects/{project.slug}/cards/{wait['task_id']}",
        )
    except Exception:  # noqa: BLE001 — the skip/hold itself still stands
        log.warning(
            "projects: could not raise waiting-on-you approval for %s",
            project.slug, exc_info=True,
        )


PARKED_EVENT = "block_loop_parked"
REPLAN_EVENTS = (
    "replan_requested", "replan_proposed", "replan_failed",
    "replan_activated", "replan_held",
)
_REPLAN_STATUS = {
    "replan_requested": "drafting",
    "replan_proposed": "proposed",
    "replan_failed": "failed",
    # Autonomous projects only: the revision was activated and the run moved
    # onto it, or it was kept for a person (it repeats the stuck step).
    "replan_activated": "activated",
    "replan_held": "held",
}


def _for_parking(event, parking_id: int) -> bool:
    """Whether a Projects event was recorded for this parking (the id of the
    ``block_loop_detected`` event that parked the card) — a later parking of
    the same card, after a human re-ran it, starts a fresh one."""
    return (
        event is not None
        and isinstance(event.payload, dict)
        and event.payload.get("parking") == parking_id
    )


def _parking(bconn, task_id: str):
    event = kanban_db.latest_event(bconn, task_id, ["block_loop_detected"])
    return (event.id if event else 0), event


def parked_replan_state(bconn, task_id: str) -> dict:
    """Where the re-plan for a parked card's current parking stands:
    ``pending`` (the sweep has not asked yet), ``drafting``, ``proposed``
    (with the revision number), ``failed`` (with why), and for autonomous
    projects ``activated`` (the run moved onto it) or ``held`` (kept for a
    person, with why)."""
    parking_id, _ = _parking(bconn, task_id)
    event = kanban_db.latest_event(bconn, task_id, REPLAN_EVENTS)
    if not _for_parking(event, parking_id):
        return {"status": "pending"}
    state = {"status": _REPLAN_STATUS[event.kind]}
    for key in ("rev", "detail", "run_no"):
        if event.payload.get(key) is not None:
            state[key] = event.payload[key]
    return state


def _replan_context(pconn, bconn, run: dict, task, reason: Optional[str]) -> str:
    """What the planner is told about the stuck step (appended to the
    ordinary plan-draft prompt)."""
    lines = [
        "",
        "RE-PLAN REQUEST:",
        f"In run {run.get('run_no')}, the step \"{task.title}\" blocked "
        f"{int(task.block_recurrences or 0)} times for the same reason and was "
        "parked. It will not be retried automatically.",
    ]
    if reason:
        lines.append(f"Its last block reason: {reason}")
    lines.append("Where the run stands:")
    for card in run_cards_brief(pconn, bconn, run):
        lines.append(
            f"- {card.get('step_key')}: {card.get('title')} [{card.get('status')}]"
        )
    lines.append(
        "Propose a revised plan that still delivers the outputs another way: "
        "route around the stuck step (a different approach, source or tool "
        "that does not hit the same wall), keep what is already done, and do "
        "not repeat the stuck step unchanged. If there is genuinely no other "
        "way, make the first step ask the owner one precise question whose "
        "answer would unblock it."
    )
    return "\n".join(lines)


def _record_replan_outcome(project, task_id: str, kind: str, payload: dict, note: str) -> None:
    try:
        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            kanban_db.append_event(bconn, task_id, kind, payload)
            kanban_db.add_comment(bconn, task_id, "projects", note)
    except Exception:  # noqa: BLE001 — the revision itself still stands
        log.warning(
            "projects: could not record %s on %s", kind, task_id, exc_info=True
        )


def handle_parked_cards(
    pconn,
    bconn,
    *,
    project: projects_db.Project,
    run: dict,
    replan: Optional[Callable[..., bool]] = None,
) -> List[str]:
    """React to run cards the unblock-loop breaker parked in ``triage``.

    Once per parking (keyed on the ``block_loop_detected`` event that parked
    the card): a comment on the card, a ``block_loop_parked`` event, and the
    project's "waiting on you" approval. :func:`promote_run_cards` already
    refuses to re-queue the card; a person re-runs it, or takes the re-plan.

    With ``replan`` (the reconcile sweep passes
    ``projects_api.start_replan_draft``), also asks the planner — once per
    parking — for a revised plan that routes around the stuck step. The
    revision is saved inactive like every agent draft (§7.2): in manual and
    supervised projects it waits in the Plan panel for a lead; an autonomous
    project activates it and moves the run onto it (:func:`adopt_replan`).
    ``replan`` returns False while another draft is running (tried again
    next sweep). Returns the task ids newly marked parked. Never raises.
    """
    marked: List[str] = []
    try:
        run_cards = projects_db.get_run_cards(pconn, run["id"])
    except Exception:  # noqa: BLE001
        log.warning("projects: could not read run cards", exc_info=True)
        return marked
    for rc in run_cards:
        task_id = rc["task_id"]
        try:
            task = kanban_db.get_task(bconn, task_id)
            if not kanban_db.is_block_loop_parked(task):
                continue
            parking_id, detected = _parking(bconn, task_id)
            reason = (
                detected.payload.get("reason")
                if detected is not None and isinstance(detected.payload, dict)
                else None
            )
            count = int(task.block_recurrences or 0)
            parked_event = kanban_db.latest_event(bconn, task_id, [PARKED_EVENT])
            if not _for_parking(parked_event, parking_id):
                follow = (
                    "it switches to it automatically unless it repeats this step"
                    if (project.autonomy or "supervised") == "autonomous"
                    else "review it in the Plan panel"
                )
                kanban_db.add_comment(
                    bconn, task_id, "projects",
                    f"Parked after {count} blocks for the same reason — "
                    "it will not be restarted automatically. Re-planning: the "
                    "planner is drafting a revised plan that finds another way "
                    f"to continue ({follow}). To try this card again as it is, "
                    "answer it and re-run it.",
                )
                kanban_db.append_event(
                    bconn, task_id, PARKED_EVENT,
                    {"parking": parking_id, "recurrences": count,
                     "run_no": run.get("run_no")},
                )
                notify_waiting_on_you(
                    project, run, _human_wait(bconn, task),
                    lead=(
                        f"Run {run.get('run_no')}: parked after {count} "
                        "blocks — re-planning."
                    ),
                )
                marked.append(task_id)
            if replan is None:
                continue
            requested = kanban_db.latest_event(bconn, task_id, ["replan_requested"])
            if _for_parking(requested, parking_id):
                continue

            def _claimed(task_id=task_id, parking_id=parking_id) -> None:
                kanban_db.append_event(
                    bconn, task_id, "replan_requested", {"parking": parking_id}
                )

            def _saved(rev: int, task_id=task_id, parking_id=parking_id) -> None:
                autonomous = (project.autonomy or "supervised") == "autonomous"
                _record_replan_outcome(
                    project, task_id, "replan_proposed",
                    {"parking": parking_id, "rev": rev},
                    f"Re-plan proposed as plan revision {rev}"
                    + ("." if autonomous else
                       " — review and activate it in the Plan panel."),
                )
                if autonomous:
                    adopt_replan(
                        project.id, run["id"], task_id,
                        parking_id=parking_id, rev=rev,
                    )

            def _failed(detail: str, task_id=task_id, parking_id=parking_id) -> None:
                _record_replan_outcome(
                    project, task_id, "replan_failed",
                    {"parking": parking_id, "detail": detail},
                    f"Re-plan failed: {detail}. Draft a plan in the Plan "
                    "panel, or answer this card and re-run it.",
                )

            try:
                replan(
                    project,
                    context=_replan_context(pconn, bconn, run, task, reason),
                    note=f"re-plan: \"{task.title}\" parked after {count} blocks",
                    on_claimed=_claimed,
                    on_saved=_saved,
                    on_failed=_failed,
                )
            except Exception as exc:  # noqa: BLE001 — recorded, not retried
                if not _for_parking(
                    kanban_db.latest_event(bconn, task_id, ["replan_requested"]),
                    parking_id,
                ):
                    _claimed()
                _failed(str(getattr(exc, "detail", None) or exc))
        except Exception:  # noqa: BLE001 — one card never stops the rest
            log.warning(
                "projects: could not handle parked card %s", task_id, exc_info=True
            )
    return marked


def _step_signature(step: dict, host: Optional[str]) -> tuple:
    """What makes a step the same piece of work, whatever its key."""
    def _text(value) -> str:
        return " ".join(str(value or "").split()).casefold()

    return (
        _text(step.get("title")),
        _text(step.get("body")),
        step.get("assignee") or host,
        tuple(parse_csv_field(step.get("toolsets"))),
        str(step.get("model_override") or "").strip(),
        str(step.get("model_tier") or "").strip().lower(),
        "inline" if step.get("mode") == "inline" else "card",
    )


def _replan_refusal(
    pconn, bconn, *, project, run, task, playbook, accessible=None
) -> Optional[str]:
    """Why an autonomous project must leave this re-plan to a person, or
    None when it can be activated and the run moved onto it. A step may
    name a profile the project lacks when it is in ``accessible`` (the
    project owner's FG-34 access set); adopting attaches it."""
    if project.archived:
        return "the project is archived"
    if run is None or run.get("status") != "running":
        return "the run is no longer running"
    if task is None or not kanban_db.is_block_loop_parked(task):
        return "the card is no longer parked"
    steps = (playbook or {}).get("steps") or []
    if not steps:
        return "the revised plan has no steps"
    rc = projects_db.get_run_card_by_task(pconn, task.id) or {}
    pinned = projects_db.get_playbook(pconn, project.id, rev=run.get("playbook_rev"))
    stuck = next(
        (s for s in (pinned or {}).get("steps") or []
         if s.get("key") == rc.get("step_key")),
        None,
    )
    host = host_profile_name(pconn, project.id)
    if stuck is not None:
        sig = _step_signature(stuck, host)
        if any(_step_signature(s, host) == sig for s in steps):
            return f"it still contains the stuck step \"{task.title}\" unchanged"
    try:
        to_attach = set(
            plan_profiles_to_attach(pconn, project, steps, accessible or ())
        )
        check_step_assignees(
            pconn, project,
            [s for s in steps if (s.get("assignee") or host) not in to_attach],
        )
    except ValueError as exc:
        return str(exc)
    return None


def _card_toolsets(pconn, project: projects_db.Project, steps: Sequence[dict]) -> Dict[str, List[str]]:
    """Per-card tool surfaces, resolved the way :func:`start_run` does."""
    host = host_profile_name(pconn, project.id)
    enabled_by_profile: Dict[str, List[str]] = {
        host: _enabled_toolsets_for_profile(host)
    }
    requested = parse_csv_field(project.toolsets)
    out: Dict[str, List[str]] = {}
    for step in steps:
        if step.get("mode") == "inline":
            continue
        step_assignee = step.get("assignee") or host
        if step_assignee not in enabled_by_profile:
            enabled_by_profile[step_assignee] = _enabled_toolsets_for_profile(
                step_assignee
            )
        stamped, _dropped = resolve_card_toolsets(
            parse_csv_field(step.get("toolsets")) or requested,
            enabled_by_profile[step_assignee],
        )
        if stamped is not None:
            out[step["key"]] = stamped
    return out


def move_run_onto_revision(
    pconn, bconn, *, project: projects_db.Project, run: dict, playbook: dict,
    superseded_note: str,
) -> dict:
    """Carry an open run onto ``playbook`` (a newly activated revision).

    Work already done — or in a worker's hands — stays and counts for its
    step key. Every other card of the old plan is superseded: archived with
    a ``superseded_by_replan`` event and a comment, never re-run. The new
    plan's remaining card steps become cards of the same run (wired to the
    kept cards they depend on), the run is re-pinned to the revision and
    the ordinary refill promotes them. Inline steps are not started here.
    """
    rev = playbook["rev"]
    kept: Dict[str, str] = {}
    superseded: List[str] = []
    for rc in projects_db.get_run_cards(pconn, run["id"]):
        task = kanban_db.get_task(bconn, rc["task_id"])
        if task is None or task.status == "archived":
            continue
        if task.status in ("done", "running", "ready"):
            if rc.get("step_key"):
                if task.status == "done" or rc["step_key"] not in kept:
                    kept[rc["step_key"]] = task.id
            continue
        superseded.append(task.id)
    for task_id in superseded:
        if kanban_db.archive_task(bconn, task_id):
            kanban_db.append_event(
                bconn, task_id, "superseded_by_replan",
                {"rev": rev, "run_no": run.get("run_no")},
            )
            kanban_db.add_comment(bconn, task_id, "projects", superseded_note)

    new_steps = [
        s for s in playbook.get("steps") or []
        if s.get("mode") != "inline" and s["key"] not in kept
    ]
    created = instantiate_run_cards(
        bconn, pconn, project=project, run_id=run["id"], run_no=run["run_no"],
        steps=new_steps, created_by=run.get("triggered_by") or "projects",
        card_toolsets=_card_toolsets(pconn, project, new_steps),
        owner_user_id=run.get("triggered_by") or project.owner_user_id,
        playbook_body=playbook.get("body") or "",
        run_note=run.get("note"),
    )
    for step in new_steps:
        child = created["cards"].get(step["key"])
        for dep in step.get("depends_on") or []:
            if child and dep in kept:
                kanban_db.link_tasks(bconn, parent_id=kept[dep], child_id=child)
    projects_db.repin_run_playbook(pconn, run["id"], rev)
    fresh = projects_db.get_project_run_by_id(pconn, run["id"]) or run
    promoted = refill_run_cards(pconn, bconn, project=project, run=fresh)
    return {
        "added": list(created["cards"].values()),
        "superseded": superseded,
        "promoted": promoted,
    }


def adopt_replan(
    project_id: str, run_id: str, task_id: str, *, parking_id: int, rev: int,
) -> Optional[str]:
    """An autonomous project's follow-through on a parked card's re-plan.

    Called once the revision is saved. At most once per parking: activates
    it through the Plan panel's own path (``projects_db.activate_playbook_rev``)
    and moves the run onto it (:func:`move_run_onto_revision`); the parked
    card is superseded, not re-run. When the revision would just repeat the
    stuck step unchanged — or anything else makes it unsafe — it is left
    inactive for a person instead (``replan_held``). Returns the event
    recorded (``"replan_activated"`` / ``"replan_held"``) or None. Never
    raises.
    """
    try:
        with projects_db.connect_closing() as pconn:
            project = projects_db.get_project(pconn, project_id)
            if project is None or (project.autonomy or "supervised") != "autonomous":
                return None
            run = projects_db.get_project_run_by_id(pconn, run_id)
            with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
                if _for_parking(
                    kanban_db.latest_event(
                        bconn, task_id, ["replan_activated", "replan_held"]
                    ),
                    parking_id,
                ):
                    return None
                task = kanban_db.get_task(bconn, task_id)
                playbook = projects_db.get_playbook(pconn, project.id, rev=rev)
                from hermes_cli import profile_capabilities

                accessible = profile_capabilities.accessible_profile_names_for_user(
                    None, project=project
                )
                refusal = _replan_refusal(
                    pconn, bconn, project=project, run=run, task=task,
                    playbook=playbook, accessible=accessible,
                )
                if refusal:
                    kanban_db.append_event(
                        bconn, task_id, "replan_held",
                        {"parking": parking_id, "rev": rev, "detail": refusal},
                    )
                    kanban_db.add_comment(
                        bconn, task_id, "projects",
                        f"Plan revision {rev} was not activated automatically: "
                        f"{refusal}. Review it in the Plan panel, or answer "
                        "this card and re-run it.",
                    )
                    return "replan_held"
                title = task.title or task_id
                attach_plan_profiles(
                    pconn, project, playbook.get("steps") or [],
                    accessible=accessible, added_by=project.owner_user_id,
                )
                projects_db.activate_playbook_rev(
                    pconn, project.id, rev,
                    note=(
                        f"activated automatically: re-plan after \"{title}\" "
                        f"parked in run {run.get('run_no')}"
                    ),
                )
                moved = move_run_onto_revision(
                    pconn, bconn, project=project, run=run, playbook=playbook,
                    superseded_note=(
                        f"Superseded by plan revision {rev} (re-planned "
                        f"automatically after \"{title}\" parked). This card "
                        "will not be re-run."
                    ),
                )
                kanban_db.append_event(
                    bconn, task_id, "replan_activated",
                    {"parking": parking_id, "rev": rev,
                     "run_no": run.get("run_no"), "added": moved["added"]},
                )
                kanban_db.add_comment(
                    bconn, task_id, "projects",
                    f"Re-planned automatically after \"{title}\" parked: plan "
                    f"revision {rev} is now active and run {run.get('run_no')} "
                    f"continues on it ({len(moved['added'])} new step(s)).",
                )
                return "replan_activated"
    except Exception:  # noqa: BLE001 — the inactive revision still stands
        log.warning(
            "projects: could not auto-activate re-plan rev %s for %s",
            rev, task_id, exc_info=True,
        )
        return None


def run_replans(bconn, task_ids: Sequence[str]) -> List[dict]:
    """The automatic re-plans this run's cards caused, for the run page and
    Task mode: ``[{task_id, title, rev}]``."""
    out: List[dict] = []
    for task_id in task_ids:
        event = kanban_db.latest_event(bconn, task_id, REPLAN_EVENTS)
        if event is None or event.kind != "replan_activated":
            continue
        task = kanban_db.get_task(bconn, task_id)
        out.append({
            "task_id": task_id,
            "title": task.title if task else None,
            "rev": (event.payload or {}).get("rev"),
        })
    return out


def notify_if_awaiting_checkpoint(
    pconn, bconn, *, project: projects_db.Project, run: dict
) -> bool:
    """Fire the *live* "waiting on you" notification the moment this run's
    checkpoint actually engages (§7.1/§12) — as opposed to the generic
    notice ``start_run()`` raises once when the playbook is instantiated,
    long before anyone knows whether or when a checkpoint will actually be
    reached. Quotes the checkpoint card's own comment (the worker's
    findings/questions) so the push and the in-app item carry the real
    content, not just "there's a checkpoint somewhere in this playbook."

    Safe to call on every refill and every sweep tick: ``raise_approval``'s
    dedupe key is per run *and* per checkpoint step, so re-detecting the
    same hold is a no-op after the first call. Returns whether a
    checkpoint is currently held, regardless of who raised it.
    """
    info = checkpoint_wait_info(pconn, project, run, run_cards_brief(pconn, bconn, run))
    if info is None:
        return False
    comment = _latest_card_note(bconn, info.get("checkpoint_task_id"))
    gate_name = info.get("gate_name")
    gate_criteria = info.get("gate_criteria")
    checkpoint_title = info.get("checkpoint_title")
    if gate_name:
        if checkpoint_title and checkpoint_title != gate_name:
            reason = (
                f'Phase gate "{gate_name}" ("{checkpoint_title}") is done and '
                "waiting on your review before its next step(s) proceed."
            )
        else:
            reason = (
                f'Phase gate "{gate_name}" is done and '
                "waiting on your review before its next step(s) proceed."
            )
    else:
        reason = (
            f'Checkpoint step "{checkpoint_title}" is done and '
            "waiting on your review before its next step(s) proceed."
        )
    if gate_criteria:
        reason = f"{reason}\n\nGate criteria:\n{gate_criteria}"
    if comment:
        reason = f"{reason}\n\n{comment}"
    approval_title = (
        f"Project '{project.name}' run {run.get('run_no')} needs you ({gate_name})"
        if gate_name
        else None
    )
    try:
        raise_approval(
            project, run, reason, kind="checkpoint",
            dedupe_suffix=info.get("checkpoint_step_key"),
            url=f"/projects/{project.slug}/runs/{run.get('run_no')}",
            title=approval_title,
        )
    except Exception:  # noqa: BLE001 — a failed-open notify must not break refill
        log.warning(
            "projects: could not raise live checkpoint approval for %s run %s",
            project.slug, run.get("run_no"), exc_info=True,
        )
    return True


def _latest_card_note(bconn, task_id: Optional[str]) -> Optional[str]:
    """The most recent thing the checkpoint card's worker said — its own
    comment if it left one, else the run summary. `None` if it left
    neither (nothing to quote)."""
    if not task_id:
        return None
    try:
        comments = kanban_db.list_comments(bconn, task_id)
        if comments:
            return comments[-1].body
        return kanban_db.latest_summary(bconn, task_id)
    except Exception:  # noqa: BLE001
        return None


def cancel_run(
    pconn,
    bconn,
    *,
    project: projects_db.Project,
    run: dict,
    stopped_by: Optional[str] = None,
) -> dict:
    """Stop promoting; archive this run's un-started cards; NEVER kill a
    running worker (§12)."""
    if run["status"] in ("done", "failed", "cancelled"):
        raise ValueError(f"run {run['run_no']} is already {run['status']}")
    archived: List[str] = []
    left_running: List[str] = []
    for task_id in _run_card_subtree(pconn, bconn, run):
        row = bconn.execute(
            "SELECT status FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row is None:
            continue
        if row["status"] == "running":
            left_running.append(task_id)
            continue
        if row["status"] in ("triage", "todo", "ready"):
            kanban_db.archive_task(bconn, task_id)
            archived.append(task_id)
    outcome = "cancelled"
    if left_running:
        outcome += f" ({len(left_running)} card(s) left running to finish)"
    return projects_db_close_and_fetch(
        pconn, run, status="cancelled", outcome=outcome, stopped_by=stopped_by
    )


def stop_run(
    pconn,
    bconn,
    *,
    project: projects_db.Project,
    run: dict,
    stopped_by: Optional[str] = None,
) -> dict:
    """Stop the run *now*: terminate every live worker, then close it.

    The louder sibling of :func:`cancel_run`. Cancel is the polite exit —
    it stops promoting and lets a card that is already running finish,
    which is right when a person is closing a record. It is the wrong
    answer to "stop it, it is doing the wrong thing": the worker keeps
    going and the person is told the run is cancelled.

    So this one reclaims each running card — which terminates the worker
    process — and then archives it, so the dispatcher does not simply
    respawn what was just killed and the stop is never mistaken for a
    blocked error card. Un-started cards are archived exactly as cancel
    archives them. The outcome names both halves, because "stopped"
    without a count is the kind of sentence that gets believed.

    An *inline* run has no card to reclaim: the step runs inside the web
    server's own process. It is closed here and its late completion cannot
    reopen it (``close_project_run`` is terminal), but the turn itself
    finishes on its own — the outcome says so rather than implying a kill
    that did not happen.
    """
    if run["status"] in ("done", "failed", "cancelled"):
        raise ValueError(f"run {run['run_no']} is already {run['status']}")
    stopped: List[str] = []
    archived: List[str] = []
    for task_id in _run_card_subtree(pconn, bconn, run):
        row = bconn.execute(
            "SELECT status FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row is None:
            continue
        if row["status"] == "running":
            # Reclaim first so the live worker is signalled, then archive so
            # the dispatcher does not pick the card straight back up and the
            # user's own Stop never looks like a blocked error card.
            if kanban_db.reclaim_task(
                bconn, task_id, reason="run stopped by user"
            ):
                stopped.append(task_id)
                kanban_db.archive_task(bconn, task_id)
            else:
                # Re-check in case the worker finished 'done' in the gap.
                after = bconn.execute(
                    "SELECT status FROM tasks WHERE id = ?", (task_id,)
                ).fetchone()
                if after is not None and after["status"] != "done":
                    kanban_db.archive_task(bconn, task_id)
            continue
        if row["status"] in ("triage", "todo", "ready"):
            kanban_db.archive_task(bconn, task_id)
            archived.append(task_id)
    parts = ["stopped"]
    if stopped:
        parts.append(f"{len(stopped)} worker(s) terminated")
    if archived:
        parts.append(f"{len(archived)} card(s) archived")
    if not stopped and not archived and run.get("session_id"):
        parts.append("the in-process step finishes on its own")
    return projects_db_close_and_fetch(
        pconn,
        run,
        status="cancelled",
        outcome="; ".join(parts),
        stopped_by=stopped_by,
    )


def _run_card_subtree(pconn, bconn, run: dict) -> List[str]:
    """The run's cards plus every card a worker spawned beneath them
    (``precedes`` descendants) that stayed in the same project. A worker
    that fans a step out into children leaves nothing in ``run_cards``;
    without this walk Stop archives the parent and the children keep
    running for hours, outside anything the run page shows."""
    project_id = run.get("project_id")
    ordered: List[str] = []
    seen: set = set()
    stack = [rc["task_id"] for rc in projects_db.get_run_cards(pconn, run["id"])]
    while stack:
        tid = stack.pop(0)
        if tid in seen:
            continue
        seen.add(tid)
        ordered.append(tid)
        rows = bconn.execute(
            "SELECT l.child_id FROM task_links l JOIN tasks t ON t.id = l.child_id "
            "WHERE l.parent_id = ? AND l.relation_type = 'precedes' "
            "AND (t.project_id = ? OR t.project_id IS NULL)",
            (tid, project_id),
        ).fetchall()
        stack.extend(r["child_id"] for r in rows)
    return ordered


def projects_db_close_and_fetch(
    pconn,
    run: dict,
    *,
    status: str,
    outcome: str,
    stopped_by: Optional[str] = None,
) -> dict:
    projects_db.close_project_run(
        pconn, run["id"], status=status, outcome=outcome, stopped_by=stopped_by
    )
    closed = projects_db.get_project_run_by_id(pconn, run["id"])
    if closed is not None and status != "cancelled":
        try:
            from hermes_cli import projects_schedule

            projects_schedule.maybe_raise_schedule_resume(pconn, run=closed)
        except Exception:
            log.debug("projects: schedule_resume check failed", exc_info=True)
    _expire_closed_run_approvals(pconn, closed)
    return closed


# ---------------------------------------------------------------------------
# Small resolvers (lazy, fail-open)
# ---------------------------------------------------------------------------

def _enabled_toolsets_for_profile(profile: str) -> List[str]:
    """The host profile's enabled toolsets — the superset a project may
    intersect with (§4.1). Read inside the profile's runtime scope — never
    the calling process's config; an unknown profile grants nothing.

    Resolved through the same ``_get_platform_tools(cfg, "cli")`` the
    dispatcher pins on workers: composite names (``hermes-cli``) expand
    to the individual toolsets they grant, so a bare ``toolsets:
    [hermes-cli]`` profile correctly reports its real surface instead of
    one unsplittable bundle name — which would make every per-card
    intersection drop to nothing (found live, 2026-10-05).
    """
    try:
        from agent.profile_runtime import profile_runtime_scope
        from hermes_cli import profiles
        from hermes_cli.config import load_config_readonly
        from hermes_cli.tools_config import _get_platform_tools

        home = profiles.get_profile_dir(profile)
        if not home.is_dir():
            return []  # unknown profile → fail closed: no grant
        with profile_runtime_scope(home):
            cfg = load_config_readonly() or {}
        return sorted(_get_platform_tools(cfg, "cli"))
    except Exception:  # noqa: BLE001 — fail closed: no grant
        return []


def _available_skill_names(profile: str) -> List[str]:
    """Skills visible to the host profile through the shipped loader —
    scanned inside the profile's runtime scope (the host's skills, never
    the server's)."""
    try:
        from agent.profile_runtime import profile_runtime_scope
        from agent.skill_commands import get_skill_commands
        from hermes_cli import profiles

        home = profiles.get_profile_dir(profile)
        if not home.is_dir():
            return []  # unknown profile → fail closed: no grant
        with profile_runtime_scope(home):
            return [str(v.get("name") or k.lstrip("/")) for k, v in get_skill_commands().items()]
    except Exception:  # noqa: BLE001 — fail closed: no grant
        return []


def _deliveries_by_output(pconn, project_id: str) -> Dict[str, List[dict]]:
    out: Dict[str, List[dict]] = {}
    for d in projects_db.get_output_deliveries(pconn, project_id=project_id):
        out.setdefault(d["output_id"], []).append(d)
    return out


def _sample_links(pconn, project_id: str) -> List[dict]:
    return [
        link
        for link in projects_db.get_project_links(pconn, project_id)
        if link.get("kind") == "sample"
    ]


def _previous_run(pconn, project_id: str, run_no: int) -> Optional[dict]:
    if run_no <= 1:
        return None
    prev = projects_db.get_project_run(pconn, project_id, run_no - 1)
    return prev if prev and (prev.get("retro") or "").strip() else None


def _default_spawn_inline(
    *,
    project: projects_db.Project,
    run: dict,
    guidance: str,
    inline_steps: Sequence[dict],
    enabled_toolsets: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """The ONLY session-spawn path this feature may use (§6).

    The session's reasoning and tool calls are published to
    :mod:`hermes_cli.run_activity` as they happen, so the run page can show
    what the run is doing rather than only that it is running. Only the
    reasoning text and a tool's id and name are published — arguments and
    results stay in this process.
    """
    try:
        from agent.seeded_session import spawn_seeded_session
    except Exception as exc:  # noqa: BLE001
        return {"session_id": None, "error": f"seeded session unavailable: {exc}"}
    step_text = "\n".join(
        f"- [{s['key']}] {s['title']}" + (f": {s['body']}" if s.get("body") else "")
        for s in inline_steps
    )
    prompt = (
        f"{guidance}\n\n### Inline steps for this run\n{step_text}\n\n"
        "Do these steps now, in order. Record every deliverable you "
        "produce as an output delivery for this project."
    )
    from cron import scheduler
    from hermes_cli import profiles

    host_profile = run.get("profile")
    # Checked in the host profile: that is where the session runs, and
    # enrolment (and so the person's role) is per profile.
    principal, refused = scheduler.resolve_run_principal(
        getattr(project, "owner_user_id", None),
        hermes_home=profiles.get_profile_dir(host_profile) if host_profile else None,
    )
    if refused:
        return {"session_id": None, "error": refused}
    session_id = f"proj-run-{run.get('run_no')}-{uuid.uuid4().hex[:8]}"
    # Recorded before the session starts, so the session's memory provider can
    # tell at start-up which project it works in (FG-39).
    if run.get("id"):
        with projects_db.connect_closing() as conn:
            projects_db.update_project_run(conn, run["id"], session_id=session_id)
    key = run_activity.run_key(project.id, int(run.get("run_no") or 0))
    run_activity.begin(key)
    run_activity.publish_reasoning(
        key,
        f"Starting {len(inline_steps)} inline step(s): "
        + ", ".join(s["key"] for s in inline_steps),
    )
    try:
        result = spawn_seeded_session(
            prompt,
            origin=f"projects:{project.slug}:run-{run.get('run_no')}",
            session_id=session_id,
            # The run executes in the HOST profile's home — its memory,
            # secrets and soul, matching the profile the run row records
            # (§6).
            profile_home=(
                str(profiles.get_profile_dir(host_profile)) if host_profile else None
            ),
            enabled_toolsets=list(enabled_toolsets) if enabled_toolsets else None,
            trusted_local=True,
            internal_user_id=principal.user_id if principal else None,
            internal_user_role=principal.role if principal else None,
            context=contextvars.copy_context(),
            reasoning_callback=lambda text: run_activity.publish_reasoning(key, text),
            tool_start_callback=lambda tc_id, name, args: run_activity.publish_tool(
                key, "start", tc_id, name
            ),
            tool_complete_callback=(
                lambda tc_id, name, args, res: run_activity.publish_tool(
                    key, "complete", tc_id, name
                )
            ),
        )
    finally:
        run_activity.finish(key, "Inline steps finished.")
    return {
        "session_id": session_id,
        "error": result.error,
        "timed_out": result.timed_out,
    }
