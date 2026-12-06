"""The Goal Atlas read surface — payload shape, scope, and the agent filter.

Store-backed pieces are faked the same way ``test_goals_api`` fakes them: a
tree/registry stand-in records what the route asked for, ``_resolve_principal``
is bound to canned principals, and ``GoalCorrelationStore`` is replaced with a
fixture edge list. What is asserted is the *assembly* — the C2 404 convention,
the ladder-derived tree rows, metric states, edge grouping, and the
``?agent=`` filter — which is the part this route owns.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import pytest
from fastapi import HTTPException

from hermes_cli import goals_atlas_api
from hermes_cli.access import Principal, SHARED
from hermes_cli.goal_registry import GoalRecord
from hermes_cli.goals import GoalMetric

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER = Principal(user_id="mia", display="Mia", role="member")  # type: ignore[arg-type]

ROOT = "11111111-1111-1111-1111-111111111111"
FOCUS = "22222222-2222-2222-2222-222222222222"
SIBLING = "33333333-3333-3333-3333-333333333333"
CHILD = "44444444-4444-4444-4444-444444444444"


class _Request:
    def __init__(self, *, agent: str = "", as_user: str = "") -> None:
        self.query_params: dict[str, str] = {}
        if agent:
            self.query_params["agent"] = agent
        if as_user:
            self.query_params["as"] = as_user
        self.headers: dict[str, str] = {}


def _goal(
    goal_id: str,
    title: str,
    *,
    parent: Optional[str] = None,
    tier: str = "operational",
    owner: str = "leo",
    visibility: str = SHARED,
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
        parent_goal_id=parent,
        tier=tier,
        primary_metric=primary_metric,
    )


class _Conn:
    async def close(self) -> None:
        pass

    async def fetch(self, *_args, **_kwargs):
        return []


class _Registry:
    """A C2-faithful registry stand-in: reads return only what the principal
    may see, so the route's own behaviour is what the tests exercise."""

    def __init__(self, goals, metrics=None, progress=None) -> None:
        self._store = SimpleNamespace(dsn="postgresql://stub")
        self._goals = {goal.id: goal for goal in goals}
        self._metrics = metrics or {}
        self._progress = progress or {}

    async def _connect(self):
        return _Conn()

    def _readable(self, principal: Principal, goal: GoalRecord) -> bool:
        return principal.is_owner or goal.visibility in (
            SHARED,
            principal.private_visibility,
        )

    async def get_goal(self, principal, goal_id, *, connection=None):
        goal = self._goals.get(goal_id)
        return goal if goal is not None and self._readable(principal, goal) else None

    async def list_goals(self, principal, *, status=None, connection=None):
        return [
            goal for goal in self._goals.values() if self._readable(principal, goal)
        ]

    async def list_metrics(self, principal, goal_id, *, connection=None):
        if await self.get_goal(principal, goal_id, connection=connection) is None:
            return []
        return list(self._metrics.get(goal_id, []))

    async def list_progress(self, principal, goal_id, *, connection=None):
        if await self.get_goal(principal, goal_id, connection=connection) is None:
            return []
        return list(self._progress.get(goal_id, []))


class _Tree:
    def __init__(self, registry: _Registry) -> None:
        self.registry = registry

    async def ladder(self, principal, goal_id, *, connection=None):
        goals = {
            goal.id: goal
            for goal in await self.registry.list_goals(principal, connection=connection)
        }
        start = goals.get(goal_id)
        if start is None:
            return []
        chain = [start]
        seen = {start.id}
        while chain[-1].parent_goal_id is not None:
            parent = goals.get(chain[-1].parent_goal_id)
            if parent is None or parent.id in seen:
                break
            chain.append(parent)
            seen.add(parent.id)
        return chain


