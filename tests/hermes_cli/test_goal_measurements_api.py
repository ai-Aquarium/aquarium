"""The goal measurements API — metric CRUD, rollup weights, suggest.

Store-backed pieces are faked the same way ``test_goals_atlas_api`` fakes
them: a ``_Registry``/``_Tree``/``_Conn`` stand-in records what the route
asked for, ``_resolve_principal`` is bound to canned principals, and
``_require_human``/``_record_write`` are replaced with stubs. The fake
``_Conn`` additionally answers the two real SQL shapes the routes issue
through ``GtsCentre`` — the ``goals`` node select and the
``evaluation_methods`` upsert/select — so the weight PUT exercises the real
``set_evaluation_method`` merge + owner gate rather than a stub.
"""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace
from typing import Optional

import pytest
from fastapi import HTTPException

from hermes_cli import goal_measurements_api
from hermes_cli.access import Principal, SHARED
from hermes_cli.goal_registry import GoalRecord
from hermes_cli.goal_tree import GoalTreeError
from hermes_cli.goals import GoalMetric

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER = Principal(user_id="mia", display="Mia", role="member")  # type: ignore[arg-type]

ROOT = "11111111-1111-1111-1111-111111111111"
FOCUS = "22222222-2222-2222-2222-222222222222"
SIBLING = "33333333-3333-3333-3333-333333333333"
CHILD = "44444444-4444-4444-4444-444444444444"
CHILD2 = "55555555-5555-5555-5555-555555555555"


class _Request:
    def __init__(self, *, body: Optional[dict] = None, as_user: str = "") -> None:
        self.query_params: dict[str, str] = {}
        if as_user:
            self.query_params["as"] = as_user
        self.headers: dict[str, str] = {}
        self._body = body

    async def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


def _goal(
    goal_id: str,
    title: str,
    *,
    parent: Optional[str] = None,
    tier: str = "operational",
    priority: str = "medium",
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
        priority=priority,
        status="active",
        created_at=None,
        updated_at=None,
        deadline=None,
        parent_goal_id=parent,
        tier=tier,
        primary_metric=primary_metric,
    )


def _goal_node_row(goal: GoalRecord) -> dict:
    """The ``_GOAL_COLUMNS`` shape ``GtsCentre._row_to_goal_node`` reads."""
    return {
        "id": goal.id,
        "owner_user_id": goal.owner_user_id,
        "visibility": goal.visibility,
        "title": goal.title,
        "priority": goal.priority,
        "status": goal.status,
        "level": "top" if goal.parent_goal_id is None else "leaf",
        "parent_goal_id": goal.parent_goal_id,
        "score": None,
        "evaluation_method_ref": None,
        "assignee_user_id": None,
    }


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Conn:
    """Answers the SQL the routes (and ``GtsCentre``) issue against the fake
    registry's in-memory data."""

    def __init__(self, registry: "_Registry") -> None:
        self._registry = registry

    async def close(self) -> None:
        pass

    def transaction(self):
        return _Transaction()

    async def fetchval(self, sql, *args):
        return None

    async def fetch(self, sql, *args):
        # SELECT id, score FROM goals WHERE id = ANY($1::uuid[])
        if "FROM goals" in sql and "ANY" in sql:
            return [
                {"id": gid, "score": self._registry._scores.get(gid)}
                for gid in (str(i) for i in args[0])
                if gid in self._registry._goals
            ]
        return []

    async def fetchrow(self, sql, *args):
        statement = sql.lstrip().upper()
        if "evaluation_methods" in sql:
            if statement.startswith("INSERT"):
                # UPSERT ... (target_kind, target_id, method_json, set_by)
                self._registry._methods[str(args[1])] = json.loads(args[2])
                return {
                    "id": "m1",
                    "target_kind": str(args[0]),
                    "target_id": str(args[1]),
                    "method_json": self._registry._methods[str(args[1])],
                    "set_by_user_id": str(args[3]),
                    "locked": True,
                }
            method = self._registry._methods.get(str(args[1]))
            if method is None:
                return None
            return {
                "id": "m1",
                "target_kind": "goal",
                "target_id": str(args[1]),
                "method_json": method,
                "set_by_user_id": "leo",
                "locked": True,
            }
        if "FROM goals" in sql:
            goal = self._registry._goals.get(str(args[0]))
            return _goal_node_row(goal) if goal is not None else None
        return None

    async def execute(self, sql, *args):
        self._registry._executed.append((sql, args))


