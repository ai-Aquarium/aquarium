"""The goal measurements API — metric CRUD and rollup weights.

Mounted by ``web_server.py`` beside :mod:`hermes_cli.goals_atlas_api`, under
the same ``/api/registry/goals`` prefix. It backs the measurements section of
the entity-goal settings page
(``plans/2026-12-03-goal-measurements-and-project-linking.md``):

* **Metrics** are the FG-04 ``goal_metrics`` rows — POST/PATCH/DELETE plus a
  primary-metric designation. ``current`` updates go through
  ``GoalRegistryStore.set_metric_value`` so the goal_progress note/audit path
  stays intact.
* **Weights** are scoring policy: metric ``weights`` and per-child rollup
  ``child_weights`` live inside the goal's evaluation method — the existing
  user-owned, agent-locked, audited home — never in a new table. A PUT merges
  the new maps into the stored ``method_json``, preserving every other key
  (``measurable``, ``observation``, ``scoring``, ``state_scores``), and
  normalises each group to sum to exactly 100 (the UI's sibling-weights
  invariant).
* **Suggest** returns deterministic agent-proposed defaults: an equal split
  across measurable metrics, and ``priority_weight``-normalised child
  weights. No LLM call — adopting the suggestion never moves a score.

Scope follows contract C2 like the rest of the goal surface: a goal the
caller cannot read is a 404. Every write is a §8.1 human act — the same
``_require_human`` + owner/viewer check + ``_record_change`` audit convention
the Atlas decision routes and comms goal endpoints use.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/registry/goals")


async def _resolve_principal(request: Request, *, allow_as: bool = True):
    """The acting principal — same convention as ``goals_api``: a read may be
    narrowed by an owner/admin via ``?as=``; a write never can."""
    from hermes_cli.web_server import _comms_resolve_principal

    return await _comms_resolve_principal(request, allow_as=allow_as)


def _tree():
    from hermes_cli.goal_purpose import default_tree_store

    return default_tree_store()


async def _ready(tree) -> bool:
    """Whether the FG-29 columns exist yet — same check ``goals_api`` runs."""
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
        logger.debug("goal measurements api: not ready (%s)", exc)
        return False
    finally:
        await conn.close()


async def _require_human(request: Request, act: str) -> str:
    """The §8.1 verified-session gate — the same seam the projects API uses."""
    from hermes_cli.projects_api import _require_human as _gate

    return await _gate(request, act)


def _centre(tree):
    """The GTS Centre over the tree's store — owner of evaluation methods."""
    from hermes_cli.gts import GtsCentre

    return GtsCentre(tree.registry._store)


