"""Goal Atlas suggestion decisions — activating or declining one row.

``goal_suggestions`` rows are proposals, not changes: a row that says "link
project X" is nothing but text until a human activates it. This module runs
the mechanism each suggestion type points at — the real write is always the
existing mechanism (``project_links`` for a goal link, ``goal_metrics`` for a
metric, ``GtsCentre.assign`` for work routing), never a suggestion-specific
code path — then flips the row's status and its ``edge_source='suggested'``
correlation mirror.

The HTTP gate lives in ``goals_atlas_api`` (``_require_human`` + C2 scope);
this module assumes a verified human subject and a writable goal.

Activation is idempotent where the underlying mechanism is (a project link
re-insert is a no-op; a metric upsert is a no-op): an executor failure leaves
the row ``suggested`` so the human can retry, while a re-activated row
answers its current state instead of re-running the mechanism.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class SuggestionConflictError(RuntimeError):
    """A decision the row's status cannot take — the route maps it to 409."""


class ExecutorError(RuntimeError):
    """The mechanism a suggestion points at refused or failed — a 502."""


_PLAYBOOK_REF_RE = re.compile(r"^(?P<slug>.+?)#rev(?P<rev>\d+)$")


@dataclass
class _Ctx:
    """One activation's working set — the row, its goal, the human subject."""

    tree: Any
    principal: Any
    subject: str
    goal: Any  # GoalRecord the suggestion row hangs off (row.goal_id)
    row: Dict[str, Any]
    payload: Dict[str, Any]
    evidence: Dict[str, Any]
    overrides: Dict[str, Any]
    conn: Any  # asyncpg connection on the registry schema
    pconn: Optional[sqlite3.Connection] = None  # projects_db (tests inject)

    @property
    def attach_goal_id(self) -> str:
        """The goal the suggestion's effect lands on."""
        return str(self.row.get("attach_goal_id") or self.row["goal_id"])


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _require_writable(principal: Any, goal: Any) -> None:
    """C1/C2 write check — mirrors ``GoalManagementService._require_goal_writable``."""
    if getattr(principal, "role", None) == "viewer":
        raise PermissionError("viewers cannot activate goal suggestions")
    if not principal.is_owner and goal.owner_user_id != principal.user_id:
        raise PermissionError(
            f"only {goal.owner_user_id} may decide on this goal's suggestions"
        )


def _origin_profile() -> str:
    """The profile the goal link belongs to — the one being browsed."""
    try:
        from hermes_cli.profiles import get_active_profile_name

        return get_active_profile_name() or "default"
    except Exception:  # noqa: BLE001 - profile scan is best-effort
        return "default"


def _projects_conn(ctx: _Ctx):
    """A context-managed projects_db connection — injected for tests."""
    import contextlib

    if ctx.pconn is not None:
        return contextlib.nullcontext(ctx.pconn)
    from hermes_cli import projects_db

    conn = projects_db.connect()
    return contextlib.closing(conn)


def _link_goal(ctx: _Ctx, conn: sqlite3.Connection, slug: str) -> Dict[str, Any]:
    from hermes_cli import projects_db

    project = projects_db.get_project(conn, slug)
    if project is None:
        raise LookupError(f"project {slug!r} does not exist")
    added = projects_db.add_project_link(
        conn,
        project_id=project.id,
        kind="goal",
        profile=_origin_profile(),
        ref=ctx.attach_goal_id,
        added_by=ctx.subject,
    )
    return {
        "project": project.slug or slug,
        "goal_id": ctx.attach_goal_id,
        "link": "added" if added else "already present",
    }


# ---------------------------------------------------------------------------
# Per-type executors — each runs the mechanism its suggestion proposes.
# ---------------------------------------------------------------------------