class _Registry:
    """A C2-faithful registry stand-in — reads return only what the
    principal may see, so the route's own behaviour is what is exercised."""

    def __init__(self, goals, metrics=None) -> None:
        self._store = SimpleNamespace(dsn="postgresql://stub", mode="prod")
        self._goals = {goal.id: goal for goal in goals}
        self._metrics = metrics or {}
        self._methods: dict[str, dict] = {}  # evaluation_methods by goal_id
        self._scores: dict[str, Optional[float]] = {}  # persisted goals.score
        self._executed: list = []
        self.value_calls: list = []

    async def _connect(self):
        return _Conn(self)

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

    async def add_metric(self, principal, goal_id, metric, *, connection=None):
        if await self.get_goal(principal, goal_id, connection=connection) is None:
            raise PermissionError(f"Goal {goal_id} not readable")
        rows = [m for m in self._metrics.get(goal_id, []) if m.name != metric.name]
        rows.append(metric)
        self._metrics[goal_id] = rows
        return metric

    async def set_metric_value(
        self, principal, goal_id, name, current, *, note="", connection=None
    ):
        self.value_calls.append((goal_id, name, float(current), note))
        metric = next(
            (m for m in self._metrics.get(goal_id, []) if m.name == name), None
        )
        if metric is None:
            raise KeyError(f"Metric {name!r} not found on goal {goal_id}")
        metric.current = float(current)
        return metric

    async def remove_metric(self, principal, goal_id, name, *, connection=None):
        rows = self._metrics.get(goal_id, [])
        metric = next((m for m in rows if m.name == name), None)
        if metric is None:
            raise KeyError(f"Metric {name!r} not found on goal {goal_id}")
        rows.remove(metric)
        goal = self._goals[goal_id]
        if goal.primary_metric == name:
            self._goals[goal_id] = dataclasses.replace(goal, primary_metric=None)


class _Tree:
    def __init__(self, registry: _Registry) -> None:
        self.registry = registry

    async def children(self, principal, goal_id, *, connection=None):
        goals = await self.registry.list_goals(principal, connection=connection)
        return [goal for goal in goals if goal.parent_goal_id == goal_id]

    async def set_primary_metric(
        self, principal, goal_id, metric_name, *, connection=None
    ):
        names = {
            m.name
            for m in await self.registry.list_metrics(
                principal, goal_id, connection=connection
            )
        }
        if metric_name is not None and metric_name not in names:
            raise GoalTreeError(
                f"Goal {goal_id} has no metric named {metric_name!r}"
            )
        goal = self.registry._goals[goal_id]
        self.registry._goals[goal_id] = dataclasses.replace(
            goal, primary_metric=metric_name
        )
        return self.registry._goals[goal_id]


async def _ready_true(_tree) -> bool:
    return True


@pytest.fixture()
def wired(monkeypatch: pytest.MonkeyPatch, tmp_path) -> _Tree:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    goals = [
        _goal(ROOT, "Revenue", tier="entity", priority="high"),
        _goal(
            FOCUS, "Sourcing cost", parent=ROOT, tier="profile",
            priority="high", primary_metric="margin",
        ),
        _goal(SIBLING, "Retention", parent=ROOT, tier="profile", priority="low"),
        _goal(CHILD, "Payment terms", parent=FOCUS, tier="participant", priority="high"),
        _goal(CHILD2, "Lead time", parent=FOCUS, tier="participant", priority="low"),
    ]
    metrics = {
        FOCUS: [
            GoalMetric(name="margin", target=100.0, current=58.0, unit="%"),
            GoalMetric(name="untracked", target=None, current=0.0),
        ],
        CHILD: [GoalMetric(name="days", target=30.0, current=30.0)],
        CHILD2: [GoalMetric(name="days", target=10.0, current=4.0)],
    }
    tree = _Tree(_Registry(goals, metrics))
    tree.registry._scores = {CHILD: 100.0, CHILD2: 40.0}
    monkeypatch.setattr(goal_measurements_api, "_tree", lambda: tree)
    monkeypatch.setattr(goal_measurements_api, "_ready", _ready_true)
    return tree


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