def _as_float(value: Any) -> Optional[float]:
    """Coerce a JSON scalar to ``float``; ``None`` for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _percentages(shares: Mapping[str, float]) -> Dict[str, float]:
    """Split 100.0 across ``shares`` proportionally, one decimal place.

    Every entry but the last is rounded to a tenth; the last absorbs the
    residual so the group sums to *exactly* 100.0 — the storage contract the
    weight editor holds. A pathologically wide map could round the last share
    below zero, so any deficit is reclaimed from the largest entries: no
    stored weight is ever negative.
    """
    items = [(str(k), float(v)) for k, v in shares.items()]
    total = sum(value for _, value in items)
    result: Dict[str, float] = {}
    running = 0.0
    for key, value in items[:-1]:
        share = round(value * 100.0 / total, 1)
        result[key] = share
        running = round(running + share, 1)
    last = items[-1][0]
    result[last] = round(100.0 - running, 1)
    if result[last] < 0:
        deficit = -result[last]
        result[last] = 0.0
        for key in sorted(result, key=result.get, reverse=True):
            take = round(min(result[key], deficit), 1)
            result[key] = round(result[key] - take, 1)
            deficit = round(deficit - take, 1)
            if deficit <= 0:
                break
    return result


def _coerce_weight_map(raw: Any, field: str) -> Dict[str, float]:
    """Validate a ``{name: pct}`` body map: every value ≥ 0, total > 0."""
    if not isinstance(raw, Mapping) or not raw:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be a non-empty object of name → pct",
        )
    resolved: Dict[str, float] = {}
    for key, value in raw.items():
        number = _as_float(value)
        if number is None or number < 0:
            raise HTTPException(
                status_code=400,
                detail=f"{field}[{key!r}] must be a number ≥ 0",
            )
        resolved[str(key)] = number
    if sum(resolved.values()) <= 0:
        raise HTTPException(
            status_code=400, detail=f"{field} must total more than 0"
        )
    return resolved


def _metric_payload(metric, primary_metric: Optional[str]) -> Dict[str, Any]:
    return {
        "name": metric.name,
        "target": metric.target,
        "current": metric.current,
        "unit": metric.unit,
        "source_query": metric.source_query,
        "cadence": metric.cadence,
        "direction": metric.direction,
        "primary": metric.name == primary_metric,
    }


async def _children_with_scores(tree, principal, goal_id, conn):
    """Direct children (C2-scoped) + their persisted rollup scores.

    ``goals.score`` is the column ``GtsCentre._recompute_goal_score`` writes —
    the number the parent's rollup actually consumed. ``None`` while a child
    has never been scored (non-measurable children score ``None``, not 0).
    """
    children = await tree.children(principal, goal_id, connection=conn)
    scores: Dict[str, Optional[float]] = {}
    if children:
        try:
            rows = await conn.fetch(
                "SELECT id, score FROM goals WHERE id = ANY($1::uuid[])",
                [child.id for child in children],
            )
            scores = {str(row["id"]): row["score"] for row in rows}
        except Exception as exc:  # noqa: BLE001 - narrowed below
            if type(exc).__name__ in ("UndefinedColumnError", "UndefinedTableError"):
                scores = {}
            else:
                raise
    return children, scores


def _method_block(method: Mapping[str, object], *, has_method: bool) -> Dict[str, Any]:
    from hermes_cli.gts import _method_child_weights, _method_weights, method_is_measurable

    return {
        "measurable": method_is_measurable(method),
        "weights": _method_weights(method),
        "child_weights": _method_child_weights(method),
        "has_method": has_method,
    }


def _child_rows(children, scores, child_weights) -> List[Dict[str, Any]]:
    """Per-child rows with the rollup weight the parent would apply.

    ``weight`` is the stored ``child_weights`` pct when the parent names the
    child, else the ``priority_weight``-normalised pct the rollup falls back
    to — ``weight_source`` says which the number is.
    """
    from hermes_cli.goals import priority_weight

    priority_pcts = (
        _percentages(
            {child.id: float(priority_weight(child.priority)) for child in children}
        )
        if children
        else {}
    )
    rows = []
    for child in children:
        if child.id in child_weights:
            weight, source = child_weights[child.id], "stored"
        else:
            weight, source = priority_pcts.get(child.id), "priority"
        rows.append({
            "id": child.id,
            "title": child.title,
            "score": scores.get(child.id),
            "weight": weight,
            "weight_source": source,
        })
    return rows


async def _record_write(
    principal,
    *,
    action: str,
    goal,
    subject: str,
    detail: Dict[str, Any],
) -> None:
    """C5 audit for a measurements write, through the same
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
                "subject": subject,
                "detail": detail,
            },
        )
    except Exception:  # noqa: BLE001 - observability, never a blocker
        logger.warning("goal measurements api: audit failed", exc_info=True)


async def _writable_goal(goal_id: str, request: Request, act: str) -> Tuple:
    """Resolve caller + verified human + a goal both may write.

    Returns ``(principal, subject, tree, conn, goal)``; the caller owns
    ``conn``. Refusals: 404 an invisible goal (C2), 403 a viewer or a
    non-owner member (the goal-management write convention).
    """
    from hermes_cli import goal_activations

    principal = await _resolve_principal(request, allow_as=False)
    subject = await _require_human(request, act)
    tree = _tree()
    if not await _ready(tree):
        raise HTTPException(status_code=503, detail="Goal registry is not available")
    conn = await tree.registry._connect()
    try:
        goal = await tree.registry.get_goal(principal, goal_id, connection=conn)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        try:
            goal_activations._require_writable(principal, goal)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
    except BaseException:
        await conn.close()
        raise
    return principal, subject, tree, conn, goal