def _exec_link_project(ctx: _Ctx) -> Dict[str, Any]:
    slug = str(ctx.row.get("attach_ref") or "").strip()
    if not slug:
        raise ValueError("link_project suggestion carries no project ref")
    with _projects_conn(ctx) as conn:
        return _link_goal(ctx, conn, slug)


def _exec_bind_playbook(ctx: _Ctx) -> Dict[str, Any]:
    ref = str(ctx.row.get("attach_ref") or "").strip()
    match = _PLAYBOOK_REF_RE.match(ref)
    slug = (match.group("slug") if match else ref.split("#", 1)[0]).strip()
    rev = int(match.group("rev")) if match else None
    if not slug:
        raise ValueError("bind_playbook suggestion carries no project ref")
    from hermes_cli import projects_db

    with _projects_conn(ctx) as conn:
        project = projects_db.get_project(conn, slug)
        if project is None:
            raise LookupError(f"project {slug!r} does not exist")
        if rev is not None:
            exists = conn.execute(
                "SELECT 1 FROM project_playbook WHERE project_id = ? AND rev = ?",
                (project.id, rev),
            ).fetchone()
            if exists is None:
                raise LookupError(
                    f"playbook rev {rev} of project {slug!r} no longer exists"
                )
        detail = _link_goal(ctx, conn, slug)
    detail["playbook_rev"] = rev
    return detail


async def _exec_adopt_input(ctx: _Ctx) -> Dict[str, Any]:
    """Bind the suggested data ref to a metric's refresh path — the same
    human-only write the locked eval-method gate protects."""
    source = str(ctx.row.get("attach_ref") or "").strip()
    if not source:
        raise ValueError("adopt_input suggestion carries no input ref")
    metric_name = str(
        ctx.overrides.get("metric_name")
        or ctx.payload.get("target")
        or getattr(ctx.goal, "primary_metric", None)
        or ""
    ).strip()
    if not metric_name:
        raise ValueError(
            f"nothing to bind {source!r} to — name a metric or set a "
            "primary metric first"
        )
    row = await ctx.conn.fetchrow(
        """UPDATE goal_metrics SET source_query = $3
           WHERE goal_id = $1 AND name = $2
           RETURNING name""",
        ctx.row["goal_id"],
        metric_name,
        source,
    )
    if row is None:
        raise LookupError(f"goal has no metric named {metric_name!r}")
    return {"metric": metric_name, "source_query": source}


def _child_tier(parent_tier: str) -> str:
    from hermes_cli.goal_registry import GOAL_TIERS

    parent_tier = str(parent_tier or "")
    try:
        rank = GOAL_TIERS.index(parent_tier)
    except ValueError:
        rank = len(GOAL_TIERS) - 1
    if rank + 1 >= len(GOAL_TIERS):
        raise ExecutorError(
            f"a {parent_tier or 'operational'} goal cannot take a sub-goal — "
            "a parent must outlive its child"
        )
    return GOAL_TIERS[rank + 1]


async def _exec_new_sub_goal(ctx: _Ctx) -> Dict[str, Any]:
    from hermes_cli.goal_registry import _resolve_visibility

    registry = ctx.tree.registry
    parent = await registry.get_goal(
        ctx.principal, ctx.attach_goal_id, connection=ctx.conn
    )
    if parent is None:
        raise LookupError(
            f"attach goal {ctx.attach_goal_id} not found or not visible"
        )
    _require_writable(ctx.principal, parent)
    # Only a member may create a goal inside someone else's private scope —
    # same owner check GoalManagementService.create_goal runs.
    resolved_visibility = _resolve_visibility(ctx.principal, parent.visibility)
    private_owner = None
    if isinstance(resolved_visibility, str) and resolved_visibility.startswith(
        "private:"
    ):
        private_owner = resolved_visibility.split(":", 1)[1]
    if (
        private_owner is not None
        and private_owner != ctx.principal.user_id
        and not ctx.principal.is_owner
    ):
        raise PermissionError(
            "only the goal owner may create goals inside a private scope"
        )
    titles = [str(t) for t in ctx.evidence.get("task_titles") or [] if t]
    title = str(
        ctx.overrides.get("title")
        or (titles[0] if titles else "")
        or str(ctx.payload.get("title") or "").removeprefix("Sub-goal: ").strip()
        or f"Sub-goal of {parent.title}"
    )
    goal = await registry.create_goal(
        ctx.principal,
        title,
        description=str(ctx.payload.get("description") or ""),
        parent_goal_id=parent.id,
        visibility=resolved_visibility,
        tier=_child_tier(parent.tier),
        connection=ctx.conn,
    )
    return {
        "goal_id": goal.id,
        "title": goal.title,
        "parent_goal_id": parent.id,
        "tier": goal.tier,
    }


