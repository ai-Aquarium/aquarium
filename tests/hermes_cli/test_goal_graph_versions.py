"""``goal_graph_versions`` — the append-only store, the snapshot, the diff.

PG is faked the same way ``test_goal_activations`` fakes it: a connection
stand-in keeps ``goals`` / ``goal_correlations`` / ``goal_graph_versions``
as dicts and pattern-matches the handful of statements the store issues —
including the real ``GoalRegistryStore.get_goal`` the reads re-run for C2.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from hermes_cli import goal_graph_versions
from hermes_cli.access import Principal, SHARED
from hermes_cli.goal_registry import GoalRecord
from hermes_cli.goals import GoalMetric

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER = Principal(user_id="mia", display="Mia", role="member")  # type: ignore[arg-type]

GOAL = "22222222-2222-2222-2222-222222222222"


def _goal(
    goal_id: str = GOAL,
    title: str = "Sourcing cost",
    *,
    owner: str = "leo",
    visibility: str = SHARED,
    primary_metric: Optional[str] = "margin",
) -> GoalRecord:
    return GoalRecord(
        id=goal_id,
        owner_user_id=owner,
        visibility=visibility,
        title=title,
        description="",
        priority="medium",
        status="active",
        created_at=None,
        updated_at=None,
        deadline=None,
        tier="profile",
        primary_metric=primary_metric,
    )


def _goal_row(goal: GoalRecord) -> Dict[str, Any]:
    """A ``SELECT GOAL_COLUMNS`` row ``_row_to_goal`` can rebuild."""
    return {
        "id": goal.id,
        "owner_user_id": goal.owner_user_id,
        "visibility": goal.visibility,
        "title": goal.title,
        "description": goal.description,
        "priority": goal.priority,
        "status": goal.status,
        "created_at": None,
        "updated_at": None,
        "deadline": None,
        "parent_goal_id": goal.parent_goal_id,
        "tier": goal.tier,
        "primary_metric": goal.primary_metric,
        "source_rev": 1,
        "published_from_profile": None,
        "published_from_goal_id": None,
        "published_rev": None,
        "published_at": None,
        "stale": False,
    }


def _edge_row(
    kind: str,
    ref: str,
    *,
    edge_source: str = "observed",
    run_count: int = 0,
    outcome: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "goal_id": GOAL,
        "kind": kind,
        "ref": ref,
        "edge_source": edge_source,
        "evidence_json": {},
        "outcome_stats_json": outcome or {},
        "run_count": run_count,
        "first_seen_at": None,
        "last_seen_at": None,
    }


class _FakeConn:
    """``goals`` + ``goal_correlations`` + ``goal_graph_versions`` as dicts."""

    def __init__(self, goals: List[GoalRecord]) -> None:
        self.goals = {str(g.id): _goal_row(g) for g in goals}
        self.edges: List[Dict[str, Any]] = []
        self.versions: List[Dict[str, Any]] = []
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    async def fetchrow(self, query: str, *args):
        if "FROM goals" in query:
            row = self.goals.get(str(args[0]))
            return dict(row) if row is not None else None
        if "AND version = $2" in query:
            for row in self.versions:
                if row["goal_id"] == str(args[0]) and row["version"] == args[1]:
                    return dict(row)
            return None
        if "ORDER BY version DESC" in query:
            rows = [r for r in self.versions if r["goal_id"] == str(args[0])]
            return dict(max(rows, key=lambda r: r["version"])) if rows else None
        raise AssertionError(f"unexpected fetchrow: {query}")

    async def fetch(self, query: str, *args):
        if "goal_correlations" in query:
            return [dict(r) for r in self.edges if r["goal_id"] == str(args[0])]
        if "ORDER BY version DESC" in query:
            rows = [r for r in self.versions if r["goal_id"] == str(args[0])]
            return [dict(r) for r in sorted(rows, key=lambda r: -r["version"])][
                : args[1]
            ]
        raise AssertionError(f"unexpected fetch: {query}")

    async def execute(self, query: str, *args):
        if "INSERT INTO goal_graph_versions" in query:
            (
                goal_id,
                version,
                scope,
                snapshot,
                delta,
                actor,
                owner,
                visibility,
            ) = args
            self.versions.append({
                "goal_id": goal_id,
                "version": version,
                "scope": scope,
                "snapshot_json": snapshot,
                "delta_json": delta,
                "actor": actor,
                "owner_user_id": owner,
                "visibility": visibility,
                "at": None,
            })
            return "INSERT 0 1"
        # Schema/RLS statements from initialize() need no fake state.
        return "OK"


class _Registry:
    def __init__(self, goals, metrics=None) -> None:
        self._store = SimpleNamespace(dsn="postgresql://stub")
        self._metrics = metrics or {}

    async def list_metrics(self, principal, goal_id, *, connection=None):
        return list(self._metrics.get(goal_id, []))


class _Tree:
    def __init__(self, registry: _Registry) -> None:
        self.registry = registry


def _wired() -> tuple:
    goal = _goal()
    conn = _FakeConn([goal])
    registry = _Registry([goal], metrics={GOAL: [GoalMetric(name="margin")]})
    store = goal_graph_versions.GoalGraphVersionStore(registry._store)
    return _Tree(registry), conn, store, goal


# ---------------------------------------------------------------------------
# diff_snapshots — the (kind, ref)-keyed classification.
# ---------------------------------------------------------------------------


def test_the_delta_classifies_added_removed_and_changed() -> None:
    before = [
        {"kind": "project", "ref": "a", "run_count": 1},
        {"kind": "skill", "ref": "b", "run_count": 1},
        {"kind": "data", "ref": "c", "run_count": 1, "edge_source": "observed"},
    ]
    after = [
        {"kind": "project", "ref": "a", "run_count": 5},
        {"kind": "data", "ref": "c", "run_count": 1, "edge_source": "observed"},
        {"kind": "agent", "ref": "d", "run_count": 1},
    ]
    delta = goal_graph_versions.diff_snapshots(before, after)
    assert delta["added"] == [{"kind": "agent", "ref": "d"}]
    assert delta["removed"] == [{"kind": "skill", "ref": "b"}]
    assert delta["changed"] == [
        {
            "kind": "project",
            "ref": "a",
            "field": "run_count",
            "from": 1,
            "to": 5,
        }
    ]


def test_evidence_churn_is_not_a_change() -> None:
    """``evidence`` carries per-run pointers; if it diffed, every version
    would look touched. Only the tracked fields move a delta."""
    before = [{"kind": "project", "ref": "a", "evidence": {"cards": 3}}]
    after = [{"kind": "project", "ref": "a", "evidence": {"cards": 9}}]
    delta = goal_graph_versions.diff_snapshots(before, after)
    assert delta == {"added": [], "removed": [], "changed": []}


# ---------------------------------------------------------------------------
# The store — append, numbering, owner-copy, restore.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_record_version_snapshots_and_appends() -> None:
    tree, conn, store, goal = _wired()
    conn.edges = [_edge_row("project", "supplier-negotiation", run_count=3)]

    result = await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)

    assert result["version"] == 1
    assert result["scope"] == f"goal:{GOAL}"
    row = conn.versions[0]
    snapshot = json.loads(row["snapshot_json"])
    assert snapshot["goal"]["id"] == GOAL
    assert snapshot["metrics"][0]["name"] == "margin"
    assert snapshot["metrics"][0]["primary"] is True
    assert [e["ref"] for e in snapshot["edges"]["projects"]] == ["supplier-negotiation"]
    # The first version diffs against the empty graph — all added.
    delta = json.loads(row["delta_json"])
    assert delta["added"] == [{"kind": "project", "ref": "supplier-negotiation"}]
    assert delta["removed"] == [] and delta["changed"] == []


@pytest.mark.asyncio
async def test_version_numbers_are_monotonic_per_goal() -> None:
    tree, conn, store, goal = _wired()
    for expected in (1, 2, 3):
        result = await store.record_version(
            tree, OWNER, goal, actor="leo", connection=conn
        )
        assert result["version"] == expected
    assert [r["version"] for r in conn.versions] == [1, 2, 3]


@pytest.mark.asyncio
async def test_rows_copy_the_goals_owner_and_visibility() -> None:
    goal = _goal(owner="leo", visibility="private:leo")
    conn = _FakeConn([goal])
    registry = _Registry([goal])
    store = goal_graph_versions.GoalGraphVersionStore(registry._store)
    await store.record_version(
        _Tree(registry), OWNER, goal, actor="leo", connection=conn
    )
    row = conn.versions[0]
    assert row["owner_user_id"] == "leo" and row["visibility"] == "private:leo"


@pytest.mark.asyncio
async def test_the_second_version_diffs_against_the_first() -> None:
    tree, conn, store, goal = _wired()
    conn.edges = [_edge_row("project", "a")]
    await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)

    conn.edges = [
        _edge_row("project", "a", run_count=4),  # changed
        _edge_row("skill", "b"),  # added
    ]
    result = await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)

    delta = result["delta"]
    assert delta["added"] == [{"kind": "skill", "ref": "b"}]
    assert delta["removed"] == []
    assert [c["ref"] for c in delta["changed"]] == ["a"]


@pytest.mark.asyncio
async def test_restore_copies_the_snapshot_forward_never_rewrites() -> None:
    tree, conn, store, goal = _wired()
    conn.edges = [_edge_row("project", "a")]
    await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)
    conn.edges = [_edge_row("project", "b")]
    await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)

    result = await store.restore_version(
        tree, OWNER, goal, version=1, actor="leo", connection=conn
    )

    # A new row — v1 and v2 are untouched; the live edges were not consulted.
    assert result["version"] == 3 and result["restored_from"] == 1
    assert len(conn.versions) == 3
    restored = json.loads(conn.versions[2]["snapshot_json"])
    assert [e["ref"] for e in restored["edges"]["projects"]] == ["a"]
    delta = json.loads(conn.versions[2]["delta_json"])
    assert delta["restored_from"] == 1
    # v3's delta is v3-vs-v2: a removed, b added (roll-forward reads as a diff).
    assert delta["added"] == [{"kind": "project", "ref": "a"}]
    assert delta["removed"] == [{"kind": "project", "ref": "b"}]


@pytest.mark.asyncio
async def test_restore_of_a_missing_version_is_a_lookup_error() -> None:
    tree, conn, store, goal = _wired()
    with pytest.raises(LookupError):
        await store.restore_version(
            tree, OWNER, goal, version=9, actor="leo", connection=conn
        )


@pytest.mark.asyncio
async def test_list_versions_is_newest_first_with_delta_counts() -> None:
    tree, conn, store, goal = _wired()
    conn.edges = [_edge_row("project", "a")]
    await store.record_version(tree, OWNER, goal, actor="leo", connection=conn)
    conn.edges = [_edge_row("project", "a"), _edge_row("skill", "b")]
    await store.record_version(tree, OWNER, goal, actor="mia", connection=conn)

    rows = await store.list_versions(OWNER, GOAL, connection=conn)
    assert [r["version"] for r in rows] == [2, 1]
    assert rows[0]["current"] is True and rows[1]["current"] is False
    assert rows[0]["actor"] == "mia"
    assert rows[0]["added"] == 1 and rows[0]["removed"] == 0
    assert rows[0]["changed"] == 0


@pytest.mark.asyncio
async def test_an_unreadable_goal_lists_no_versions() -> None:
    """list_versions re-runs the C2 goal check — a member gets ``[]``, not
    rows, for a private goal's history."""
    goal = _goal(visibility="private:leo")
    conn = _FakeConn([goal])
    registry = _Registry([goal])
    store = goal_graph_versions.GoalGraphVersionStore(registry._store)
    assert await store.list_versions(MEMBER, GOAL, connection=conn) == []
    assert await store.get_version(MEMBER, GOAL, 1, connection=conn) is None