def _map_error(exc: Exception) -> HTTPException:
    """The repo's error→status convention: 400 invalid / 403 gate /
    404 missing / 409 conflict."""
    from hermes_cli.goal_tree import GoalTreeError
    from hermes_cli.gts import GtsAuthorityError

    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, (PermissionError, GtsAuthorityError)):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, GoalTreeError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


# ---------------------------------------------------------------------------
# Reads — the measurements page payload + the agent's proposed defaults
# ---------------------------------------------------------------------------


@router.get("/{goal_id}/measurements")
async def get_goal_measurements(goal_id: str, request: Request) -> Dict[str, Any]:
    """Metrics, the stored weight maps, and the children rollup weights."""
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
        metrics = await registry.list_metrics(principal, goal_id, connection=conn)
        method_row = await _centre(tree).get_evaluation_method(
            principal, "goal", goal_id, connection=conn
        )
        children, scores = await _children_with_scores(
            tree, principal, goal_id, conn
        )
    finally:
        await conn.close()
    from hermes_cli.gts import _method_child_weights

    method = dict(method_row.method) if method_row is not None else {}
    child_weights = _method_child_weights(method)
    return {
        "metrics": [_metric_payload(m, goal.primary_metric) for m in metrics],
        "method": _method_block(method, has_method=method_row is not None),
        "children": _child_rows(children, scores, child_weights),
    }


@router.get("/{goal_id}/measurements/suggest")
async def suggest_goal_measurements(goal_id: str, request: Request) -> Dict[str, Any]:
    """Agent-proposed weight defaults — deterministic, no LLM.

    Metric weights are an equal split across *measurable* metrics; child
    weights are ``priority_weight`` normalised to 100 — identical to the
    default rollup, so adopting the suggestion never moves a score.
    """
    from hermes_cli.goals import priority_weight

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
        metrics = await registry.list_metrics(principal, goal_id, connection=conn)
        children = await tree.children(principal, goal_id, connection=conn)
    finally:
        await conn.close()
    measurable = [m for m in metrics if m.is_measurable()]
    return {
        "weights": (
            _percentages({m.name: 1.0 for m in measurable}) if measurable else {}
        ),
        "child_weights": (
            _percentages(
                {
                    child.id: float(priority_weight(child.priority))
                    for child in children
                }
            )
            if children
            else {}
        ),
    }


# ---------------------------------------------------------------------------
# Weights — merged into the goal's user-owned evaluation method
# ---------------------------------------------------------------------------