async def _exec_new_metric(ctx: _Ctx) -> Dict[str, Any]:
    from hermes_cli.goals import GoalMetric

    name = str(
        ctx.overrides.get("name")
        or ctx.payload.get("name")
        or ctx.payload.get("metric_name")
        or ""
    ).strip()
    if not name:
        raise ValueError("a metric name is required to activate new_metric")
    target = ctx.overrides.get("target", ctx.payload.get("target"))
    metric = GoalMetric(
        name=name,
        target=(float(target) if target is not None else None),
        unit=str(ctx.overrides.get("unit") or "").strip(),
        direction=str(ctx.overrides.get("direction") or "at_least"),
    )
    registry = ctx.tree.registry
    written = await registry.add_metric(
        ctx.principal, ctx.row["goal_id"], metric, connection=ctx.conn
    )
    primary = bool(
        ctx.overrides.get("primary") or ctx.payload.get("primary") or False
    )
    if primary:
        await ctx.tree.set_primary_metric(
            ctx.principal, ctx.row["goal_id"], name, connection=ctx.conn
        )
    return {"metric": written.name, "primary": primary}


async def _exec_assign_agent(ctx: _Ctx) -> Dict[str, Any]:
    """Route the goal's unowned bound tasks to the suggested profile — the
    FG-19 item grant is the mechanism (``tasks.assignee_user_id`` is the
    column the suggestion engine reads)."""
    from hermes_cli.gts import GtsAssignmentError, GtsCentre

    profile = str(ctx.row.get("attach_ref") or "").strip()
    if not profile:
        raise ValueError("assign_agent suggestion carries no profile ref")
    task_ids = [str(t) for t in ctx.evidence.get("task_ids") or [] if t]
    if not task_ids:
        raise ExecutorError("no bound tasks left to assign")
    centre = GtsCentre(ctx.tree.registry._store)
    await centre.initialize(connection=ctx.conn)
    assigned: List[str] = []
    skipped: List[Dict[str, str]] = []
    for task_id in task_ids:
        try:
            await centre.assign(
                ctx.principal,
                "task",
                task_id,
                profile,
                actor="user",
                connection=ctx.conn,
            )
            assigned.append(task_id)
        except GtsAssignmentError as exc:
            skipped.append({"task_id": task_id, "reason": str(exc)})
        except PermissionError as exc:
            skipped.append({"task_id": task_id, "reason": str(exc)})
    if not assigned:
        raise ExecutorError(
            "no task could be assigned to "
            f"{profile!r} ({len(skipped)} refused or missing)"
        )
    return {"assignee": profile, "assigned": assigned, "skipped": skipped}


_EXECUTORS = {
    "link_project": _exec_link_project,
    "bind_playbook": _exec_bind_playbook,
    "adopt_input": _exec_adopt_input,
    "new_sub_goal": _exec_new_sub_goal,
    "new_metric": _exec_new_metric,
    "assign_agent": _exec_assign_agent,
}


# ---------------------------------------------------------------------------
# Status transitions + correlation edge mirroring
# ---------------------------------------------------------------------------