EDGES = [
    {
        "goal_id": FOCUS,
        "kind": "project",
        "ref": "supplier-negotiation",
        "edge_source": "observed",
        "evidence_json": {"project_id": "p1", "cards": 3},
        "outcome_stats_json": {"runs": 3, "done": 2, "failed": 1},
        "run_count": 3,
        "first_seen_at": None,
        "last_seen_at": None,
    },
    {
        "goal_id": FOCUS,
        "kind": "playbook",
        "ref": "supplier-negotiation#rev3",
        "edge_source": "observed",
        # jsonb reaches the route as text on a raw asyncpg connection.
        "evidence_json": json.dumps({"project_slug": "supplier-negotiation", "rev": 3}),
        "outcome_stats_json": "{}",
        "run_count": 0,
        "first_seen_at": None,
        "last_seen_at": None,
    },
    {
        "goal_id": FOCUS,
        "kind": "skill",
        "ref": "negotiation-scripts",
        "edge_source": "observed",
        "evidence_json": {"uses": 2, "profiles": ["growth"]},
        "outcome_stats_json": {"success": 1, "failure": 1},
        "run_count": 2,
        "first_seen_at": None,
        "last_seen_at": None,
    },
    {
        "goal_id": FOCUS,
        "kind": "data",
        "ref": "/data/wholesale.csv",
        "edge_source": "observed",
        "evidence_json": {"project_slug": "supplier-negotiation"},
        "outcome_stats_json": {},
        "run_count": 0,
        "first_seen_at": None,
        "last_seen_at": None,
    },
    {
        "goal_id": FOCUS,
        "kind": "agent",
        "ref": "growth",
        "edge_source": "observed",
        "evidence_json": {"projects": ["supplier-negotiation"]},
        "outcome_stats_json": {"done": 2, "completed": 2},
        "run_count": 4,
        "first_seen_at": None,
        "last_seen_at": None,
    },
    {
        "goal_id": FOCUS,
        "kind": "agent",
        "ref": "ops",
        "edge_source": "observed",
        "evidence_json": {"projects": ["other-project"]},
        "outcome_stats_json": {"failed": 1},
        "run_count": 1,
        "first_seen_at": None,
        "last_seen_at": None,
    },
]


SUGGESTIONS = [
    {
        "goal_id": FOCUS,
        "sid": "S3",
        "type": "link_project",
        "status": "suggested",
        "attach_goal_id": FOCUS,
        "attach_ref": "supplier-negotiation",
        "payload_json": {
            "title": "supplier-negotiation",
            "description": "Unlinked project with 4 goal-bound tasks",
        },
        "evidence_json": {"tasks": 4},
        "confidence": 0.82,
        "created_at": None,
        "resolved_at": None,
        "resolved_by": None,
    }
]


class _CorrelationStore:
    def __init__(self, store) -> None:
        pass

    async def list_edges(self, principal, goal_id, *, connection=None):
        return [dict(row, goal_id=goal_id) for row in EDGES]


class _SuggestionStore:
    def __init__(self, store) -> None:
        pass

    async def list_suggestions(self, principal, goal_id, *, connection=None):
        return [dict(row, goal_id=goal_id) for row in SUGGESTIONS]


#: Rail summaries the ``_VersionStore`` fake hands back — a test pushes rows
#: here to see them reach the payload, same convention as EDGES/SUGGESTIONS.
VERSIONS: list = []


class _VersionStore:
    """The read side the Atlas routes consume; restore is a write the
    decision tests monkeypatch at the class level."""

    def __init__(self, store) -> None:
        pass

    async def list_versions(
        self, principal, goal_id, *, connection=None, limit=20
    ):
        return [dict(row, goal_id=goal_id) for row in VERSIONS]

    async def get_version(self, principal, goal_id, version, *, connection=None):
        for row in VERSIONS:
            if row.get("version") == version:
                return dict(row, goal_id=goal_id)
        return None

    async def restore_version(
        self, tree, principal, goal, *, version, actor, connection=None
    ):
        raise AssertionError("restore_version must be stubbed by the test")