@router.put("/{goal_id}/measurements")
async def put_goal_measurements(goal_id: str, request: Request) -> Dict[str, Any]:
    """Set metric weights and/or child rollup weights (each normalised to
    sum to exactly 100), merged into the existing method — every other key
    (``measurable``, ``observation``, ``scoring``, ``state_scores``) is
    preserved."""
    principal, subject, tree, conn, goal = await _writable_goal(
        goal_id, request, "editing a goal's measurements"
    )
    try:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001 - a body we cannot parse is invalid
            raise HTTPException(status_code=400, detail="invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be an object")
        registry = tree.registry
        updates: Dict[str, Dict[str, float]] = {}
        if body.get("weights") is not None:
            weights = _coerce_weight_map(body["weights"], "weights")
            metric_names = {
                m.name
                for m in await registry.list_metrics(
                    principal, goal_id, connection=conn
                )
            }
            unknown = [name for name in weights if name not in metric_names]
            if unknown:
                raise HTTPException(
                    status_code=400,
                    detail=f"unknown metric(s): {', '.join(sorted(unknown))}",
                )
            updates["weights"] = _percentages(weights)
        if body.get("child_weights") is not None:
            child_weights = _coerce_weight_map(body["child_weights"], "child_weights")
            children, _scores = await _children_with_scores(
                tree, principal, goal_id, conn
            )
            child_ids = {child.id for child in children}
            unknown = [cid for cid in child_weights if cid not in child_ids]
            if unknown:
                raise HTTPException(
                    status_code=400,
                    detail=f"not a child of this goal: {', '.join(sorted(unknown))}",
                )
            updates["child_weights"] = _percentages(child_weights)
        if not updates:
            raise HTTPException(status_code=400, detail="nothing to update")

        centre = _centre(tree)
        try:
            method_row = await centre.get_evaluation_method(
                principal, "goal", goal_id, connection=conn
            )
            # The whole method_json is upserted — merge, never replace.
            method = dict(method_row.method) if method_row is not None else {}
            method.update(updates)
            written = await centre.set_evaluation_method(
                principal, "goal", goal_id, method, actor="user", connection=conn
            )
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _map_error(exc) from exc
    finally:
        await conn.close()
    await _record_write(
        principal,
        action="goal.measurements_update",
        goal=goal,
        subject=subject,
        detail=updates,
    )
    return {"method": _method_block(written.method, has_method=True)}


# ---------------------------------------------------------------------------
# Metric CRUD — the FG-04 goal_metrics rows
# ---------------------------------------------------------------------------


@router.post("/{goal_id}/metrics")
async def add_goal_metric(goal_id: str, request: Request) -> Dict[str, Any]:
    """Attach a metric (upsert by name) to a goal the caller may write."""
    from hermes_cli.goals import GoalMetric, _METRIC_DIRECTIONS

    principal, subject, tree, conn, goal = await _writable_goal(
        goal_id, request, "adding a goal metric"
    )
    try:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001 - a body we cannot parse is invalid
            raise HTTPException(status_code=400, detail="invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be an object")
        name = str(body.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="metric name is required")
        for field in ("target", "current"):
            if body.get(field) is not None and _as_float(body[field]) is None:
                raise HTTPException(
                    status_code=400, detail=f"{field} must be numeric"
                )
        target = _as_float(body.get("target")) if "target" in body else None
        current = _as_float(body.get("current")) if "current" in body else None
        direction = str(body.get("direction") or "at_least")
        if direction not in _METRIC_DIRECTIONS:
            raise HTTPException(
                status_code=400, detail=f"unknown direction {direction!r}"
            )
        metric = GoalMetric(
            name=name,
            target=target,
            current=current if current is not None else 0.0,
            unit=str(body.get("unit") or "").strip(),
            source_query=str(body.get("source_query") or "").strip(),
            cadence=str(body.get("cadence") or "").strip(),
            direction=direction,
        )
        try:
            written = await tree.registry.add_metric(
                principal, goal_id, metric, connection=conn
            )
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _map_error(exc) from exc
    finally:
        await conn.close()
    await _record_write(
        principal,
        action="goal.metric_add",
        goal=goal,
        subject=subject,
        detail={"metric": name},
    )
    return {"metric": _metric_payload(written, goal.primary_metric)}


