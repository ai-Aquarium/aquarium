"""The Goal Atlas read API — one goal and the working set around it.

The Atlas page (plans/2026-12-01-goal-atlas-correlation-ui.md, v7) renders
**one goal at a time**: its metrics and score, the hierarchy it sits in, the
correlation edges ``goal_correlations`` has observed (projects / skills /
data / agents), and — once PR5/PR7 land — pending suggestions and graph
versions. This endpoint assembles that payload. It is read-only and adds no
model tools.

Scope follows the same contract-C2 rules as the rest of the goal surfaces:
a goal the caller cannot read is a 404, indistinguishable from one that does
not exist — answering differently would confirm another member's private
goal exists.

Mounted by ``web_server.py`` beside :mod:`hermes_cli.goals_api`.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/registry/goals")


async def _resolve_principal(request: Request, *, allow_as: bool = True):
    """The acting principal — same convention as ``goals_api``: a read may be
    narrowed by an owner/admin via ``?as=``, which only ever shrinks the C2
    view."""
    from hermes_cli.web_server import _comms_resolve_principal

    return await _comms_resolve_principal(request, allow_as=allow_as)


def _tree():
    from hermes_cli.goal_purpose import default_tree_store

    return default_tree_store()


async def _ready(tree) -> bool:
    """Whether the FG-29 columns exist yet — same check ``goals_api`` runs.

    A box that has the FG-04 ``goals`` table but not this migration has no
    goal tree; a 503 that says so beats a 500 that reads like a bug.
    """
    if not tree.registry._store.dsn:
        return False
    conn = await tree.registry._connect()
    try:
        return (
            await conn.fetchval(
                """SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'goals' AND column_name = 'tier'""",
            )
            is not None
        )
    except Exception as exc:  # noqa: BLE001 - an absent table is an empty page
        logger.debug("goals atlas api: not ready (%s)", exc)
        return False
    finally:
        await conn.close()


def _as_dict(value: Any) -> Dict[str, Any]:
    """A jsonb column's content — asyncpg hands it back as text; fixtures and
    any codec-bound connection hand back a mapping. Both land as a dict."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


def _score(metrics) -> Optional[int]:
    """A node's score chip: the registry's own metric scoring ×100.

    An unmeasured goal answers ``None`` rather than ``0`` — a goal nobody set
    a target for has not failed (``goal_tree``'s rollup rule, applied to the
    flat ``score_from_metrics`` computation the registry already uses).
    """
    from hermes_cli.gts import score_from_metrics

    if not any(metric.is_measurable() for metric in metrics):
        return None
    return round(score_from_metrics(metrics))


def _metric_rows(goal, metrics, progress, now: datetime) -> List[Dict[str, Any]]:
    """Metric rows for the hero strip, with a computed state per metric.

    ``value`` prefers the newest ``goal_progress`` entry for the metric (the
    freshest measurement) and falls back to ``goal_metrics.current``. ``state``
    is ``unmeasured`` (no target) → ``stale`` (the monitor's cadence rule, run
    against the metric's latest progress entry) → ``achieved`` →
    ``in_progress``.
    """
    from hermes_cli.goal_registry import _is_stale

    latest: Dict[str, Dict[str, Any]] = {}
    for row in progress:  # list_progress returns oldest first — keep the last
        name = row.get("metric_name")
        if name:
            latest[name] = row

    rows = []
    for metric in metrics:
        entry = latest.get(metric.name)
        measured_at = entry["ts"] if entry else None
        value = (
            entry["value"]
            if entry is not None and entry.get("value") is not None
            else metric.current
        )
        if not metric.is_measurable():
            state = "unmeasured"
        elif _is_stale(metric.cadence, measured_at, now):
            state = "stale"
        elif metric.achieved:
            state = "achieved"
        else:
            state = "in_progress"
        rows.append({
            "name": metric.name,
            "value": value,
            "target": metric.target,
            "unit": metric.unit,
            "direction": metric.direction,
            "primary": metric.name == goal.primary_metric,
            "state": state,
        })
    return rows


def _edge_payload(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ref": row["ref"],
        "kind": row["kind"],
        "edge_source": row["edge_source"],
        "evidence": _as_dict(row.get("evidence_json")),
        "outcome_stats": _as_dict(row.get("outcome_stats_json")),
        "run_count": int(row.get("run_count") or 0),
        "first_seen_at": _iso(row.get("first_seen_at")),
        "last_seen_at": _iso(row.get("last_seen_at")),
    }