def _human(monkeypatch: pytest.MonkeyPatch, subject: str = "leo") -> None:
    """Stand in for a verified interactive session."""

    async def _gate(request, act: str) -> str:
        return subject

    monkeypatch.setattr(goal_measurements_api, "_require_human", _gate)


def _refuse_human(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _gate(request, act: str) -> str:
        raise HTTPException(status_code=403, detail=f"{act} is a human act")

    monkeypatch.setattr(goal_measurements_api, "_require_human", _gate)


def _capture_audit(monkeypatch: pytest.MonkeyPatch) -> list:
    calls: list = []

    async def _record(principal, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(goal_measurements_api, "_record_write", _record)
    return calls


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_measurements_shape(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    wired.registry._methods[FOCUS] = {"weights": {"margin": 100.0}}
    payload = await goal_measurements_api.get_goal_measurements(FOCUS, _Request())

    metrics = {m["name"]: m for m in payload["metrics"]}
    assert metrics["margin"]["primary"] is True
    assert metrics["margin"]["target"] == 100.0
    assert metrics["untracked"]["primary"] is False

    method = payload["method"]
    assert method["has_method"] is True
    assert method["measurable"] is True
    assert method["weights"] == {"margin": 100.0}
    assert method["child_weights"] == {}

    children = {c["id"]: c for c in payload["children"]}
    assert set(children) == {CHILD, CHILD2}
    # No stored child_weights → priority fallback, normalised to 100.
    assert children[CHILD]["weight"] == pytest.approx(80.0)
    assert children[CHILD]["weight_source"] == "priority"
    assert children[CHILD]["score"] == 100.0
    assert children[CHILD2]["weight"] == pytest.approx(20.0)
    assert children[CHILD2]["score"] == 40.0


@pytest.mark.asyncio
async def test_get_measurements_without_a_method(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await goal_measurements_api.get_goal_measurements(FOCUS, _Request())
    method = payload["method"]
    assert method["has_method"] is False
    assert method["measurable"] is True  # legacy default
    assert method["weights"] == {} and method["child_weights"] == {}


@pytest.mark.asyncio
async def test_an_invisible_goal_is_a_404_on_reads_and_writes(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    private = _goal(
        "66666666-6666-6666-6666-666666666666",
        "Mine",
        owner="leo",
        visibility="private:leo",
    )
    wired.registry._goals[private.id] = private
    _bind(monkeypatch, MEMBER)
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.get_goal_measurements(private.id, _Request())
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.suggest_goal_measurements(
            private.id, _Request()
        )
    assert excinfo.value.status_code == 404

    _human(monkeypatch, "mia")
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.put_goal_measurements(
            private.id, _Request(body={"weights": {"a": 1}})
        )
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------------
# PUT — weights merge into the user-owned evaluation method
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_put_normalises_to_100_and_preserves_other_method_keys(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _capture_audit(monkeypatch)
    wired.registry._methods[FOCUS] = {
        "measurable": True,
        "observation": {"source": "internal", "prompt": "watch the ledger"},
        "scoring": {"prompt": "score = margin pct"},
        "state_scores": {"lead": 10},
        "weights": {"margin": 100.0},
    }
    payload = await goal_measurements_api.put_goal_measurements(
        FOCUS,
        _Request(body={
            "weights": {"margin": 3.0, "untracked": 1.0},
            "child_weights": {CHILD: 1.0, CHILD2: 1.0},
        }),
    )
    stored = wired.registry._methods[FOCUS]
    # Every pre-existing key survives the merge; only the weight maps change.
    assert stored["measurable"] is True
    assert stored["observation"]["prompt"] == "watch the ledger"
    assert stored["scoring"]["prompt"] == "score = margin pct"
    assert stored["state_scores"] == {"lead": 10}
    assert stored["weights"] == {"margin": 75.0, "untracked": 25.0}
    assert stored["child_weights"] == {CHILD: 50.0, CHILD2: 50.0}
    assert sum(stored["weights"].values()) == pytest.approx(100.0)
    assert sum(stored["child_weights"].values()) == pytest.approx(100.0)

    method = payload["method"]
    assert method["has_method"] is True
    assert method["weights"]["margin"] == pytest.approx(75.0)
    assert method["child_weights"][CHILD] == pytest.approx(50.0)

    assert audits and audits[0]["action"] == "goal.measurements_update"
    assert audits[0]["subject"] == "leo"


@pytest.mark.asyncio
async def test_put_on_a_goal_with_no_method_creates_a_legacy_one(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No method row → merge produces a bare weights map (no ``measurable``
    key → the legacy shape, which passes validation untouched)."""
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    await goal_measurements_api.put_goal_measurements(
        FOCUS, _Request(body={"weights": {"margin": 2.0, "untracked": 2.0}})
    )
    stored = wired.registry._methods[FOCUS]
    assert stored == {"weights": {"margin": 50.0, "untracked": 50.0}}


@pytest.mark.asyncio
async def test_put_rejects_unknown_metric_and_child(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.put_goal_measurements(
            FOCUS, _Request(body={"weights": {"margin": 1, "nope": 1}})
        )
    assert excinfo.value.status_code == 400
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.put_goal_measurements(
            # SIBLING exists but hangs off ROOT, not FOCUS.
            FOCUS, _Request(body={"child_weights": {CHILD: 1, SIBLING: 1}})
        )
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_put_rejects_invalid_weight_values(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    for body in (
        {"weights": {}},
        {"weights": {"margin": -1}},
        {"weights": {"margin": "heavy"}},
        {"weights": {"margin": 0, "untracked": 0}},
        {"child_weights": {CHILD: 0, CHILD2: 0}},
        {},
        {"weights": None},
    ):
        with pytest.raises(HTTPException) as excinfo:
            await goal_measurements_api.put_goal_measurements(
                FOCUS, _Request(body=body)
            )
        assert excinfo.value.status_code == 400, body


@pytest.mark.asyncio
async def test_writes_need_a_verified_human(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _refuse_human(monkeypatch)
    for call in (
        goal_measurements_api.put_goal_measurements(
            FOCUS, _Request(body={"weights": {"margin": 1}})
        ),
        goal_measurements_api.add_goal_metric(
            FOCUS, _Request(body={"name": "x"})
        ),
        goal_measurements_api.update_goal_metric(
            FOCUS, "margin", _Request(body={"current": 1})
        ),
        goal_measurements_api.delete_goal_metric(FOCUS, "margin", _Request()),
        goal_measurements_api.set_goal_primary_metric(
            FOCUS, "margin", _Request()
        ),
    ):
        with pytest.raises(HTTPException) as excinfo:
            await call
        assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_a_member_cannot_write_the_owners_shared_goal(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readable ≠ writable — the suggestion/goal-management write rule."""
    _bind(monkeypatch, MEMBER)
    _human(monkeypatch, "mia")
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.put_goal_measurements(
            FOCUS, _Request(body={"weights": {"margin": 1}})
        )
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.add_goal_metric(
            FOCUS, _Request(body={"name": "x"})
        )
    assert excinfo.value.status_code == 403


# ---------------------------------------------------------------------------
# Metric CRUD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_metric_upserts_and_audits(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _capture_audit(monkeypatch)
    payload = await goal_measurements_api.add_goal_metric(
        FOCUS,
        _Request(body={
            "name": "defects",
            "target": 0,
            "current": 3,
            "unit": "count",
            "direction": "at_most",
            "cadence": "1d",
            "source_query": "qa.open_defects",
        }),
    )
    metric = payload["metric"]
    assert metric["name"] == "defects"
    assert metric["direction"] == "at_most"
    assert metric["primary"] is False
    names = {m.name for m in wired.registry._metrics[FOCUS]}
    assert "defects" in names
    assert audits and audits[0]["action"] == "goal.metric_add"


@pytest.mark.asyncio
async def test_add_metric_requires_a_name_and_a_known_direction(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.add_goal_metric(FOCUS, _Request(body={}))
    assert excinfo.value.status_code == 400
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.add_goal_metric(
            FOCUS, _Request(body={"name": "x", "direction": "sideways"})
        )
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_patch_current_goes_through_set_metric_value(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    payload = await goal_measurements_api.update_goal_metric(
        FOCUS, "margin", _Request(body={"current": 80, "note": "q3 close"})
    )
    assert payload["metric"]["current"] == 80.0
    # current rode the progress-note path, not the plain upsert.
    assert wired.registry.value_calls == [(FOCUS, "margin", 80.0, "q3 close")]

    payload = await goal_measurements_api.update_goal_metric(
        FOCUS, "margin", _Request(body={"unit": "bps", "target": 200})
    )
    assert payload["metric"]["unit"] == "bps"
    assert payload["metric"]["target"] == 200.0
    assert payload["metric"]["current"] == 80.0  # untouched
    assert len(wired.registry.value_calls) == 1  # no progress row for fields


@pytest.mark.asyncio
async def test_patch_unknown_metric_is_a_404(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.update_goal_metric(
            FOCUS, "nope", _Request(body={"current": 1})
        )
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_metric_clears_primary_metric(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    audits = _capture_audit(monkeypatch)
    assert wired.registry._goals[FOCUS].primary_metric == "margin"
    payload = await goal_measurements_api.delete_goal_metric(
        FOCUS, "margin", _Request()
    )
    assert payload == {"deleted": "margin"}
    assert "margin" not in {m.name for m in wired.registry._metrics[FOCUS]}
    assert wired.registry._goals[FOCUS].primary_metric is None
    assert audits and audits[0]["action"] == "goal.metric_delete"

    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.delete_goal_metric(FOCUS, "margin", _Request())
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_primary_metric_endpoint(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    _human(monkeypatch)
    payload = await goal_measurements_api.set_goal_primary_metric(
        FOCUS, "untracked", _Request()
    )
    assert payload == {"primary": "untracked"}
    assert wired.registry._goals[FOCUS].primary_metric == "untracked"

    with pytest.raises(HTTPException) as excinfo:
        await goal_measurements_api.set_goal_primary_metric(
            FOCUS, "nope", _Request()
        )
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------------
# Suggest — deterministic agent defaults
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suggest_splits_measurable_metrics_evenly(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await goal_measurements_api.suggest_goal_measurements(
        FOCUS, _Request()
    )
    # Only "margin" is measurable → it gets the whole 100.
    assert payload["weights"] == {"margin": 100.0}
    # priority_weight: high=4, low=1 → 80/20.
    assert payload["child_weights"] == {CHILD: 80.0, CHILD2: 20.0}
    assert sum(payload["child_weights"].values()) == pytest.approx(100.0)


@pytest.mark.asyncio
async def test_suggest_three_way_split_lets_the_last_absorb_rounding(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    wired.registry._metrics[FOCUS] = [
        GoalMetric(name="a", target=1.0),
        GoalMetric(name="b", target=1.0),
        GoalMetric(name="c", target=1.0),
    ]
    payload = await goal_measurements_api.suggest_goal_measurements(
        FOCUS, _Request()
    )
    assert payload["weights"] == {"a": 33.3, "b": 33.3, "c": 33.4}
    assert sum(payload["weights"].values()) == pytest.approx(100.0)


@pytest.mark.asyncio
async def test_suggest_with_nothing_measurable_is_empty(
    wired: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(monkeypatch, OWNER)
    wired.registry._metrics[FOCUS] = [GoalMetric(name="a", target=None)]
    payload = await goal_measurements_api.suggest_goal_measurements(
        SIBLING, _Request()
    )
    # SIBLING has no metrics and no children.
    assert payload == {"weights": {}, "child_weights": {}}