async def _row_for(conn, goal_id: str, sid: str) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        """SELECT goal_id, sid, type, status, attach_goal_id, attach_ref,
                  payload_json, evidence_json, resolved_at, resolved_by
           FROM goal_suggestions WHERE goal_id = $1 AND sid = $2""",
        goal_id,
        sid,
    )
    return dict(row) if row is not None else None


async def _resolve(
    conn, *, goal_id: str, sid: str, status: str, subject: str
) -> None:
    await conn.execute(
        """UPDATE goal_suggestions
           SET status = $3, resolved_at = NOW(), resolved_by = $4
           WHERE goal_id = $1 AND sid = $2""",
        goal_id,
        sid,
        status,
        subject,
    )


def _edge_ref(ctx_or_row: Dict[str, Any]) -> Optional[str]:
    """The suggested correlation edge this row mirrors, if it has one.

    ``new_sub_goal``/``new_metric`` write no edge — the effect shows up as
    real graph structure (a child goal, a metric) instead.
    """
    from hermes_cli.goal_suggestions import SUGGESTION_EDGE_KINDS

    kind = SUGGESTION_EDGE_KINDS.get(ctx_or_row["type"])
    ref = str(ctx_or_row.get("attach_ref") or "").strip()
    return None if kind is None or not ref else kind


async def _flip_edge(
    conn, row: Dict[str, Any], *, to: str
) -> Optional[str]:
    """Move the row's suggested correlation edge to ``observed`` (activate)
    or delete it (decline). Returns the edge kind handled, else ``None``."""
    from hermes_cli.goal_correlations import GOAL_CORRELATIONS_TABLE

    kind = _edge_ref(row)
    if kind is None:
        return None
    ref = str(row.get("attach_ref") or "").strip()
    edge_goal = str(row.get("attach_goal_id") or row["goal_id"])
    if to == "drop":
        await conn.execute(
            f"""DELETE FROM {GOAL_CORRELATIONS_TABLE}
                WHERE goal_id = $1 AND kind = $2 AND ref = $3
                  AND edge_source = 'suggested'""",
            edge_goal,
            kind,
            ref,
        )
        return kind
    # An observed edge for the same ref already covers it — the suggested
    # row just goes; otherwise flip the suggested row in place.
    observed = await conn.fetchval(
        f"""SELECT 1 FROM {GOAL_CORRELATIONS_TABLE}
            WHERE goal_id = $1 AND kind = $2 AND ref = $3
              AND edge_source = 'observed'""",
        edge_goal,
        kind,
        ref,
    )
    if observed:
        await conn.execute(
            f"""DELETE FROM {GOAL_CORRELATIONS_TABLE}
                WHERE goal_id = $1 AND kind = $2 AND ref = $3
                  AND edge_source = 'suggested'""",
            edge_goal,
            kind,
            ref,
        )
    else:
        await conn.execute(
            f"""UPDATE {GOAL_CORRELATIONS_TABLE}
                SET edge_source = 'observed', last_seen_at = NOW()
                WHERE goal_id = $1 AND kind = $2 AND ref = $3
                  AND edge_source = 'suggested'""",
            edge_goal,
            kind,
            ref,
        )
    return kind


async def _record_graph_version(
    tree, principal, *, goal, subject: str, conn
) -> Optional[Dict[str, Any]]:
    """Append a ``goal_graph_versions`` row for the focused goal — PR7.

    Best-effort only where the table itself is not there to write to (the
    caller's ``conn`` may be a store that predates PR7): ``record_version``
    self-initialises on ``UndefinedTableError`` against a real store, so a
    failure reaching this ``except`` is a store that cannot write versions
    at all — a version must never roll back a human act whose mechanism
    already ran.
    """
    try:
        from hermes_cli.goal_graph_versions import GoalGraphVersionStore

        return await GoalGraphVersionStore(tree.registry._store).record_version(
            tree, principal, goal, actor=subject, connection=conn
        )
    except Exception:  # noqa: BLE001 - versioning never blocks the decision
        logger.warning(
            "goal_activations: graph version append failed", exc_info=True
        )
        return None


