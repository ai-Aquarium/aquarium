"""``goal_correlations`` — the observed-edge rollup behind the Goal Atlas.

The Atlas page (plans/2026-12-01-goal-atlas-correlation-ui.md) draws
goal → projects → skills → data → agents as *facts*, not inferences.
Those facts live in two stores that cannot be joined in one query:
goals and their links are Postgres rows; the evidence (project links,
runs, skill uses, kanban assignees) is local SQLite. This module is the
writer that closes the gap: it reads the SQLite side, derives the edge
set per goal, and upserts it into ``goal_correlations`` beside
``goal_links`` — inheriting the goal schema's C2 visibility/RLS story.

Edge derivation (all ``edge_source='observed'``):

* **project**  ``project_links(kind='goal')`` → the goal-linked projects.
* **playbook** the active ``project_playbook`` rev of each linked project.
* **skill**    ``skill_events`` rows for the project's cards (per-profile
  ledgers) **plus** the PG-side ``task_goals ⋈ task_skills ⋈ skills`` join.
* **data**     ``project_links(kind ∈ file|sample|reference)`` plus
  ``project_output_deliveries`` file/attachment refs.
* **agent**    ``project_runs.profile`` and kanban ``task_runs.profile``
  for the project's cards, aggregated per profile.

Freshness: ``close_project_run`` marks its project in the SQLite
``correlation_marks`` table; :func:`refresh_marked` drains the marks and
re-derives only those goals. :func:`refresh_all` is the full reconcile
(the CLI's ``hermes goal atlas refresh --all`` / a scheduled pass).
``suggested`` rows are never touched — PR5 owns them.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from hermes_cli.access import Principal, apply_scope_rls

logger = logging.getLogger(__name__)

GOAL_CORRELATIONS_TABLE = "goal_correlations"

EDGE_KINDS = ("project", "playbook", "skill", "data", "agent")

#: project_links kinds that count as data inputs (goal and tool don't;
#: arrival/todo/memory/conversation/url are pointers to surfaces, not data).
DATA_LINK_KINDS = ("file", "sample", "reference")

#: delivery link kinds that count as produced data.
DATA_DELIVERY_KINDS = ("file", "attachment")

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {GOAL_CORRELATIONS_TABLE} (
    goal_id      UUID NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL
        CHECK (kind IN ('project', 'playbook', 'skill', 'data', 'agent')),
    ref          TEXT NOT NULL,
    edge_source  TEXT NOT NULL DEFAULT 'observed'
        CHECK (edge_source IN ('observed', 'suggested')),
    owner_user_id TEXT NOT NULL,
    visibility   TEXT NOT NULL,
    evidence_json        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    outcome_stats_json   JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    run_count    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (goal_id, kind, ref, edge_source)
);
CREATE INDEX IF NOT EXISTS {GOAL_CORRELATIONS_TABLE}_goal_idx
    ON {GOAL_CORRELATIONS_TABLE} (goal_id, kind);
CREATE INDEX IF NOT EXISTS {GOAL_CORRELATIONS_TABLE}_ref_idx
    ON {GOAL_CORRELATIONS_TABLE} (kind, ref);
"""


# ---------------------------------------------------------------------------
# Edge model
# ---------------------------------------------------------------------------


@dataclass
class Edge:
    """One derived goal→resource edge."""

    kind: str
    ref: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    outcome_stats: Dict[str, Any] = field(default_factory=dict)
    run_count: int = 0