@pytest.fixture()
def wired(monkeypatch: pytest.MonkeyPatch) -> _Tree:
    goals = [
        _goal(ROOT, "Revenue", tier="entity", primary_metric="top-line"),
        _goal(
            FOCUS, "Sourcing cost", parent=ROOT, tier="profile", primary_metric="margin"
        ),
        _goal(SIBLING, "Retention", parent=ROOT, tier="profile"),
        _goal(CHILD, "Payment terms", parent=FOCUS, tier="participant"),
    ]
    metrics = {
        ROOT: [GoalMetric(name="top-line", target=200.0, current=150.0)],
        FOCUS: [
            GoalMetric(name="margin", target=100.0, current=58.0, unit="%"),
            GoalMetric(name="untracked", target=None, current=0.0),
        ],
        CHILD: [GoalMetric(name="days", target=30.0, current=30.0)],
    }
    now = datetime.now(timezone.utc)
    progress = {
        FOCUS: [
            {
                "metric_name": "margin",
                "ts": now - timedelta(hours=1),
                "value": 58.0,
                "note": "",
            },
        ],
    }
    tree = _Tree(_Registry(goals, metrics, progress))
    monkeypatch.setattr(goals_atlas_api, "_tree", lambda: tree)
    monkeypatch.setattr(goals_atlas_api, "_ready", _ready_true)
    monkeypatch.setattr(
        "hermes_cli.goal_correlations.GoalCorrelationStore",
        _CorrelationStore,
    )
    monkeypatch.setattr(
        "hermes_cli.goal_suggestions.GoalSuggestionStore",
        _SuggestionStore,
    )
    monkeypatch.setattr(
        "hermes_cli.goal_graph_versions.GoalGraphVersionStore",
        _VersionStore,
    )
    return tree


async def _ready_true(_tree) -> bool:
    return True


def _bind(monkeypatch: pytest.MonkeyPatch, actor: Principal) -> None:
    async def _resolve(request, *, allow_as: bool = False):
        as_user = request.query_params.get("as") or request.headers.get(
            "X-Hermes-User-Id"
        )
        if allow_as and as_user and actor.role in ("owner", "admin"):
            return Principal(user_id=as_user, display=as_user, role="member")
        return actor

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )


@pytest.mark.asyncio
async def test_an_invisible_goal_is_a_404_not_a_leak(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, MEMBER)
    payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request())
    assert payload["goal"]["id"] == FOCUS  # shared goals read fine

    private = _goal(
        "55555555-5555-5555-5555-555555555555",
        "Mine",
        owner="leo",
        visibility="private:leo",
    )
    wired.registry._goals[private.id] = private
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.get_goal_atlas(private.id, _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_the_atlas_payload_shape(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request())

    goal = payload["goal"]
    assert goal["id"] == FOCUS
    assert goal["title"] == "Sourcing cost"
    # score_from_metrics over the measurable metrics: margin is 58/100; the
    # untracked metric carries no target and contributes nothing.
    assert goal["score"] == 58
    assert goal["level"] == 1
    assert goal["path"] == [
        {"id": ROOT, "title": "Revenue"},
        {"id": FOCUS, "title": "Sourcing cost"},
    ]
    assert goal["measurable"] is True
    assert goal["source"] == "manual"

    metrics = {row["name"]: row for row in payload["metrics"]}
    assert metrics["margin"]["primary"] is True
    assert metrics["margin"]["value"] == 58.0
    assert metrics["margin"]["state"] == "in_progress"
    assert metrics["untracked"]["state"] == "unmeasured"

    tree = {row["id"]: row for row in payload["tree"]}
    assert [row["id"] for row in payload["tree"]] == [ROOT, FOCUS, CHILD, SIBLING]
    assert tree[ROOT]["depth"] == 0 and tree[ROOT]["children_hint"] == 2
    assert tree[FOCUS]["depth"] == 1 and tree[FOCUS]["children_hint"] == 1
    assert tree[CHILD]["depth"] == 2
    assert tree[CHILD]["score"] == 100  # days: 30/30 achieved
    assert tree[SIBLING]["score"] is None  # unmeasured is not zero

    edges = payload["edges"]
    assert [e["ref"] for e in edges["projects"]] == ["supplier-negotiation"]
    assert [e["ref"] for e in edges["skills"]] == ["negotiation-scripts"]
    assert [e["ref"] for e in edges["data"]] == ["/data/wholesale.csv"]
    assert {e["ref"] for e in edges["agents"]} == {"growth", "ops"}
    assert [e["ref"] for e in edges["playbooks"]] == ["supplier-negotiation#rev3"]
    # jsonb arriving as text is decoded into a mapping.
    assert edges["playbooks"][0]["evidence"]["rev"] == 3

    agents = payload["agents"]
    assert [a["profile"] for a in agents] == ["growth", "ops"]  # runs desc
    assert agents[0]["runs"] == 4
    assert agents[0]["share"] == pytest.approx(4 / 5)
    assert agents[1]["share"] == pytest.approx(1 / 5)

    suggestions = payload["suggestions"]
    assert [s["sid"] for s in suggestions] == ["S3"]
    assert suggestions[0]["type"] == "link_project"
    assert suggestions[0]["label"] == "supplier-negotiation"
    assert suggestions[0]["confidence"] == 0.82
    assert payload["versions"] == []


@pytest.mark.asyncio
async def test_the_agent_filter_scopes_edges_and_the_rail(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request(agent="growth"))
    edges = payload["edges"]
    # growth ran supplier-negotiation and used negotiation-scripts there.
    assert [e["ref"] for e in edges["projects"]] == ["supplier-negotiation"]
    assert [e["ref"] for e in edges["skills"]] == ["negotiation-scripts"]
    assert [e["ref"] for e in edges["data"]] == ["/data/wholesale.csv"]
    assert [e["ref"] for e in edges["playbooks"]] == ["supplier-negotiation#rev3"]
    assert [a["profile"] for a in payload["agents"]] == ["growth"]
    # The share stays the agent's share of *all* work on the goal.
    assert payload["agents"][0]["share"] == pytest.approx(4 / 5)


@pytest.mark.asyncio
async def test_an_agent_with_no_edges_on_the_goal_gets_an_empty_atlas(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request(agent="nobody"))
    edges = payload["edges"]
    assert edges["projects"] == []
    assert edges["skills"] == []
    assert edges["data"] == []
    assert payload["agents"] == []


# ---------------------------------------------------------------------------
# Suggestion decisions — the human-act POSTs.
# ---------------------------------------------------------------------------


def _human(monkeypatch: pytest.MonkeyPatch, subject: str = "leo") -> None:
    """Stand in for a verified interactive session."""
    async def _gate(request, act: str) -> str:
        return subject

    monkeypatch.setattr(goals_atlas_api, "_require_human", _gate)


def _no_audit(monkeypatch: pytest.MonkeyPatch) -> list:
    """Capture (rather than run) the C5 audit write."""
    calls: list = []

    async def _record(tree, principal, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(goals_atlas_api, "_record_decision", _record)
    return calls


@pytest.mark.asyncio
async def test_a_decision_needs_a_verified_human(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)

    async def _refuse(request, act: str) -> str:
        raise HTTPException(status_code=403, detail=f"{act} is a human act")

    monkeypatch.setattr(goals_atlas_api, "_require_human", _refuse)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(FOCUS, "S3", _Request())
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.decline_goal_suggestion(FOCUS, "S3", _Request())
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_an_unknown_suggestion_is_a_404(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import goal_activations

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)

    async def _none(conn, goal_id, sid):
        return None

    monkeypatch.setattr(goal_activations, "_row_for", _none)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(FOCUS, "S9", _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_an_invisible_goal_is_a_404_not_a_403(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 on the decision route too — the human check passes, the goal
    still must not leak."""
    _bind(monkeypatch, MEMBER)
    _human(monkeypatch, "mia")
    wired.registry._goals[CHILD] = _goal(
        CHILD, "Mine", owner="leo", visibility="private:leo"
    )
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(CHILD, "S1", _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_a_member_cannot_decide_on_the_owners_goal(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readable ≠ writable: a shared goal the member may view still refuses
    their activate — the suggestion's goal belongs to ``leo``."""
    from hermes_cli import goal_activations

    _bind(monkeypatch, MEMBER)
    _human(monkeypatch, "mia")

    async def _row(conn, goal_id, sid):
        return dict(SUGGESTIONS[0])

    monkeypatch.setattr(goal_activations, "_row_for", _row)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(FOCUS, "S3", _Request())
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_activate_delegates_to_the_engine_and_audits(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import goal_activations

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _no_audit(monkeypatch)
    row = dict(SUGGESTIONS[0])
    seen: dict = {}

    async def _fetch(conn, goal_id, sid):
        return dict(row)

    async def _activate(tree, principal, **kwargs):
        seen.update(kwargs)
        return {"sid": "S3", "type": "link_project", "status": "active",
                "resolved_by": "leo", "resolved_at": "t", "detail": {}}

    monkeypatch.setattr(goal_activations, "_row_for", _fetch)
    monkeypatch.setattr(goal_activations, "activate", _activate)

    payload = await goals_atlas_api.activate_goal_suggestion(
        FOCUS, "S3", _Request()
    )
    assert payload["status"] == "active" and payload["sid"] == "S3"
    assert seen["subject"] == "leo"
    assert seen["goal"].id == FOCUS
    assert audits and audits[0]["action"] == "goal.suggestion_activate"
    assert audits[0]["subject"] == "leo"


@pytest.mark.asyncio
async def test_decline_passes_through_and_audits(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import goal_activations

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _no_audit(monkeypatch)

    async def _fetch(conn, goal_id, sid):
        return dict(SUGGESTIONS[0])

    async def _decline(tree, principal, **kwargs):
        return {"sid": "S3", "type": "link_project", "status": "declined",
                "resolved_by": "leo", "resolved_at": "t", "detail": {}}

    monkeypatch.setattr(goal_activations, "_row_for", _fetch)
    monkeypatch.setattr(goal_activations, "decline", _decline)

    payload = await goals_atlas_api.decline_goal_suggestion(
        FOCUS, "S3", _Request()
    )
    assert payload["status"] == "declined"
    assert audits and audits[0]["action"] == "goal.suggestion_decline"


@pytest.mark.asyncio
async def test_a_conflict_maps_to_409_and_an_executor_failure_to_502(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import goal_activations

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)

    async def _fetch(conn, goal_id, sid):
        return dict(SUGGESTIONS[0])

    async def _conflict(tree, principal, **kwargs):
        raise goal_activations.SuggestionConflictError("already declined")

    async def _broken(tree, principal, **kwargs):
        raise goal_activations.ExecutorError("playbook rev is gone")

    monkeypatch.setattr(goal_activations, "_row_for", _fetch)
    monkeypatch.setattr(goal_activations, "activate", _conflict)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(FOCUS, "S3", _Request())
    assert excinfo.value.status_code == 409

    monkeypatch.setattr(goal_activations, "activate", _broken)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.activate_goal_suggestion(FOCUS, "S3", _Request())
    assert excinfo.value.status_code == 502


@pytest.mark.asyncio
async def test_a_stale_metric_is_reported_by_the_cadence_rule(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    now = datetime.now(timezone.utc)
    wired.registry._metrics[FOCUS] = [
        GoalMetric(name="margin", target=100.0, current=58.0, cadence="1d")
    ]
    wired.registry._progress[FOCUS] = [
        {
            "metric_name": "margin",
            "ts": now - timedelta(days=3),
            "value": 58.0,
            "note": "",
        },
    ]
    payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request())
    metrics = {row["name"]: row for row in payload["metrics"]}
    assert metrics["margin"]["state"] == "stale"


# ---------------------------------------------------------------------------
# Graph versions — the rail, the read-only detail route, restore (PR7).
# ---------------------------------------------------------------------------


def _version_summary(version: int, **overrides) -> dict:
    row = {
        "version": version,
        "scope": f"goal:{FOCUS}",
        "actor": "leo",
        "at": "2026-12-05T10:00:00+00:00",
        "score": 58,
        "added": 2,
        "removed": 0,
        "changed": 1,
        "restored_from": None,
        "current": version == 2,
    }
    row.update(overrides)
    return row


@pytest.mark.asyncio
async def test_the_version_rail_reaches_the_payload(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    VERSIONS.extend([_version_summary(2), _version_summary(1, current=False)])
    try:
        payload = await goals_atlas_api.get_goal_atlas(FOCUS, _Request())
    finally:
        VERSIONS.clear()
    assert [v["version"] for v in payload["versions"]] == [2, 1]
    assert payload["versions"][0]["current"] is True
    assert payload["versions"][0]["added"] == 2
    assert payload["versions"][0]["actor"] == "leo"


@pytest.mark.asyncio
async def test_a_version_detail_returns_its_snapshot_and_delta(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    VERSIONS.append(
        _version_summary(
            1,
            snapshot={"goal": {"id": FOCUS}, "edges": {"projects": []}},
            delta={
                "added": [{"kind": "project", "ref": "supplier-negotiation"}],
                "removed": [],
                "changed": [],
            },
        )
    )
    try:
        payload = await goals_atlas_api.get_goal_atlas_version(
            FOCUS, 1, _Request()
        )
    finally:
        VERSIONS.clear()
    assert payload["version"] == 1
    assert payload["goal_id"] == FOCUS
    assert payload["delta"]["added"][0]["ref"] == "supplier-negotiation"


@pytest.mark.asyncio
async def test_an_unknown_version_is_a_404(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.get_goal_atlas_version(FOCUS, 9, _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_an_invisible_goals_version_is_a_404(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 on the version route: an unreadable goal's history must not leak."""
    _bind(monkeypatch, MEMBER)
    private = _goal(
        "55555555-5555-5555-5555-555555555555",
        "Mine",
        owner="leo",
        visibility="private:leo",
    )
    wired.registry._goals[private.id] = private
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.get_goal_atlas_version(private.id, 1, _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_restore_appends_a_new_version_and_audits(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _no_audit(monkeypatch)
    seen: dict = {}

    async def _restore(
        self, tree, principal, goal, *, version, actor, connection=None
    ):
        seen.update(version=version, actor=actor, goal_id=str(goal.id))
        return {
            "goal_id": str(goal.id),
            "version": 3,
            "restored_from": version,
            "delta": {"added": [], "removed": [], "changed": []},
        }

    monkeypatch.setattr(_VersionStore, "restore_version", _restore)
    payload = await goals_atlas_api.restore_goal_atlas_version(
        FOCUS, 1, _Request()
    )
    assert payload["version"] == 3 and payload["restored_from"] == 1
    assert seen == {"version": 1, "actor": "leo", "goal_id": FOCUS}
    assert audits and audits[0]["action"] == "goal.version_restore"


@pytest.mark.asyncio
async def test_restore_needs_a_verified_human(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)

    async def _refuse(request, act: str) -> str:
        raise HTTPException(status_code=403, detail=f"{act} is a human act")

    monkeypatch.setattr(goals_atlas_api, "_require_human", _refuse)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.restore_goal_atlas_version(FOCUS, 1, _Request())
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_a_member_cannot_restore_the_owners_goal(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readable ≠ writable on restore too — Mia may view FOCUS's history but
    not roll it forward."""
    _bind(monkeypatch, MEMBER)
    _human(monkeypatch, "mia")
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.restore_goal_atlas_version(FOCUS, 1, _Request())
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_restoring_a_missing_version_is_a_404(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)

    async def _missing(
        self, tree, principal, goal, *, version, actor, connection=None
    ):
        raise LookupError(f"graph version {version} does not exist")

    monkeypatch.setattr(_VersionStore, "restore_version", _missing)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.restore_goal_atlas_version(FOCUS, 9, _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_suggest_run_needs_a_verified_human(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)

    async def _refuse(request, act: str) -> str:
        raise HTTPException(status_code=403, detail=f"{act} is a human act")

    monkeypatch.setattr(goals_atlas_api, "_require_human", _refuse)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.run_suggestion_pass_now(_Request())
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_suggest_run_spawns_the_cli_action(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hermes_cli.web_server as web_server

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    spawned: list = []

    class _Proc:
        pid = 4242

    def _spawn(argv, name):
        spawned.append((list(argv), name))
        return _Proc()

    monkeypatch.setattr(web_server, "_spawn_hermes_action", _spawn)
    out = await goals_atlas_api.run_suggestion_pass_now(_Request())
    assert out == {"ok": True, "name": "goal-suggest", "pid": 4242}
    assert spawned == [(["goal", "suggest"], "goal-suggest")]


@pytest.mark.asyncio
async def test_suggest_run_spawn_failure_is_a_500(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hermes_cli.web_server as web_server

    _bind(monkeypatch, OWNER)
    _human(monkeypatch)

    def _boom(argv, name):
        raise OSError("venv missing")

    monkeypatch.setattr(web_server, "_spawn_hermes_action", _boom)
    with pytest.raises(HTTPException) as excinfo:
        await goals_atlas_api.run_suggestion_pass_now(_Request())
    assert excinfo.value.status_code == 500


@pytest.mark.asyncio
async def test_a_member_polls_the_pass_without_the_log_tail(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hermes_cli.web_server as web_server

    _bind(monkeypatch, MEMBER)
    asked: list = []

    async def _status(name, lines=200):
        asked.append(name)
        return {
            "name": name, "running": False, "exit_code": 0, "pid": 7,
            "lines": ["goal Secret plan: 3 suggestions"],
        }

    monkeypatch.setattr(web_server, "get_action_status", _status)
    out = await goals_atlas_api.suggestion_pass_status(_Request())
    assert out == {"name": "goal-suggest", "running": False, "exit_code": 0}
    assert asked == ["goal-suggest"]
