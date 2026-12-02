"""``goal_graph_versions`` — the append-only history behind the Atlas.

Every successful suggestion activate (``goal_activations.activate``) records
one row: a snapshot of the focused-goal scope's edge set plus the delta
against the previous version (plans/2026-12-02-goal-atlas-impl.md, PR7).
History is never rewritten — ``restore`` copies an old snapshot *forward* as
a new version rather than mutating the row or the live ``goal_correlations``.

A snapshot is the same edge set the Atlas payload renders — every
``goal_correlations`` row for the goal (observed *and* suggested, decoded
through the API's ``_edge_payload``) — plus enough goal/metric context to
draw the canvas read-only. Rows copy ``owner_user_id``/``visibility`` from
their goal so the shared C2 policy reads them like ``goal_links``.

Version numbers are per-goal monotonic: ``max(version) + 1`` under the
``(goal_id, version)`` primary key — a concurrent append loses the race and
its caller sees the PK conflict as an error, never a renumber.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from hermes_cli.access import Principal, apply_scope_rls

logger = logging.getLogger(__name__)

GOAL_GRAPH_VERSIONS_TABLE = "goal_graph_versions"

#: Rail cap — the payload ships at most this many summaries, newest first.
VERSION_RAIL_LIMIT = 20


#: The scope string recorded on each row — the focused-goal scope the v7
#: Atlas renders (one goal at a time).
def scope_for_goal(goal_id: str) -> str:
    return f"goal:{goal_id}"


_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {GOAL_GRAPH_VERSIONS_TABLE} (
    goal_id      UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    version      INTEGER NOT NULL,
    scope        TEXT NOT NULL,
    snapshot_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    delta_json    JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    actor        TEXT NOT NULL,
    owner_user_id TEXT NOT NULL,
    visibility   TEXT NOT NULL,
    at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (goal_id, version)
);
CREATE INDEX IF NOT EXISTS {GOAL_GRAPH_VERSIONS_TABLE}_goal_idx
    ON {GOAL_GRAPH_VERSIONS_TABLE} (goal_id, version DESC);
"""

#: Edge fields a version diff reports as ``changed`` — ``evidence`` is
#: deliberately out: it carries per-run pointers that churn on every
#: correlation refresh and would make every version look touched.
_DELTA_FIELDS = ("edge_source", "run_count", "outcome_stats")

#: correlation kind → the snapshot's grouped-edge bucket (the same shape
#: ``GoalAtlasPayload.edges`` carries, so the frontend feeds it straight in).
_EDGE_GROUPS = {
    "project": "projects",
    "skill": "skills",
    "data": "data",
    "agent": "agents",
    "playbook": "playbooks",
}


def _as_dict(value: Any) -> Dict[str, Any]:
    """jsonb content — asyncpg hands it back as text; codec-bound
    connections and fixtures hand back a mapping. Both land as a dict."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _flat_edges(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The snapshot's grouped edge set as one flat list."""
    edges = snapshot.get("edges") or {}
    out: List[Dict[str, Any]] = []
    for group in edges.values():
        if isinstance(group, list):
            out.extend(e for e in group if isinstance(e, dict))
    return out


def _delta_sort_key(key: Any) -> str:
    """Deterministic delta ordering — ``str()`` on the ``(kind, ref)`` key."""
    return str(key)