def _outcome_counts(rows: Iterable[Mapping[str, Any]], key: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in rows:
        value = row.get(key)
        if value:
            counts[str(value)] = counts.get(str(value), 0) + 1
    return counts


# ---------------------------------------------------------------------------
# SQLite collectors (read-only; never raise on a missing store)
# ---------------------------------------------------------------------------


def _readonly(path: Path) -> Optional[sqlite3.Connection]:
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.DatabaseError:
        logger.debug("correlations: cannot open %s", path, exc_info=True)
        return None


def _goal_linked_projects(pconn: sqlite3.Connection) -> Dict[str, List[sqlite3.Row]]:
    """goal_id → project rows, from ``project_links(kind='goal')``."""
    rows = pconn.execute(
        "SELECT pl.ref AS goal_id, p.id, p.slug, p.name, p.board_slug, "
        "       p.archived "
        "FROM project_links pl JOIN projects p ON p.id = pl.project_id "
        "WHERE pl.kind = 'goal'"
    ).fetchall()
    by_goal: Dict[str, List[sqlite3.Row]] = {}
    for row in rows:
        by_goal.setdefault(row["goal_id"], []).append(row)
    return by_goal


def _project_task_ids(
    pconn: sqlite3.Connection, project_id: str
) -> Set[str]:
    return {
        row["task_id"]
        for row in pconn.execute(
            "SELECT DISTINCT prc.task_id FROM project_run_cards prc "
            "JOIN project_runs pr ON pr.id = prc.run_id "
            "WHERE pr.project_id = ?",
            (project_id,),
        )
    }


def _board_card_rows(
    board_slug: Optional[str], task_ids: Set[str]
) -> Tuple[List[sqlite3.Row], List[sqlite3.Row]]:
    """(tasks, task_runs) for ``task_ids`` on the project's board."""
    if not task_ids:
        return [], []
    from hermes_cli import kanban_db

    try:
        path = kanban_db.kanban_db_path(board_slug)
    except Exception:
        return [], []
    conn = _readonly(path)
    if conn is None:
        return [], []
    try:
        placeholders = ",".join("?" for _ in task_ids)
        ids = list(task_ids)
        tasks = conn.execute(
            f"SELECT id, assignee, project_id, status FROM tasks "
            f"WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
        runs = conn.execute(
            f"SELECT task_id, profile, outcome, ended_at FROM task_runs "
            f"WHERE task_id IN ({placeholders})",
            ids,
        ).fetchall()
        return tasks, runs
    except sqlite3.DatabaseError:
        logger.debug("correlations: board %r read failed", board_slug, exc_info=True)
        return [], []
    finally:
        conn.close()


def _profile_skill_ledgers() -> List[Path]:
    """Every profile's ``skill_ledger.db`` (default root included)."""
    paths: List[Path] = []
    try:
        from hermes_cli.profiles import list_profiles

        for info in list_profiles():
            candidate = info.path / "skill_ledger.db"
            if candidate.exists():
                paths.append(candidate)
    except Exception:
        logger.debug("correlations: profile scan failed", exc_info=True)
    return paths


def _skill_events(
    task_ids: Set[str], project_slugs: Set[str]
) -> List[sqlite3.Row]:
    """skill_events across all profile ledgers matching cards or projects."""
    events: List[sqlite3.Row] = []
    for path in _profile_skill_ledgers():
        conn = _readonly(path)
        if conn is None:
            continue
        try:
            clauses: List[str] = []
            params: List[str] = []
            if project_slugs:
                clauses.append(
                    "project_slug IN "
                    f"({','.join('?' for _ in project_slugs)})"
                )
                params.extend(project_slugs)
            if task_ids:
                clauses.append(
                    "kanban_task_id IN "
                    f"({','.join('?' for _ in task_ids)})"
                )
                params.extend(task_ids)
            if not clauses:
                continue
            events.extend(
                conn.execute(
                    "SELECT skill_name, outcome, kanban_task_id, "
                    "       kanban_board, project_slug, ts, profile "
                    f"FROM skill_events WHERE {' OR '.join(clauses)}",
                    params,
                ).fetchall()
            )
        except sqlite3.DatabaseError:
            logger.debug("correlations: ledger %s read failed", path, exc_info=True)
        finally:
            conn.close()
    return events


def collect_goal_edges(
    goal_id: str,
    *,
    pconn: Optional[sqlite3.Connection] = None,
) -> Dict[Tuple[str, str], Edge]:
    """Derive the full observed edge set for one goal from the SQLite side.

    Pure read — the caller diffs it against ``goal_correlations`` and
    writes. Returns ``{(kind, ref): Edge}``.
    """
    from hermes_cli import projects_db

    own = pconn is None
    conn = pconn or projects_db.connect()
    try:
        edges: Dict[Tuple[str, str], Edge] = {}

        def put(edge: Edge) -> None:
            key = (edge.kind, edge.ref)
            existing = edges.get(key)
            if existing is None:
                edges[key] = edge
                return
            existing.run_count += edge.run_count
            for stat, value in edge.outcome_stats.items():
                if isinstance(value, int):
                    existing.outcome_stats[stat] = (
                        existing.outcome_stats.get(stat, 0) + value
                    )

        projects = _goal_linked_projects(conn).get(goal_id, [])
        all_task_ids: Set[str] = set()
        agent_rows: List[Dict[str, Any]] = []

        for project in projects:
            slug = project["slug"]
            task_ids = _project_task_ids(conn, project["id"])
            all_task_ids |= task_ids
            _tasks, card_runs = _board_card_rows(project["board_slug"], task_ids)

            runs = conn.execute(
                "SELECT status, profile, playbook_rev, ended_at, "
                "       score_self, score_user, outcome "
                "FROM project_runs WHERE project_id = ?",
                (project["id"],),
            ).fetchall()
            done = [r for r in runs if r["status"] == "done"]
            scored = [r["score_user"] for r in runs if r["score_user"]]
            put(
                Edge(
                    kind="project",
                    ref=slug,
                    evidence={
                        "project_id": project["id"],
                        "name": project["name"],
                        "board": project["board_slug"],
                        "archived": bool(project["archived"]),
                        "cards": len(task_ids),
                    },
                    outcome_stats={
                        "runs": len(runs),
                        "done": len(done),
                        "failed": sum(1 for r in runs if r["status"] == "failed"),
                        "score_user_avg": (
                            round(sum(scored) / len(scored), 2) if scored else None
                        ),
                        "last_ended_at": max(
                            (r["ended_at"] or 0 for r in runs), default=0
                        ),
                    },
                    run_count=len(runs),
                )
            )

            playbook = conn.execute(
                "SELECT rev FROM project_playbook "
                "WHERE project_id = ? AND active = 1 "
                "ORDER BY rev DESC LIMIT 1",
                (project["id"],),
            ).fetchone()
            if playbook is not None:
                rev = playbook["rev"]
                put(
                    Edge(
                        kind="playbook",
                        ref=f"{slug}#rev{rev}",
                        evidence={"project_slug": slug, "rev": rev},
                        outcome_stats={"runs_on_rev": sum(
                            1 for r in runs if r["playbook_rev"] == rev
                        )},
                    )
                )

            data_links = conn.execute(
                "SELECT kind, ref, label FROM project_links "
                "WHERE project_id = ? AND kind IN "
                f"({','.join('?' for _ in DATA_LINK_KINDS)})",
                (project["id"], *DATA_LINK_KINDS),
            ).fetchall()
            for link in data_links:
                put(
                    Edge(
                        kind="data",
                        ref=link["ref"],
                        evidence={
                            "link_kind": link["kind"],
                            "label": link["label"],
                            "project_slug": slug,
                            "via": "project_links",
                        },
                    )
                )

            deliveries = conn.execute(
                "SELECT DISTINCT pod.link_ref, pod.link_kind FROM "
                "project_output_deliveries pod JOIN project_outputs po "
                "ON po.id = pod.output_id "
                "WHERE po.project_id = ? AND pod.link_kind IN "
                f"({','.join('?' for _ in DATA_DELIVERY_KINDS)}) "
                "AND pod.link_ref IS NOT NULL",
                (project["id"], *DATA_DELIVERY_KINDS),
            ).fetchall()
            for delivery in deliveries:
                key = ("data", delivery["link_ref"])
                if key in edges:
                    edges[key].evidence.setdefault("delivered", True)
                else:
                    put(
                        Edge(
                            kind="data",
                            ref=delivery["link_ref"],
                            evidence={
                                "link_kind": delivery["link_kind"],
                                "project_slug": slug,
                                "via": "output_deliveries",
                                "delivered": True,
                            },
                        )
                    )

            # Agent attribution: run host profiles + card runner profiles.
            for run in runs:
                if run["profile"]:
                    agent_rows.append(
                        {
                            "profile": run["profile"],
                            "project_slug": slug,
                            "outcome": run["status"],
                        }
                    )
            for card_run in card_runs:
                if card_run["profile"]:
                    agent_rows.append(
                        {
                            "profile": card_run["profile"],
                            "project_slug": slug,
                            "outcome": card_run["outcome"],
                        }
                    )

        skills = _skill_events(all_task_ids, {p["slug"] for p in projects})
        by_skill: Dict[str, List[sqlite3.Row]] = {}
        for event in skills:
            by_skill.setdefault(event["skill_name"], []).append(event)
        for name, rows in by_skill.items():
            profiles = sorted(
                {row["profile"] for row in rows if row["profile"]}
            )
            put(
                Edge(
                    kind="skill",
                    ref=name,
                    evidence={
                        "uses": len(rows),
                        "profiles": profiles,
                        "projects": sorted(
                            {
                                row["project_slug"]
                                for row in rows
                                if row["project_slug"]
                            }
                        ),
                    },
                    outcome_stats=_outcome_counts(
                        (dict(r) for r in rows), "outcome"
                    ),
                    run_count=len(rows),
                )
            )

        by_agent: Dict[str, List[Dict[str, Any]]] = {}
        for row in agent_rows:
            by_agent.setdefault(row["profile"], []).append(row)
        for profile, rows in by_agent.items():
            put(
                Edge(
                    kind="agent",
                    ref=profile,
                    evidence={
                        "projects": sorted({r["project_slug"] for r in rows}),
                    },
                    outcome_stats=_outcome_counts(rows, "outcome"),
                    run_count=len(rows),
                )
            )

        return edges
    finally:
        if own:
            conn.close()


def marked_goal_ids(*, drain: bool = True) -> Set[str]:
    """Goal ids whose linked projects carry a ``correlation_marks`` row."""
    from hermes_cli import projects_db

    conn = projects_db.connect()
    try:
        if drain:
            project_ids = projects_db.drain_correlation_marks(conn)
        else:
            project_ids = [
                row["project_id"]
                for row in conn.execute(
                    "SELECT project_id FROM correlation_marks"
                )
            ]
        if not project_ids:
            return set()
        placeholders = ",".join("?" for _ in project_ids)
        return {
            row["ref"]
            for row in conn.execute(
                "SELECT DISTINCT ref FROM project_links "
                f"WHERE kind = 'goal' AND project_id IN ({placeholders})",
                project_ids,
            )
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Postgres writer
# ---------------------------------------------------------------------------


async def fetch_edges(conn: "Any", goal_id: str) -> List[Dict[str, Any]]:
    """The goal's raw correlation rows, observed and suggested alike.

    The shared read behind ``list_edges`` and the graph-version snapshot —
    no visibility check of its own (callers gate on the goal's readability).
    """
    rows = await conn.fetch(
        f"""
        SELECT goal_id, kind, ref, edge_source,
               evidence_json, outcome_stats_json, run_count,
               first_seen_at, last_seen_at
        FROM {GOAL_CORRELATIONS_TABLE}
        WHERE goal_id = $1
        ORDER BY kind, ref
        """,
        goal_id,
    )
    return [dict(row) for row in rows]


class GoalCorrelationStore:
    """Upserts the derived edge set into ``goal_correlations``.

    Rows copy ``owner_user_id``/``visibility`` from their goal so the
    shared-scope RLS policy (contract C2) reads them exactly like
    ``goal_links``.
    """

    def __init__(self, store: "Any") -> None:
        self._store = store

    async def _connect(self) -> "Any":
        connection = await self._store.connect()
        await connection.execute(
            f'CREATE SCHEMA IF NOT EXISTS "{self._store.schema}"'
        )
        return connection

    async def initialize(self, *, connection: Optional["Any"] = None) -> None:
        own = connection is None
        conn = connection or await self._connect()
        try:
            await conn.execute(_SCHEMA_SQL)
            await apply_scope_rls(conn, GOAL_CORRELATIONS_TABLE)
        finally:
            if own:
                await conn.close()

    async def list_edges(
        self,
        principal: Principal,
        goal_id: str,
        *,
        connection: Optional["Any"] = None,
    ) -> List[Dict[str, Any]]:
        """Edges for a goal the principal may read.

        Mirrors ``GoalManagementService.list_links``: the C2 read check runs
        on the goal row itself, and the correlation rows' own RLS policy is
        the database-level mirror on top.
        """
        from hermes_cli.goal_registry import GoalRegistryStore

        goal = await GoalRegistryStore(self._store).get_goal(
            principal, goal_id, connection=connection
        )
        if goal is None:
            return []
        own = connection is None
        conn = connection or await self._connect()
        try:
            return await fetch_edges(conn, goal_id)
        finally:
            if own:
                await conn.close()

    async def _pg_skill_edges(
        self, conn: "Any", goal_id: str
    ) -> List[Dict[str, Any]]:
        """Goal→skill edges the PG side already knows: task_goals ⋈ task_skills."""
        try:
            return await conn.fetch(
                """
                SELECT s.name, s.skill_ref, COUNT(*) AS uses
                FROM task_goals tg
                JOIN task_skills ts ON ts.task_id = tg.task_id
                JOIN skills s ON s.id = ts.skill_id
                WHERE tg.goal_id = $1
                GROUP BY s.id, s.name, s.skill_ref
                """,
                goal_id,
            )
        except Exception:
            # task_goals/task_skills are the GTS registry — absent on
            # installs that never initialized it.
            logger.debug("correlations: GTS skill join skipped", exc_info=True)
            return []

    async def refresh_goal(
        self,
        goal_row: "Any",
        *,
        edges: Optional[Dict[Tuple[str, str], Edge]] = None,
    ) -> Dict[str, Any]:
        """Re-derive + upsert one goal's observed edges; drop stale ones."""
        goal_id = str(goal_row.id)
        derived = dict(edges) if edges is not None else collect_goal_edges(goal_id)

        conn = await self._connect()
        try:
            for row in await self._pg_skill_edges(conn, goal_id):
                key = ("skill", row["name"])
                existing = derived.get(key)
                if existing is None:
                    derived[key] = Edge(
                        kind="skill",
                        ref=row["name"],
                        evidence={"skill_ref": row["skill_ref"], "via": "task_goals"},
                        run_count=int(row["uses"]),
                    )
                else:
                    existing.run_count += int(row["uses"])
                    existing.evidence.setdefault("via", "task_goals")

            async with conn.transaction():
                for edge in derived.values():
                    await conn.execute(
                        f"""
                        INSERT INTO {GOAL_CORRELATIONS_TABLE}
                            (goal_id, kind, ref, edge_source, owner_user_id,
                             visibility, evidence_json, outcome_stats_json,
                             run_count)
                        VALUES ($1, $2, $3, 'observed', $4, $5, $6, $7, $8)
                        ON CONFLICT (goal_id, kind, ref, edge_source)
                        DO UPDATE SET
                            owner_user_id = EXCLUDED.owner_user_id,
                            visibility = EXCLUDED.visibility,
                            evidence_json = EXCLUDED.evidence_json,
                            outcome_stats_json = EXCLUDED.outcome_stats_json,
                            run_count = EXCLUDED.run_count,
                            last_seen_at = NOW()
                        """,
                        goal_id,
                        edge.kind,
                        edge.ref,
                        goal_row.owner_user_id,
                        goal_row.visibility,
                        json.dumps(edge.evidence),
                        json.dumps(edge.outcome_stats),
                        edge.run_count,
                    )
                # Drop observed edges that no longer derive (link removed,
                # playbook deactivated, …). Suggested rows are never touched.
                for kind in EDGE_KINDS:
                    refs = [
                        ref for (k, ref) in derived if k == kind
                    ]
                    await conn.execute(
                        f"DELETE FROM {GOAL_CORRELATIONS_TABLE} "
                        "WHERE goal_id = $1 AND kind = $2 "
                        "AND edge_source = 'observed' "
                        "AND ref <> ALL($3::text[])",
                        goal_id,
                        kind,
                        refs or [""],
                    )
            counts = {kind: 0 for kind in EDGE_KINDS}
            for kind, _ref in derived:
                counts[kind] += 1
            return {"goal_id": goal_id, "edges": len(derived), "by_kind": counts}
        finally:
            await conn.close()

    async def refresh_marked(
        self,
        goals: Iterable["Any"],
        *,
        drain: bool = True,
    ) -> List[Dict[str, Any]]:
        """Refresh the goals behind ``correlation_marks`` projects.

        ``goals`` is the caller's already-visible goal list; we filter it to
        the goals the marked projects link to. With ``drain`` the marks are
        consumed; without it they are left for the next pass (dry-run use).
        """
        goal_ids = marked_goal_ids(drain=drain)
        results = []
        for goal in goals:
            if str(goal.id) in goal_ids:
                results.append(await self.refresh_goal(goal))
        return results

    async def refresh_all(self, goals: Iterable["Any"]) -> List[Dict[str, Any]]:
        """Full reconcile: re-derive observed edges for every given goal."""
        results = []
        for goal in goals:
            results.append(await self.refresh_goal(goal))
        return results


__all__ = [
    "DATA_DELIVERY_KINDS",
    "DATA_LINK_KINDS",
    "EDGE_KINDS",
    "GOAL_CORRELATIONS_TABLE",
    "Edge",
    "GoalCorrelationStore",
    "collect_goal_edges",
    "fetch_edges",
    "marked_goal_ids",
]