def _filter_for_agent(edges: List[Dict[str, Any]], agent: str) -> List[Dict[str, Any]]:
    """Scope the edge set to one profile's contribution (the v5 Agent filter).

    Attribution lives in the edges' evidence: an agent edge names the projects
    that profile ran, a skill edge the profiles that used it, and playbook /
    data edges the project they hang off. A profile with no agent edge on the
    goal simply has an empty working set.
    """
    agent_projects = set()
    for edge in edges:
        if edge["kind"] == "agent" and edge["ref"] == agent:
            agent_projects.update(edge["evidence"].get("projects") or [])

    def keep(edge: Dict[str, Any]) -> bool:
        evidence = edge["evidence"]
        if edge["kind"] == "agent":
            return edge["ref"] == agent
        if edge["kind"] == "project":
            return edge["ref"] in agent_projects
        if edge["kind"] == "skill":
            return agent in (evidence.get("profiles") or [])
        # playbook / data edges are attributed via the project they hang off.
        return (evidence.get("project_slug") or "") in agent_projects

    return [edge for edge in edges if keep(edge)]


def _agents_payload(agent_edges: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The AGENTS ON THIS GOAL rail: runs, outcome delta, evidence share.

    ``share`` is that profile's run share of *all* agent work on the goal —
    filtering the page to one agent does not inflate its share to 100%.
    ``delta`` is a per-agent outcome signal when the edge carries one
    (``score_user_avg`` today; the metric-Δ attribution PR5 adds rides the
    same field); ``None`` when there is no outcome evidence, which is not
    zero.
    """
    total = sum(edge["run_count"] for edge in agent_edges)
    rows = []
    for edge in agent_edges:
        stats = edge["outcome_stats"]
        delta = stats.get("delta", stats.get("score_user_avg"))
        rows.append({
            "profile": edge["ref"],
            "runs": edge["run_count"],
            "delta": delta,
            "share": (edge["run_count"] / total) if total else 0.0,
        })
    return sorted(rows, key=lambda row: (-row["runs"], row["profile"]))


async def _correlation_edges(tree, principal, goal_id, conn) -> List[Dict[str, Any]]:
    """The goal's correlation edges; ``[]`` while the rollup table is absent.

    ``goal_correlations`` is created by the PR1 writer's ``initialize()`` —
    an install that has never refreshed correlations has an empty edge set to
    show, not a 500.
    """
    from hermes_cli.goal_correlations import GoalCorrelationStore

    try:
        return await GoalCorrelationStore(tree.registry._store).list_edges(
            principal, goal_id, connection=conn
        )
    except Exception as exc:  # noqa: BLE001 - narrowed below
        if type(exc).__name__ == "UndefinedTableError":
            return []
        raise


async def _suggestion_rows(tree, principal, goal_id, conn) -> List[Dict[str, Any]]:
    """Pending suggestion rows; ``[]`` while the PR5 table is absent."""
    from hermes_cli.goal_suggestions import GoalSuggestionStore

    try:
        return await GoalSuggestionStore(tree.registry._store).list_suggestions(
            principal, goal_id, connection=conn
        )
    except Exception as exc:  # noqa: BLE001 - narrowed below
        if type(exc).__name__ == "UndefinedTableError":
            return []
        raise


async def _version_rows(tree, principal, goal_id, conn) -> List[Dict[str, Any]]:
    """Version-rail summaries (newest first); ``[]`` while the PR7 table is
    absent."""
    from hermes_cli.goal_graph_versions import GoalGraphVersionStore

    try:
        return await GoalGraphVersionStore(tree.registry._store).list_versions(
            principal, goal_id, connection=conn
        )
    except Exception as exc:  # noqa: BLE001 - narrowed below
        if type(exc).__name__ == "UndefinedTableError":
            return []
        raise


async def _pending_counts(tree, goal_ids: List[str], conn) -> Dict[str, int]:
    """Pending suggestion count per goal id, for the tree's amber dots."""
    if not goal_ids:
        return {}
    try:
        rows = await conn.fetch(
            """
            SELECT goal_id, COUNT(*) AS n
            FROM goal_suggestions
            WHERE goal_id = ANY($1::uuid[]) AND status = 'suggested'
            GROUP BY goal_id
            """,
            goal_ids,
        )
        return {str(row["goal_id"]): int(row["n"]) for row in rows}
    except Exception as exc:  # noqa: BLE001 - narrowed below
        if type(exc).__name__ == "UndefinedTableError":
            return {}
        raise


def _suggestion_payload(row: Dict[str, Any]) -> Dict[str, Any]:
    payload = _as_dict(row.get("payload_json"))
    return {
        "sid": row["sid"],
        "type": row["type"],
        "status": row["status"],
        "attach_goal_id": row["attach_goal_id"],
        "attach_ref": row["attach_ref"],
        "label": payload.get("title") or row["attach_ref"] or "",
        "description": payload.get("description") or "",
        "target": payload.get("target"),
        "evidence": _as_dict(row.get("evidence_json")),
        "confidence": row["confidence"],
    }


@router.get("/{goal_id}/atlas")
async def get_goal_atlas(goal_id: str, request: Request) -> Dict[str, Any]:
    """The Goal Atlas payload for one goal the caller may read.

    ``?agent=<profile>`` scopes edges and the agents rail to that profile's
    contribution — a query param on the same correlation set, not a separate
    dataset (v5 Agent filter).
    """
    principal = await _resolve_principal(request)
    agent = (request.query_params.get("agent") or "").strip() or None
    tree = _tree()
    if not await _ready(tree):
        raise HTTPException(status_code=503, detail="Goal registry is not available")
    registry = tree.registry
    conn = await registry._connect()
    try:
        goal = await registry.get_goal(principal, goal_id, connection=conn)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        metrics = await registry.list_metrics(principal, goal_id, connection=conn)
        progress = await registry.list_progress(principal, goal_id, connection=conn)
        goals = await registry.list_goals(principal, connection=conn)
        chain = await tree.ladder(principal, goal_id, connection=conn)
        raw_edges = await _correlation_edges(tree, principal, goal_id, conn)
        raw_suggestions = await _suggestion_rows(tree, principal, goal_id, conn)
        raw_versions = await _version_rows(tree, principal, goal_id, conn)

        node_metrics: Dict[str, list] = {goal.id: metrics}

        async def metrics_for(node):
            cached = node_metrics.get(node.id)
            if cached is None:
                cached = await registry.list_metrics(
                    principal, node.id, connection=conn
                )
                node_metrics[node.id] = cached
            return cached

        now = datetime.now(timezone.utc)
        metric_rows = _metric_rows(goal, metrics, progress, now)

        path_ids = {node.id for node in chain}
        children_of: Dict[Optional[str], list] = {}
        for candidate in goals:
            children_of.setdefault(candidate.parent_goal_id, []).append(candidate)
        emitted: List[tuple] = []

        def emit(node, depth: int) -> None:
            kids = children_of.get(node.id, [])
            emitted.append((node, depth, len(kids)))
            if node.id in path_ids:
                for child in kids:
                    emit(child, depth + 1)

        emit(chain[-1] if chain else goal, 0)
        pending = await _pending_counts(
            tree, [node.id for node, _depth, _n in emitted], conn
        )
        tree_rows = []
        for node, depth, n_children in emitted:
            tree_rows.append({
                "id": node.id,
                "title": node.title,
                "score": _score(await metrics_for(node)),
                "depth": depth,
                "children_hint": n_children,
                "pending_n": pending.get(node.id, 0),
            })

        edges = [_edge_payload(row) for row in raw_edges]
        # Shares are computed against *all* agent work on the goal, so the
        # filtered rail still says how much of the goal the agent drove.
        agents = _agents_payload([edge for edge in edges if edge["kind"] == "agent"])
        if agent is not None:
            edges = _filter_for_agent(edges, agent)
            agents = [row for row in agents if row["profile"] == agent]

        grouped: Dict[str, List[Dict[str, Any]]] = {
            "projects": [],
            "skills": [],
            "data": [],
            "agents": [],
        }
        for edge in edges:
            key = {
                "project": "projects",
                "skill": "skills",
                "data": "data",
                "agent": "agents",
            }.get(edge["kind"])
            if key is not None:
                grouped[key].append(edge)
            elif edge["kind"] == "playbook":
                grouped.setdefault("playbooks", []).append(edge)

        primary = next((m for m in metrics if m.name == goal.primary_metric), None)
        return {
            "goal": {
                "id": goal.id,
                "title": goal.title,
                "score": _score(metrics),
                "level": len(chain) - 1,
                # Breadcrumb, root first, ending at the focused goal.
                "path": [
                    {"id": node.id, "title": node.title} for node in reversed(chain)
                ],
                "measurable": goal.primary_metric is not None,
                # Where the primary measure's ``current`` refreshes from —
                # "manual" when the metric carries no source_query.
                "source": ((primary.source_query or "manual") if primary else None),
            },
            "metrics": metric_rows,
            "tree": tree_rows,
            "edges": grouped,
            "agents": agents,
            "suggestions": [_suggestion_payload(row) for row in raw_suggestions],
            "versions": raw_versions,
        }
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# Suggestion decisions — POST …/atlas/suggestions/{sid}/activate | /decline
# ---------------------------------------------------------------------------
#
# Suggestion rows are proposals, not changes: activating one runs the real
# mechanism (a ``project_links`` row, a metric write, an FG-19 grant) and
# flips its suggested correlation edge to observed; declining tombstones the
# row so it is never re-suggested. Both are §8.1 human acts — the same
# ``_require_human`` gate the playbook-activation and output-acceptance
# routes pass — and writes always resolve the acting principal, never ``?as=``.


async def _require_human(request: Request, act: str) -> str:
    """The §8.1 verified-session gate — the same seam the projects API uses."""
    from hermes_cli.projects_api import _require_human as _gate

    return await _gate(request, act)


async def _record_decision(
    tree, principal, *, action: str, goal, row: Dict[str, Any],
    subject: str, detail: Dict[str, Any],
) -> None:
    """C5 audit for a suggestion decision, through the same
    ``GoalManagementService._record_change`` sink the comms goal endpoints
    write. Best-effort: a broken audit sink must not roll back a human act
    whose mechanism already ran."""
    try:
        from hermes_cli.web_server import _comms_goal_service

        service = await _comms_goal_service()
        await service._record_change(
            principal,
            action=action,
            target_ref=str(goal.id),
            visibility=goal.visibility,
            payload={
                "surface": "web",
                "sid": row["sid"],
                "type": row["type"],
                "subject": subject,
                "detail": detail,
            },
        )
    except Exception:  # noqa: BLE001 - observability, never a blocker
        logger.warning("goals atlas api: decision audit failed", exc_info=True)


async def _decide(
    goal_id: str, sid: str, request: Request, *, action: str
) -> Dict[str, Any]:
    from hermes_cli import goal_activations
    from hermes_cli.goal_tree import GoalTreeError

    act_label = (
        "activating a goal suggestion"
        if action == "activate"
        else "declining a goal suggestion"
    )
    principal = await _resolve_principal(request, allow_as=False)
    subject = await _require_human(request, act_label)
    overrides: Dict[str, Any] = {}
    if action == "activate":
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - an empty body is a plain activate
            body = None
        if isinstance(body, dict):
            overrides = body
    tree = _tree()
    if not await _ready(tree):
        raise HTTPException(status_code=503, detail="Goal registry is not available")
    registry = tree.registry
    conn = await registry._connect()
    try:
        goal = await registry.get_goal(principal, goal_id, connection=conn)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        row = await goal_activations._row_for(conn, goal_id, sid)
        if row is None:
            raise HTTPException(status_code=404, detail="Suggestion not found")
        try:
            goal_activations._require_writable(principal, goal)
            if action == "activate":
                result = await goal_activations.activate(
                    tree, principal, goal=goal, row=row,
                    subject=subject, overrides=overrides, conn=conn,
                )
            else:
                result = await goal_activations.decline(
                    tree, principal, goal=goal, row=row,
                    subject=subject, conn=conn,
                )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (
            goal_activations.SuggestionConflictError,
            GoalTreeError,
        ) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - the mechanism refused mid-run
            logger.warning(
                "goals atlas api: %s %s failed", action, sid, exc_info=True
            )
            raise HTTPException(
                status_code=502, detail=f"{action} failed: {exc}"
            ) from exc
        await _record_decision(
            tree, principal, action=f"goal.suggestion_{action}",
            goal=goal, row=row, subject=subject,
            detail=result.get("detail") or {},
        )
        return result
    finally:
        await conn.close()


@router.post("/{goal_id}/atlas/suggestions/{sid}/activate")
async def activate_goal_suggestion(
    goal_id: str, sid: str, request: Request
) -> Dict[str, Any]:
    """Run the mechanism one pending suggestion proposes, as the human who
    confirmed it. The body's optional overrides (``name``/``target``/
    ``metric_name``/``title``/``primary``) fill fields the suggestion's
    payload does not carry — e.g. a ``new_metric`` needs its name."""
    return await _decide(goal_id, sid, request, action="activate")


@router.post("/{goal_id}/atlas/suggestions/{sid}/decline")
async def decline_goal_suggestion(
    goal_id: str, sid: str, request: Request
) -> Dict[str, Any]:
    """Tombstone one pending suggestion — it will not be suggested again."""
    return await _decide(goal_id, sid, request, action="decline")


# ---------------------------------------------------------------------------
# Graph versions — the read-only snapshot + the append-only restore (PR7)
# ---------------------------------------------------------------------------


@router.get("/{goal_id}/atlas/versions/{version}")
async def get_goal_atlas_version(
    goal_id: str, version: int, request: Request
) -> Dict[str, Any]:
    """One recorded version — full snapshot + delta — for the view/compare
    modes. Same C2-404 contract as the atlas payload."""
    from hermes_cli.goal_graph_versions import GoalGraphVersionStore

    principal = await _resolve_principal(request)
    tree = _tree()
    if not await _ready(tree):
        raise HTTPException(status_code=503, detail="Goal registry is not available")
    registry = tree.registry
    conn = await registry._connect()
    try:
        goal = await registry.get_goal(principal, goal_id, connection=conn)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        row = await GoalGraphVersionStore(registry._store).get_version(
            principal, goal_id, version, connection=conn
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Version not found")
        return row
    finally:
        await conn.close()


@router.post("/{goal_id}/atlas/versions/{version}/restore")
async def restore_goal_atlas_version(
    goal_id: str, version: int, request: Request
) -> Dict[str, Any]:
    """Copy version ``version`` forward as a new version — history is
    append-only, so restore is a human-gated write like a suggestion
    decision, never a mutation of old rows."""
    from hermes_cli import goal_activations
    from hermes_cli.goal_graph_versions import GoalGraphVersionStore

    principal = await _resolve_principal(request, allow_as=False)
    subject = await _require_human(request, "restoring a goal atlas version")
    tree = _tree()
    if not await _ready(tree):
        raise HTTPException(status_code=503, detail="Goal registry is not available")
    registry = tree.registry
    conn = await registry._connect()
    try:
        goal = await registry.get_goal(principal, goal_id, connection=conn)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        try:
            goal_activations._require_writable(principal, goal)
            result = await GoalGraphVersionStore(registry._store).restore_version(
                tree, principal, goal,
                version=version, actor=subject, connection=conn,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        await _record_decision(
            tree, principal, action="goal.version_restore",
            goal=goal,
            row={"sid": f"v{version}", "type": "version_restore"},
            subject=subject,
            detail=result,
        )
        return result
    finally:
        await conn.close()


@router.post("/atlas/suggest-run")
async def run_suggestion_pass_now(request: Request) -> Dict[str, Any]:
    """Spawn ``hermes goal suggest`` in the background — a §8.1 human act.

    The pass refreshes marked correlations and runs every suggestion
    generator over the active goals (the same work the weekly review-pass
    and the nightly ``hermes-goal-suggest`` timer perform). Tail progress
    via ``/api/actions/goal-suggest/status``.
    """
    await _resolve_principal(request, allow_as=False)
    await _require_human(request, "run the goal suggestion pass")
    from hermes_cli.web_server import _spawn_hermes_action

    try:
        proc = _spawn_hermes_action(["goal", "suggest"], "goal-suggest")
    except Exception as exc:  # noqa: BLE001 - spawn surface
        raise HTTPException(
            status_code=500, detail=f"Could not start the suggestion pass: {exc}"
        ) from exc
    return {"ok": True, "name": "goal-suggest", "pid": proc.pid}


@router.get("/atlas/suggest-run/status")
async def suggestion_pass_status(request: Request) -> Dict[str, Any]:
    """Whether the "Evaluate now" pass is still running, and its exit code.

    Any signed-in user may start the pass, so any signed-in user may poll it.
    The admin-only ``/api/actions/{name}/status`` also tails the log, which
    names other people's goals; this returns only the liveness fields.
    """
    await _resolve_principal(request, allow_as=False)
    from hermes_cli.web_server import get_action_status

    status = await get_action_status("goal-suggest", lines=1)
    return {
        "name": "goal-suggest",
        "running": status["running"],
        "exit_code": status["exit_code"],
    }


__all__ = ["router"]
