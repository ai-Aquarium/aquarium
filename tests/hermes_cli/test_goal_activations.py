"""The Goal Atlas decision engine — status transitions, edge flips, executors.

The PG side is faked the way ``test_goals_atlas_api`` fakes it: a connection
stand-in keeps ``goal_suggestions`` / ``goal_correlations`` / ``goal_metrics``
as dicts and pattern-matches the handful of statements the module issues.
The projects_db side is real SQLite — ``projects_db.connect()`` into a tmp
path — so the link executors exercise the actual ``project_links`` write.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

import pytest

from hermes_cli import goal_activations
from hermes_cli.access import Principal, SHARED
from hermes_cli.goal_registry import GoalRecord

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER = Principal(user_id="mia", display="Mia", role="member")  # type: ignore[arg-type]
VIEWER = Principal(user_id="vic", display="Vic", role="viewer")  # type: ignore[arg-type]

GOAL = "22222222-2222-2222-2222-222222222222"
CHILD = "44444444-4444-4444-4444-444444444444"


def _goal(
    goal_id: str,
    title: str,
    *,
    owner: str = "leo",
    visibility: str = SHARED,
    tier: str = "participant",
    primary_metric: Optional[str] = None,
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
        tier=tier,
        primary_metric=primary_metric,
    )


def _suggestion(
    sid: str = "S1",
    stype: str = "link_project",
    *,
    status: str = "suggested",
    goal_id: str = GOAL,
    attach_goal_id: Optional[str] = GOAL,
    attach_ref: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    evidence: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "goal_id": goal_id,
        "sid": sid,
        "type": stype,
        "status": status,
        "attach_goal_id": attach_goal_id,
        "attach_ref": attach_ref,
        "payload_json": payload or {},
        "evidence_json": evidence or {},
        "resolved_at": None,
        "resolved_by": None,
    }


class _FakeConn:
    """The three tables ``goal_activations`` touches, held as dicts."""

    def __init__(self) -> None:
        self.suggestions: Dict[tuple, Dict[str, Any]] = {}
        # (goal_id, kind, ref, edge_source) -> row
        self.edges: Dict[tuple, Dict[str, Any]] = {}
        # (goal_id, metric_name) -> row
        self.metrics: Dict[tuple, Dict[str, Any]] = {}

    async def fetchrow(self, query: str, *args):
        if "goal_suggestions" in query:
            row = self.suggestions.get((str(args[0]), args[1]))
            return dict(row) if row is not None else None
        if "goal_metrics" in query:
            key = (str(args[0]), args[1])
            if key in self.metrics:
                self.metrics[key]["source_query"] = args[2]
                return {"name": args[1]}
            return None
        raise AssertionError(f"unexpected fetchrow: {query}")

    async def fetchval(self, query: str, *args):
        if "goal_correlations" in query:
            key = (str(args[0]), args[1], args[2], "observed")
            return 1 if key in self.edges else None
        raise AssertionError(f"unexpected fetchval: {query}")

    async def execute(self, query: str, *args):
        if "UPDATE goal_suggestions" in query:
            row = self.suggestions[(str(args[0]), args[1])]
            row["status"] = args[2]
            row["resolved_by"] = args[3]
            row["resolved_at"] = "now"
            return "UPDATE 1"
        if "DELETE FROM" in query and "goal_correlations" in query:
            self.edges.pop((str(args[0]), args[1], args[2], "suggested"), None)
            return "DELETE 1"
        if "UPDATE" in query and "goal_correlations" in query:
            key = (str(args[0]), args[1], args[2], "suggested")
            row = self.edges.pop(key, None)
            if row is not None:
                row["edge_source"] = "observed"
                row["last_seen_at"] = "now"
                self.edges[(key[0], key[1], key[2], "observed")] = row
            return "UPDATE 1"
        raise AssertionError(f"unexpected execute: {query}")


class _Registry:
    """Read/create goals + metrics in memory, C2-faithful enough for the
    executors (a private goal is invisible to anyone but its owner)."""

    def __init__(self, goals) -> None:
        self._store = SimpleNamespace(dsn="postgresql://stub")
        self._goals = {g.id: g for g in goals}
        self.metrics_added: list = []
        self.primary_set: Optional[tuple] = None
        self._next = 10

    def _readable(self, principal: Principal, goal: GoalRecord) -> bool:
        return principal.is_owner or goal.visibility in (
            SHARED,
            principal.private_visibility,
        )

    async def get_goal(self, principal, goal_id, *, connection=None):
        goal = self._goals.get(goal_id)
        return goal if goal is not None and self._readable(principal, goal) else None

    async def create_goal(self, principal, title, **kwargs):
        self._next += 1
        goal = _goal(
            f"{self._next:08x}-0000-0000-0000-000000000000",
            title,
            owner=principal.user_id,
            visibility=kwargs.get("visibility") or principal.private_visibility,
            tier=kwargs.get("tier") or "operational",
        )
        self._goals[goal.id] = goal
        return goal

    async def add_metric(self, principal, goal_id, metric, *, connection=None):
        self.metrics_added.append((goal_id, metric))
        return metric


class _Tree:
    def __init__(self, registry: _Registry) -> None:
        self.registry = registry

    async def set_primary_metric(
        self, principal, goal_id, metric_name, *, connection=None
    ):
        self.registry.primary_set = (goal_id, metric_name)
        return self.registry._goals[goal_id]


def _pconn(tmp_path: Path, *, rows: bool = True) -> sqlite3.Connection:
    from hermes_cli import projects_db

    conn = projects_db.connect(tmp_path / "projects.db")
    if rows:
        conn.execute(
            "INSERT INTO projects (id, slug, name, board_slug, created_at) "
            "VALUES ('p1', 'supplier-negotiation', 'Supplier Negotiation', "
            "'field', 1)"
        )
        conn.execute(
            "INSERT INTO project_playbook (project_id, rev, active, "
            "created_at) VALUES ('p1', 2, 1, 1)"
        )
        conn.commit()
    return conn


@pytest.mark.asyncio
async def test_activate_link_project_runs_the_link_and_flips_the_edge(
    tmp_path: Path,
) -> None:
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "project", "supplier-negotiation", "suggested")] = {
        "ref": "supplier-negotiation"
    }
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    pconn = _pconn(tmp_path)

    result = await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn, pconn=pconn,
    )

    assert result["status"] == "active"
    assert result["resolved_by"] == "leo"
    assert result["detail"]["project"] == "supplier-negotiation"
    assert result["detail"]["link"] == "added"
    stored = conn.suggestions[(GOAL, "S1")]
    assert stored["status"] == "active" and stored["resolved_by"] == "leo"
    # The suggested mirror became observed; no suggested row remains.
    assert (GOAL, "project", "supplier-negotiation", "observed") in conn.edges
    assert (GOAL, "project", "supplier-negotiation", "suggested") not in conn.edges
    # And the real mechanism ran: a project_links(kind='goal') row exists.
    link = pconn.execute(
        "SELECT kind, profile, ref, added_by FROM project_links "
        "WHERE project_id = 'p1'"
    ).fetchone()
    assert link["kind"] == "goal" and link["ref"] == GOAL
    assert link["added_by"] == "leo"
    pconn.close()


@pytest.mark.asyncio
async def test_activate_link_project_attaches_to_the_child(tmp_path: Path) -> None:
    """A suggestion attached to a sub-goal links the project to that child —
    and flips the *child's* suggested edge, not the page goal's."""
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation", attach_goal_id=CHILD)
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(CHILD, "project", "supplier-negotiation", "suggested")] = {}
    tree = _Tree(
        _Registry([_goal(GOAL, "Sourcing cost"), _goal(CHILD, "Payment terms")])
    )
    pconn = _pconn(tmp_path)

    result = await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn, pconn=pconn,
    )

    assert result["detail"]["goal_id"] == CHILD
    link = pconn.execute(
        "SELECT ref FROM project_links WHERE project_id = 'p1' AND kind = 'goal'"
    ).fetchone()
    assert link["ref"] == CHILD
    assert (CHILD, "project", "supplier-negotiation", "observed") in conn.edges
    pconn.close()


@pytest.mark.asyncio
async def test_an_active_row_replays_without_rerunning_the_mechanism() -> None:
    conn = _FakeConn()
    row = _suggestion(status="active", attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    # pconn=None would blow up inside the executor — the idempotent path
    # must never reach it.
    result = await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn,
    )
    assert result["status"] == "active"
    assert result["detail"]["already"] is True


@pytest.mark.asyncio
async def test_a_declined_row_cannot_be_activated() -> None:
    conn = _FakeConn()
    row = _suggestion(status="declined", attach_ref="x")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    with pytest.raises(goal_activations.SuggestionConflictError):
        await goal_activations.activate(
            tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
            subject="leo", conn=conn,
        )


@pytest.mark.asyncio
async def test_decline_tombstones_and_drops_the_suggested_edge() -> None:
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "project", "supplier-negotiation", "suggested")] = {}
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))

    result = await goal_activations.decline(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn,
    )

    assert result["status"] == "declined"
    assert conn.suggestions[(GOAL, "S1")]["status"] == "declined"
    assert conn.edges == {}

    # And an already-active row cannot be declined.
    row["status"] = "active"
    with pytest.raises(goal_activations.SuggestionConflictError):
        await goal_activations.decline(
            tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
            subject="leo", conn=conn,
        )


@pytest.mark.asyncio
async def test_decline_is_idempotent() -> None:
    conn = _FakeConn()
    row = _suggestion(status="declined")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    result = await goal_activations.decline(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn,
    )
    assert result["detail"]["already"] is True


@pytest.mark.asyncio
async def test_activate_flips_nothing_when_the_observed_edge_already_exists(
    tmp_path: Path,
) -> None:
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "project", "supplier-negotiation", "suggested")] = {}
    conn.edges[(GOAL, "project", "supplier-negotiation", "observed")] = {}
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    pconn = _pconn(tmp_path)

    await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn, pconn=pconn,
    )

    # No PK collision: the suggested row is dropped, observed kept.
    assert (GOAL, "project", "supplier-negotiation", "observed") in conn.edges
    assert (GOAL, "project", "supplier-negotiation", "suggested") not in conn.edges
    pconn.close()


@pytest.mark.asyncio
async def test_bind_playbook_links_the_project_and_requires_the_rev(
    tmp_path: Path,
) -> None:
    conn = _FakeConn()
    row = _suggestion(
        stype="bind_playbook", attach_ref="supplier-negotiation#rev2"
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[
        (GOAL, "playbook", "supplier-negotiation#rev2", "suggested")
    ] = {}
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    pconn = _pconn(tmp_path)

    result = await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn, pconn=pconn,
    )
    assert result["detail"]["playbook_rev"] == 2
    assert result["detail"]["link"] == "added"
    assert (
        GOAL, "playbook", "supplier-negotiation#rev2", "observed"
    ) in conn.edges

    # A discarded rev is a stale suggestion — LookupError, nothing written.
    row2 = _suggestion(
        sid="S2", stype="bind_playbook", attach_ref="supplier-negotiation#rev9"
    )
    conn.suggestions[(GOAL, "S2")] = dict(row2)
    with pytest.raises(LookupError):
        await goal_activations.activate(
            tree, OWNER, goal=tree.registry._goals[GOAL], row=row2,
            subject="leo", conn=conn, pconn=pconn,
        )
    pconn.close()


@pytest.mark.asyncio
async def test_adopt_input_binds_the_ref_to_the_primary_metric() -> None:
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost", primary_metric="margin")
    row = _suggestion(stype="adopt_input", attach_ref="/data/wholesale.csv")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.metrics[(GOAL, "margin")] = {"name": "margin", "source_query": ""}
    conn.edges[(GOAL, "data", "/data/wholesale.csv", "suggested")] = {}
    tree = _Tree(_Registry([goal]))

    result = await goal_activations.activate(
        tree, OWNER, goal=goal, row=row, subject="leo", conn=conn,
    )

    assert result["detail"]["metric"] == "margin"
    assert conn.metrics[(GOAL, "margin")]["source_query"] == "/data/wholesale.csv"
    assert (GOAL, "data", "/data/wholesale.csv", "observed") in conn.edges


@pytest.mark.asyncio
async def test_adopt_input_needs_a_metric() -> None:
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")  # no primary metric
    row = _suggestion(stype="adopt_input", attach_ref="/data/x.csv")
    with pytest.raises(ValueError):
        await goal_activations.activate(
            tree := _Tree(_Registry([goal])), OWNER, goal=goal, row=row,
            subject="leo", conn=conn,
        )
    # An override name rescues it — the frontend can pass one explicitly.
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.metrics[(GOAL, "unit cost")] = {"name": "unit cost"}
    result = await goal_activations.activate(
        tree, OWNER, goal=goal, row=row, subject="leo", conn=conn,
        overrides={"metric_name": "unit cost"},
    )
    assert result["detail"]["metric"] == "unit cost"


@pytest.mark.asyncio
async def test_new_metric_writes_the_metric_and_marks_it_primary() -> None:
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")
    row = _suggestion(
        stype="new_metric",
        payload={"title": "Give Sourcing cost a measurable target"},
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([goal]))

    result = await goal_activations.activate(
        tree, OWNER, goal=goal, row=row, subject="leo", conn=conn,
        overrides={"name": "unit cost", "target": 100, "unit": "USD",
                   "primary": True},
    )

    goal_id, metric = tree.registry.metrics_added[0]
    assert goal_id == GOAL and metric.name == "unit cost"
    assert metric.target == 100.0 and metric.unit == "USD"
    assert tree.registry.primary_set == (GOAL, "unit cost")
    assert result["status"] == "active"


@pytest.mark.asyncio
async def test_new_metric_requires_a_name() -> None:
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")
    row = _suggestion(stype="new_metric")
    with pytest.raises(ValueError):
        await goal_activations.activate(
            _Tree(_Registry([goal])), OWNER, goal=goal, row=row,
            subject="leo", conn=conn,
        )


@pytest.mark.asyncio
async def test_new_sub_goal_creates_an_operational_child() -> None:
    conn = _FakeConn()
    parent = _goal(GOAL, "Sourcing cost", tier="participant")
    row = _suggestion(
        stype="new_sub_goal",
        payload={
            "title": "Group 3 unlinked tasks under a sub-goal",
            "description": "task a; task b; task c",
        },
        evidence={"task_titles": ["Negotiate payment terms"]},
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([parent]))

    result = await goal_activations.activate(
        tree, OWNER, goal=parent, row=row, subject="leo", conn=conn,
    )

    detail = result["detail"]
    child = tree.registry._goals[detail["goal_id"]]
    assert detail["tier"] == "operational"  # one below the participant parent
    assert child.title == "Negotiate payment terms"
    assert detail["parent_goal_id"] == GOAL
    # new_sub_goal writes no correlation edge.
    assert "edge" not in result["detail"]


@pytest.mark.asyncio
async def test_new_sub_goal_under_an_operational_parent_cannot_land() -> None:
    conn = _FakeConn()
    parent = _goal(GOAL, "Leaf", tier="operational")
    row = _suggestion(stype="new_sub_goal", payload={"title": "x"})
    with pytest.raises(goal_activations.ExecutorError):
        await goal_activations.activate(
            _Tree(_Registry([parent])), OWNER, goal=parent, row=row,
            subject="leo", conn=conn,
        )


@pytest.mark.asyncio
async def test_assign_agent_grants_the_bound_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes_cli.gts import GtsAssignmentError

    calls: list[tuple] = []

    class _Centre:
        def __init__(self, store) -> None:
            pass

        async def initialize(self, *, connection=None) -> None:
            pass

        async def assign(
            self, principal, item_kind, item_id, assignee, *, actor, connection=None
        ):
            calls.append((item_id, assignee))
            if item_id == "t2":
                raise GtsAssignmentError("already has an active assignee")
            return object()

    monkeypatch.setattr("hermes_cli.gts.GtsCentre", _Centre)
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")
    row = _suggestion(
        stype="assign_agent",
        attach_ref="growth",
        evidence={"task_ids": ["t1", "t2", "t3"]},
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "agent", "growth", "suggested")] = {}
    tree = _Tree(_Registry([goal]))

    result = await goal_activations.activate(
        tree, OWNER, goal=goal, row=row, subject="leo", conn=conn,
    )

    assert result["detail"]["assigned"] == ["t1", "t3"]
    assert result["detail"]["skipped"][0]["task_id"] == "t2"
    assert calls == [("t1", "growth"), ("t2", "growth"), ("t3", "growth")]
    assert (GOAL, "agent", "growth", "observed") in conn.edges


@pytest.mark.asyncio
async def test_assign_agent_with_nothing_routable_is_an_executor_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes_cli.gts import GtsAssignmentError

    class _Centre:
        def __init__(self, store) -> None:
            pass

        async def initialize(self, *, connection=None) -> None:
            pass

        async def assign(self, *args, **kwargs):
            raise GtsAssignmentError("already assigned")

    monkeypatch.setattr("hermes_cli.gts.GtsCentre", _Centre)
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")
    row = _suggestion(
        stype="assign_agent",
        attach_ref="growth",
        evidence={"task_ids": ["t1"]},
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    with pytest.raises(goal_activations.ExecutorError):
        await goal_activations.activate(
            _Tree(_Registry([goal])), OWNER, goal=goal, row=row,
            subject="leo", conn=conn,
        )
    # The row stays pending — the human can fix and retry.
    assert conn.suggestions[(GOAL, "S1")]["status"] == "suggested"


def test_the_write_gate_is_owner_or_role_owner() -> None:
    goal = _goal(GOAL, "Sourcing cost", owner="leo")
    goal_activations._require_writable(OWNER, goal)
    with pytest.raises(PermissionError):
        goal_activations._require_writable(MEMBER, goal)
    with pytest.raises(PermissionError):
        goal_activations._require_writable(VIEWER, goal)


# ---------------------------------------------------------------------------
# Graph versions — every successful activate appends one (PR7); declines and
# versioning failures stay out of the decision's way.
# ---------------------------------------------------------------------------


def _versions_stub(monkeypatch: pytest.MonkeyPatch, calls: list) -> None:
    """A ``GoalGraphVersionStore`` that records appends without PG."""

    class _Store:
        def __init__(self, store) -> None:
            pass

        async def record_version(
            self, tree, principal, goal, *, actor, connection=None
        ):
            calls.append({"goal_id": str(goal.id), "actor": actor})
            return {
                "version": len(calls),
                "scope": f"goal:{goal.id}",
                "delta": {"added": [], "removed": [], "changed": []},
            }

    monkeypatch.setattr(
        "hermes_cli.goal_graph_versions.GoalGraphVersionStore", _Store
    )


@pytest.mark.asyncio
async def test_every_successful_activate_appends_a_graph_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list = []
    _versions_stub(monkeypatch, calls)
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "project", "supplier-negotiation", "suggested")] = {}
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))
    pconn = _pconn(tmp_path)

    result = await goal_activations.activate(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn, pconn=pconn,
    )

    assert calls == [{"goal_id": GOAL, "actor": "leo"}]
    assert result["detail"]["version"] == 1
    pconn.close()


@pytest.mark.asyncio
async def test_a_versioning_failure_never_blocks_the_decision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``record_version`` is best-effort on the decision path: a store that
    cannot write versions must not roll back a human act that already ran."""

    class _Broken:
        def __init__(self, store) -> None:
            pass

        async def record_version(self, *args, **kwargs):
            raise RuntimeError("pg down")

    monkeypatch.setattr(
        "hermes_cli.goal_graph_versions.GoalGraphVersionStore", _Broken
    )
    conn = _FakeConn()
    goal = _goal(GOAL, "Sourcing cost")
    row = _suggestion(
        stype="new_metric", payload={"title": "Give it a target"}
    )
    conn.suggestions[(GOAL, "S1")] = dict(row)
    tree = _Tree(_Registry([goal]))

    result = await goal_activations.activate(
        tree, OWNER, goal=goal, row=row, subject="leo", conn=conn,
        overrides={"name": "unit cost", "target": 100},
    )

    assert result["status"] == "active"
    assert "version" not in result["detail"]


@pytest.mark.asyncio
async def test_decline_stays_out_of_versioning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    _versions_stub(monkeypatch, calls)
    conn = _FakeConn()
    row = _suggestion(attach_ref="supplier-negotiation")
    conn.suggestions[(GOAL, "S1")] = dict(row)
    conn.edges[(GOAL, "project", "supplier-negotiation", "suggested")] = {}
    tree = _Tree(_Registry([_goal(GOAL, "Sourcing cost")]))

    await goal_activations.decline(
        tree, OWNER, goal=tree.registry._goals[GOAL], row=row,
        subject="leo", conn=conn,
    )

    assert calls == []