def diff_snapshots(
    before: List[Dict[str, Any]],
    after: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """``{added, removed, changed}`` between two flat decoded edge sets.

    An edge keys on ``(kind, ref)``; a same-key pair whose ``edge_source``,
    ``run_count`` or ``outcome_stats`` moved is ``changed`` with the fields
    that moved. A first version diffs against ``[]`` — everything is added.
    """
    b = {(e.get("kind"), e.get("ref")): e for e in before}
    a = {(e.get("kind"), e.get("ref")): e for e in after}
    added = [
        {"kind": key[0], "ref": key[1]}
        for key in sorted(set(a) - set(b), key=_delta_sort_key)
    ]
    removed = [
        {"kind": key[0], "ref": key[1]}
        for key in sorted(set(b) - set(a), key=_delta_sort_key)
    ]
    changed = []
    for key in sorted(set(a) & set(b), key=_delta_sort_key):
        for field in _DELTA_FIELDS:
            old, new = b[key].get(field), a[key].get(field)
            if old != new:
                changed.append({
                    "kind": key[0],
                    "ref": key[1],
                    "field": field,
                    "from": old,
                    "to": new,
                })
    return {"added": added, "removed": removed, "changed": changed}


async def snapshot_for_goal(
    tree: Any,
    principal: Principal,
    goal: Any,
    *,
    connection: Any,
) -> Dict[str, Any]:
    """The versionable snapshot: the goal's decoded edge set + context.

    Reuses the Atlas API's own collectors — ``fetch_edges`` (the query
    ``GoalCorrelationStore.list_edges`` runs, minus its C2 check the route
    already did), ``registry.list_metrics``, ``_edge_payload`` and
    ``_score`` — so a version reads exactly what the page drew. A missing
    ``goal_correlations`` table snapshots as an empty edge set, not an
    error (first-write installs).
    """
    from hermes_cli import goals_atlas_api
    from hermes_cli.goal_correlations import fetch_edges

    try:
        raw_edges = await fetch_edges(connection, str(goal.id))
    except Exception as exc:  # noqa: BLE001 - narrowed below
        if type(exc).__name__ == "UndefinedTableError":
            raw_edges = []
        else:
            raise
    metrics = await tree.registry.list_metrics(
        principal, str(goal.id), connection=connection
    )

    grouped: Dict[str, List[Dict[str, Any]]] = {
        "projects": [],
        "skills": [],
        "data": [],
        "agents": [],
        "playbooks": [],
    }
    for row in raw_edges:
        edge = goals_atlas_api._edge_payload(row)
        group = _EDGE_GROUPS.get(edge["kind"])
        if group is not None:
            grouped[group].append(edge)

    return {
        "goal": {
            "id": str(goal.id),
            "title": goal.title,
            "score": goals_atlas_api._score(metrics),
            "primary_metric": goal.primary_metric,
        },
        "metrics": [
            {
                "name": m.name,
                "value": m.current,
                "target": m.target,
                "unit": m.unit,
                "direction": m.direction,
                "primary": m.name == goal.primary_metric,
            }
            for m in metrics
        ],
        "edges": grouped,
    }


class GoalGraphVersionStore:
    """Append-only writer/reader for ``goal_graph_versions``.

    Rows copy ``owner_user_id``/``visibility`` from their goal so the shared
    C2 policy reads them exactly like ``goal_links``; reads re-run the C2
    goal check (same defence-in-depth as ``list_edges``/``list_suggestions``).
    """

    def __init__(self, store: Any) -> None:
        self._store = store

    async def _connect(self) -> Any:
        connection = await self._store.connect()
        await connection.execute(f'CREATE SCHEMA IF NOT EXISTS "{self._store.schema}"')
        return connection

    async def initialize(self, *, connection: Optional[Any] = None) -> None:
        own = connection is None
        conn = connection or await self._connect()
        try:
            await conn.execute(_SCHEMA_SQL)
            await apply_scope_rls(conn, GOAL_GRAPH_VERSIONS_TABLE)
        finally:
            if own:
                await conn.close()

    # -- reads --------------------------------------------------------------

    async def _goal_or_none(self, principal: Principal, goal_id: str, conn: Any) -> Any:
        from hermes_cli.goal_registry import GoalRegistryStore

        return await GoalRegistryStore(self._store).get_goal(
            principal, goal_id, connection=conn
        )

    async def list_versions(
        self,
        principal: Principal,
        goal_id: str,
        *,
        connection: Optional[Any] = None,
        limit: int = VERSION_RAIL_LIMIT,
    ) -> List[Dict[str, Any]]:
        """Newest-first rail summaries: ``{version, scope, actor, at, score,
        added, removed, changed, current}``. ``[]`` for an unreadable goal."""
        if await self._goal_or_none(principal, goal_id, connection) is None:
            return []
        own = connection is None
        conn = connection or await self._connect()
        try:
            rows = await conn.fetch(
                f"""
                SELECT version, scope, actor, at, snapshot_json, delta_json
                FROM {GOAL_GRAPH_VERSIONS_TABLE}
                WHERE goal_id = $1
                ORDER BY version DESC
                LIMIT $2
                """,
                goal_id,
                limit,
            )
            out = []
            for index, row in enumerate(rows):
                snapshot = _as_dict(row["snapshot_json"])
                delta = _as_dict(row["delta_json"])
                at = row["at"]
                out.append({
                    "version": int(row["version"]),
                    "scope": row["scope"],
                    "actor": row["actor"],
                    "at": at.isoformat() if hasattr(at, "isoformat") else at,
                    "score": (snapshot.get("goal") or {}).get("score"),
                    "added": len(delta.get("added") or []),
                    "removed": len(delta.get("removed") or []),
                    "changed": len(delta.get("changed") or []),
                    "restored_from": delta.get("restored_from"),
                    "current": index == 0,
                })
            return out
        finally:
            if own:
                await conn.close()

    async def get_version(
        self,
        principal: Principal,
        goal_id: str,
        version: int,
        *,
        connection: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """One version row with the full snapshot + delta, or ``None``."""
        if await self._goal_or_none(principal, goal_id, connection) is None:
            return None
        own = connection is None
        conn = connection or await self._connect()
        try:
            row = await conn.fetchrow(
                f"""
                SELECT goal_id, version, scope, actor, at,
                       snapshot_json, delta_json
                FROM {GOAL_GRAPH_VERSIONS_TABLE}
                WHERE goal_id = $1 AND version = $2
                """,
                goal_id,
                version,
            )
            if row is None:
                return None
            at = row["at"]
            return {
                "goal_id": str(row["goal_id"]),
                "version": int(row["version"]),
                "scope": row["scope"],
                "actor": row["actor"],
                "at": at.isoformat() if hasattr(at, "isoformat") else at,
                "snapshot": _as_dict(row["snapshot_json"]),
                "delta": _as_dict(row["delta_json"]),
            }
        finally:
            if own:
                await conn.close()

    # -- writes (append-only — no UPDATE/DELETE paths) -----------------------

    async def _append(
        self,
        conn: Any,
        tree: Any,
        principal: Principal,
        goal: Any,
        *,
        actor: str,
        snapshot: Optional[Dict[str, Any]] = None,
        restored_from: Optional[int] = None,
    ) -> Dict[str, Any]:
        prev = await conn.fetchrow(
            f"""
            SELECT version, snapshot_json
            FROM {GOAL_GRAPH_VERSIONS_TABLE}
            WHERE goal_id = $1
            ORDER BY version DESC
            LIMIT 1
            """,
            str(goal.id),
        )
        if snapshot is None:
            snapshot = await snapshot_for_goal(tree, principal, goal, connection=conn)
        before = _flat_edges(_as_dict(prev["snapshot_json"])) if prev else []
        delta = diff_snapshots(before, _flat_edges(snapshot))
        if restored_from is not None:
            delta["restored_from"] = restored_from
        version = (int(prev["version"]) if prev else 0) + 1
        await conn.execute(
            f"""
            INSERT INTO {GOAL_GRAPH_VERSIONS_TABLE}
                (goal_id, version, scope, snapshot_json, delta_json,
                 actor, owner_user_id, visibility)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """,
            str(goal.id),
            version,
            scope_for_goal(str(goal.id)),
            json.dumps(snapshot),
            json.dumps(delta),
            actor,
            goal.owner_user_id,
            goal.visibility,
        )
        return {
            "goal_id": str(goal.id),
            "version": version,
            "scope": scope_for_goal(str(goal.id)),
            "actor": actor,
            "delta": delta,
            "restored_from": restored_from,
        }

    async def record_version(
        self,
        tree: Any,
        principal: Principal,
        goal: Any,
        *,
        actor: str,
        connection: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Snapshot the focused-goal scope and append it as the next version.

        First-write installs create the table on demand — a goal that can
        activate suggestions can always record the version that results.
        """
        own = connection is None
        conn = connection or await self._connect()
        try:
            try:
                return await self._append(conn, tree, principal, goal, actor=actor)
            except Exception as exc:  # noqa: BLE001 - narrowed below
                if type(exc).__name__ != "UndefinedTableError":
                    raise
                await self.initialize(connection=conn)
                return await self._append(conn, tree, principal, goal, actor=actor)
        finally:
            if own:
                await conn.close()

    async def restore_version(
        self,
        tree: Any,
        principal: Principal,
        goal: Any,
        *,
        version: int,
        actor: str,
        connection: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Copy ``version``'s snapshot forward as a brand-new version.

        History is never rewritten and the live ``goal_correlations`` are
        untouched — the new row *records* that the human rolled the graph
        back, with ``restored_from`` marking the source.
        """
        target = await self.get_version(
            principal, str(goal.id), version, connection=connection
        )
        if target is None:
            raise LookupError(f"graph version {version} does not exist")
        own = connection is None
        conn = connection or await self._connect()
        try:
            try:
                return await self._append(
                    conn,
                    tree,
                    principal,
                    goal,
                    actor=actor,
                    snapshot=target["snapshot"],
                    restored_from=version,
                )
            except Exception as exc:  # noqa: BLE001 - narrowed below
                if type(exc).__name__ != "UndefinedTableError":
                    raise
                await self.initialize(connection=conn)
                return await self._append(
                    conn,
                    tree,
                    principal,
                    goal,
                    actor=actor,
                    snapshot=target["snapshot"],
                    restored_from=version,
                )
        finally:
            if own:
                await conn.close()


__all__ = [
    "GOAL_GRAPH_VERSIONS_TABLE",
    "VERSION_RAIL_LIMIT",
    "GoalGraphVersionStore",
    "diff_snapshots",
    "scope_for_goal",
    "snapshot_for_goal",
]