@router.patch("/{goal_id}/metrics/{name}")
async def update_goal_metric(
    goal_id: str, name: str, request: Request
) -> Dict[str, Any]:
    """Update a metric's fields. ``current`` goes through
    ``set_metric_value`` so the measurement note/audit path stays intact;
    the other fields ride ``add_metric``'s upsert."""
    from hermes_cli.goals import GoalMetric, _METRIC_DIRECTIONS

    principal, subject, tree, conn, goal = await _writable_goal(
        goal_id, request, "updating a goal metric"
    )
    try:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001 - a body we cannot parse is invalid
            raise HTTPException(status_code=400, detail="invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be an object")
        editable = (
            "target", "current", "unit", "source_query", "cadence", "direction"
        )
        if not any(field in body for field in editable):
            raise HTTPException(status_code=400, detail="nothing to update")
        if "direction" in body and body["direction"] not in _METRIC_DIRECTIONS:
            raise HTTPException(
                status_code=400, detail=f"unknown direction {body['direction']!r}"
            )
        for field in ("target", "current"):
            if field in body and body[field] is not None:
                if _as_float(body[field]) is None:
                    raise HTTPException(
                        status_code=400, detail=f"{field} must be numeric"
                    )
        registry = tree.registry
        metrics = await registry.list_metrics(principal, goal_id, connection=conn)
        existing = next((m for m in metrics if m.name == name), None)
        if existing is None:
            raise HTTPException(status_code=404, detail="Metric not found")
        try:
            if any(field in body for field in editable if field != "current"):
                merged = GoalMetric(
                    name=existing.name,
                    target=(
                        _as_float(body["target"])
                        if "target" in body
                        else existing.target
                    ),
                    current=existing.current,
                    unit=(
                        str(body["unit"]).strip()
                        if "unit" in body
                        else existing.unit
                    ),
                    source_query=(
                        str(body["source_query"]).strip()
                        if "source_query" in body
                        else existing.source_query
                    ),
                    cadence=(
                        str(body["cadence"]).strip()
                        if "cadence" in body
                        else existing.cadence
                    ),
                    direction=(
                        str(body["direction"])
                        if "direction" in body
                        else existing.direction
                    ),
                )
                await registry.add_metric(
                    principal, goal_id, merged, connection=conn
                )
            if "current" in body:
                await registry.set_metric_value(
                    principal,
                    goal_id,
                    name,
                    float(body["current"] or 0.0),
                    note=str(body.get("note") or ""),
                    connection=conn,
                )
            metrics = await registry.list_metrics(
                principal, goal_id, connection=conn
            )
            updated = next(m for m in metrics if m.name == name)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _map_error(exc) from exc
    finally:
        await conn.close()
    await _record_write(
        principal,
        action="goal.metric_update",
        goal=goal,
        subject=subject,
        detail={
            "metric": name,
            "fields": [f for f in editable if f in body],
        },
    )
    return {"metric": _metric_payload(updated, goal.primary_metric)}


@router.delete("/{goal_id}/metrics/{name}")
async def delete_goal_metric(
    goal_id: str, name: str, request: Request
) -> Dict[str, Any]:
    """Delete a metric; ``goals.primary_metric`` pointing at it is cleared."""
    principal, subject, tree, conn, goal = await _writable_goal(
        goal_id, request, "deleting a goal metric"
    )
    try:
        try:
            await tree.registry.remove_metric(
                principal, goal_id, name, connection=conn
            )
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _map_error(exc) from exc
    finally:
        await conn.close()
    await _record_write(
        principal,
        action="goal.metric_delete",
        goal=goal,
        subject=subject,
        detail={"metric": name},
    )
    return {"deleted": name}


@router.post("/{goal_id}/metrics/{name}/primary")
async def set_goal_primary_metric(
    goal_id: str, name: str, request: Request
) -> Dict[str, Any]:
    """Designate the goal's one comparable measure — the metric must exist."""
    principal, subject, tree, conn, goal = await _writable_goal(
        goal_id, request, "designating a goal's primary metric"
    )
    try:
        metrics = await tree.registry.list_metrics(
            principal, goal_id, connection=conn
        )
        if not any(m.name == name for m in metrics):
            raise HTTPException(status_code=404, detail="Metric not found")
        try:
            await tree.set_primary_metric(
                principal, goal_id, name, connection=conn
            )
        except Exception as exc:  # noqa: BLE001 - mapped below
            raise _map_error(exc) from exc
    finally:
        await conn.close()
    await _record_write(
        principal,
        action="goal.metric_primary",
        goal=goal,
        subject=subject,
        detail={"metric": name},
    )
    return {"primary": name}


__all__ = ["router"]