def _result(row: Dict[str, Any], *, detail: Dict[str, Any]) -> Dict[str, Any]:
    resolved_at = row.get("resolved_at")
    return {
        "sid": row["sid"],
        "type": row["type"],
        "status": row["status"],
        "resolved_by": row.get("resolved_by"),
        "resolved_at": (
            resolved_at.isoformat()
            if hasattr(resolved_at, "isoformat")
            else resolved_at
        ),
        "detail": detail,
    }


async def activate(
    tree,
    principal,
    *,
    goal,
    row: Dict[str, Any],
    subject: str,
    overrides: Optional[Dict[str, Any]] = None,
    conn,
    pconn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Run the row's mechanism and mark it ``active``.

    ``goal``/``row`` come pre-resolved by the route (C2 already enforced).
    Re-activating an ``active`` row returns its state without re-running the
    mechanism; a ``declined`` row is a 409 — tombstones stay tombstones.
    """
    status = str(row.get("status") or "")
    if status == "active":
        return _result(row, detail={"already": True})
    if status != "suggested":
        raise SuggestionConflictError(
            f"suggestion {row['sid']} is {status or 'resolved'} — "
            "only a pending suggestion can be activated"
        )
    executor = _EXECUTORS.get(str(row.get("type") or ""))
    if executor is None:
        raise ValueError(f"unknown suggestion type {row.get('type')!r}")
    ctx = _Ctx(
        tree=tree,
        principal=principal,
        subject=subject,
        goal=goal,
        row=row,
        payload=_as_dict(row.get("payload_json")),
        evidence=_as_dict(row.get("evidence_json")),
        overrides=overrides or {},
        conn=conn,
        pconn=pconn,
    )
    maybe_awaitable = executor(ctx)
    if hasattr(maybe_awaitable, "__await__"):
        detail = await maybe_awaitable
    else:
        detail = maybe_awaitable
    edge = await _flip_edge(conn, row, to="observed")
    if edge is not None:
        detail = {**detail, "edge": edge}
    # PR7: every successful activate appends a graph version of the
    # focused-goal scope — the edge flip above already changed the graph,
    # so the version records post-activation state. Declines stay out of
    # versioning (they only delete a suggested edge).
    version = await _record_graph_version(
        tree, principal, goal=goal, subject=subject, conn=conn
    )
    if version is not None:
        detail = {**detail, "version": version["version"]}
    await _resolve(
        conn, goal_id=row["goal_id"], sid=row["sid"], status="active",
        subject=subject,
    )
    row = {**row, "status": "active", "resolved_by": subject}
    return _result(row, detail=detail)


async def decline(
    tree,
    principal,
    *,
    goal,
    row: Dict[str, Any],
    subject: str,
    conn,
) -> Dict[str, Any]:
    """Mark the row ``declined`` and drop its suggested correlation edge —
    the tombstone means later suggestion passes never re-propose it."""
    status = str(row.get("status") or "")
    if status == "declined":
        return _result(row, detail={"already": True})
    if status != "suggested":
        raise SuggestionConflictError(
            f"suggestion {row['sid']} is {status or 'resolved'} — "
            "only a pending suggestion can be declined"
        )
    edge = await _flip_edge(conn, row, to="drop")
    await _resolve(
        conn, goal_id=row["goal_id"], sid=row["sid"], status="declined",
        subject=subject,
    )
    row = {**row, "status": "declined", "resolved_by": subject}
    detail: Dict[str, Any] = {}
    if edge is not None:
        detail["edge"] = edge
    return _result(row, detail=detail)


__all__ = [
    "ExecutorError",
    "SuggestionConflictError",
    "activate",
    "decline",
    "_row_for",
    "_require_writable",
]
