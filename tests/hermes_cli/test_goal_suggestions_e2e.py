"""Tests for the Goal Atlas suggestion engine (PR5).

Two layers:

* **Pure unit tests** — ``generate_suggestions`` runs on a hand-built
  ``GoalFacts`` and never touches a store, so the deterministic arms, the
  ``full`` gate and the embedding arms (over a fake ``embed_fn``) all run
  without Postgres or Docker. The needs-you mapping of a ``goal_atlas:``
  dedupe key is covered here too.
* **Docker Postgres E2E** — the writer path: table + RLS, per-goal ``S#``
  sequence, ``suggested`` correlation rows, tombstoning, in-place updates,
  the marked-goal/full-arm gate, needs-you notifications and the C2 read
  check on ``list_suggestions``.
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator, List, Optional

import asyncpg
import pytest

from hermes_cli import needs_you
from hermes_cli.access import Principal
from hermes_cli.datastore import get_store
from hermes_cli.goal_suggestions import (
    GOAL_SUGGESTIONS_TABLE,
    MATCH_COSINE,
    GoalFacts,
    GoalSuggestionStore,
    Suggestion,
    generate_suggestions,
    run_suggestion_pass,
)
from hermes_cli.goal_registry import GoalRegistryStore


# ---------------------------------------------------------------------------
# Facts builders
# ---------------------------------------------------------------------------


def _project(slug: str, **kw) -> dict:
    base = {
        "slug": slug,
        "name": slug,
        "description": "",
        "task_ids": set(),
        "output_titles": [],
        "runs": 0,
        "done": 0,
        "score_user_avg": None,
        "playbook_rev": None,
        "data_refs": [],
        "linked_goal_ids": set(),
    }
    base.update(kw)
    return base


def _child(cid: str, title: str, **kw) -> dict:
    base = {
        "id": cid,
        "title": title,
        "metric_names": [],
        "task_ids": set(),
        "task_titles": [],
        "linked_projects": set(),
    }
    base.update(kw)
    return base


def _facts(**kw) -> GoalFacts:
    base = {"goal_id": "g1", "goal_title": "Grow revenue"}
    base.update(kw)
    return GoalFacts(**base)


def _types(suggestions: List[Suggestion]) -> List[str]:
    return [s.type for s in suggestions]


# ---------------------------------------------------------------------------
# Deterministic arms (no stores, no PG)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_new_metric_fires_below_two_measurable() -> None:
    facts = _facts(metrics=[{"name": "revenue", "target": None}])
    suggestions = await generate_suggestions(facts)
    assert _types(suggestions) == ["new_metric"]
    assert suggestions[0].evidence["measurable"] == 0

    facts = _facts(
        metrics=[
            {"name": "revenue", "target": 100.0},
            {"name": "margin", "target": 0.4},
        ]
    )
    assert await generate_suggestions(facts) == []


@pytest.mark.asyncio
async def test_new_sub_goal_needs_orphans_and_no_children() -> None:
    orphans = [{"id": f"t{i}", "title": f"follow up lead {i}", "assignee": None}
               for i in range(3)]
    facts = _facts(orphan_tasks=orphans)
    suggestions = await generate_suggestions(facts)
    assert "new_sub_goal" in _types(suggestions)
    sub = next(s for s in suggestions if s.type == "new_sub_goal")
    assert sub.attach_goal_id is None  # attaches under the goal itself
    assert len(sub.evidence["task_ids"]) == 3

    # An existing child covers the grouping need.
    facts = _facts(
        orphan_tasks=orphans, children=[_child("c1", "Leads")]
    )
    assert "new_sub_goal" not in _types(await generate_suggestions(facts))

    # Two orphans are not a workstream.
    facts = _facts(orphan_tasks=orphans[:2])
    assert "new_sub_goal" not in _types(await generate_suggestions(facts))


@pytest.mark.asyncio
async def test_link_project_attaches_to_uncovered_nodes() -> None:
    child = _child("c1", "Supplier deals")
    project = _project(
        "supplier-negotiation",
        name="Supplier negotiation",
        output_titles=["Renewal terms"],
    )
    facts = _facts(
        children=[child],
        projects=[project],
        metrics=[{"name": "supplier contracts", "target": 1.0},
                 {"name": "margin", "target": 0.3}],
    )
    suggestions = await generate_suggestions(facts)
    links = [s for s in suggestions if s.type == "link_project"]
    # The child is uncovered (shared term "supplier") and the goal itself is
    # uncovered too — the project is a candidate for both attach targets.
    assert {s.attach_goal_id for s in links} == {"c1", "g1"}
    assert all(s.attach_ref == "supplier-negotiation" for s in links)
    assert all(s.evidence["shared_terms"] for s in links)


@pytest.mark.asyncio
async def test_link_project_skips_covered_children() -> None:
    child = _child("c1", "Supplier deals", linked_projects={"supplier-negotiation"})
    facts = _facts(
        children=[child],
        linked_projects={"supplier-negotiation"},
        projects=[_project("supplier-negotiation", name="Supplier negotiation")],
        metrics=[{"name": "a", "target": 1.0}, {"name": "b", "target": 1.0}],
    )
    assert not [
        s for s in await generate_suggestions(facts) if s.type == "link_project"
    ]


@pytest.mark.asyncio
async def test_adopt_input_needs_a_data_ref_and_overlap() -> None:
    facts = _facts(
        metrics=[{"name": "revenue", "target": 1.0},
                 {"name": "margin", "target": 0.3}],
        projects=[
            _project(
                "supplier-negotiation",
                name="Supplier negotiation",
                data_refs=["/data/wholesale.csv"],
            ),
            _project("unrelated-thing", name=" unrelated ", data_refs=["/x"]),
        ],
        orphan_tasks=[{"id": "t1", "title": "call supplier", "assignee": "ops"}],
    )
    suggestions = await generate_suggestions(facts)
    adopted = [s for s in suggestions if s.type == "adopt_input"]
    assert [s.attach_ref for s in adopted] == ["/data/wholesale.csv"]
    assert adopted[0].evidence["project_slug"] == "supplier-negotiation"


@pytest.mark.asyncio
async def test_bind_playbook_is_a_full_pass_arm() -> None:
    project = _project(
        "renewals",
        name="Renewals",
        playbook_rev=4,
        runs=5,
        score_user_avg=4.5,
    )
    facts = _facts(projects=[project])
    assert not [
        s
        for s in await generate_suggestions(facts, full=False)
        if s.type == "bind_playbook"
    ]
    suggestions = await generate_suggestions(facts, full=True)
    bound = [s for s in suggestions if s.type == "bind_playbook"]
    assert [s.attach_ref for s in bound] == ["renewals#rev4"]

    # A linked project is never suggested.
    project["linked_goal_ids"] = {"g1"}
    facts = _facts(projects=[project])
    assert not [
        s
        for s in await generate_suggestions(facts, full=True)
        if s.type == "bind_playbook"
    ]


@pytest.mark.asyncio
async def test_assign_agent_falls_back_to_goal_agents() -> None:
    orphans = [{"id": "t1", "title": "chase invoice", "assignee": None}]
    facts = _facts(
        orphan_tasks=orphans,
        agent_stats={"growth": {"done": 4, "runs": 5}, "ops": {"done": 1}},
    )
    suggestions = await generate_suggestions(facts, full=True)
    agents = [s for s in suggestions if s.type == "assign_agent"]
    assert [s.attach_ref for s in agents] == ["growth"]

    # All bound work assigned → nothing to route.
    facts = _facts(
        orphan_tasks=[{"id": "t1", "title": "chase", "assignee": "growth"}],
        agent_stats={"growth": {"done": 4}},
    )
    assert not [
        s for s in await generate_suggestions(facts, full=True)
        if s.type == "assign_agent"
    ]


# ---------------------------------------------------------------------------
# Embedding arms over a fake embed_fn
# ---------------------------------------------------------------------------


def _unit(i: int, dim: int = 4) -> List[float]:
    v = [0.0] * dim
    v[i % dim] = 1.0
    return v


def _fake_embed(vectors: dict):
    async def embed(texts: List[str]) -> Optional[List[List[float]]]:
        return [vectors.get(t, [0.0, 0.0, 0.0, 0.0]) for t in texts]

    return embed


@pytest.mark.asyncio
async def test_embedding_link_project_picks_the_matching_child() -> None:
    children = [
        _child("c1", "Supplier deals"),
        _child("c2", "Marketing reach"),
    ]
    project = _project("supplier-negotiation", name="Supplier negotiation")
    facts = _facts(children=children, projects=[project])

    child1_text = "Supplier deals "
    child2_text = "Marketing reach "
    proj_text = "Supplier negotiation "
    vectors = {
        child1_text: [1.0, 0.0, 0.0, 0.0],
        child2_text: [0.0, 1.0, 0.0, 0.0],
        proj_text: [0.9, 0.1, 0.0, 0.0],
    }
    suggestions = await generate_suggestions(
        facts, embed_fn=_fake_embed(vectors), full=True
    )
    embed_links = [
        s for s in suggestions
        if s.type == "link_project" and s.evidence.get("via") == "embedding"
    ]
    assert len(embed_links) == 1
    assert embed_links[0].attach_goal_id == "c1"
    assert embed_links[0].confidence > MATCH_COSINE


@pytest.mark.asyncio
async def test_embedding_new_sub_goal_clusters_uncovered_tasks() -> None:
    children = [_child("c1", "Marketing reach")]
    orphans = [
        {"id": "t1", "title": "chase invoice", "assignee": None},
        {"id": "t2", "title": "chase late invoice", "assignee": None},
        {"id": "t3", "title": "write blog post", "assignee": None},
    ]
    facts = _facts(children=children, orphan_tasks=orphans)
    vectors = {
        "chase invoice": _unit(0),
        "chase late invoice": [0.99, 0.1, 0.0, 0.0],
        "write blog post": _unit(2),
        "Marketing reach": _unit(3),
    }
    suggestions = await generate_suggestions(
        facts, embed_fn=_fake_embed(vectors), full=True
    )
    subs = [
        s for s in suggestions
        if s.type == "new_sub_goal" and s.evidence.get("via") == "embedding"
    ]
    assert len(subs) == 1
    assert set(subs[0].evidence["task_ids"]) == {"t1", "t2"}


@pytest.mark.asyncio
async def test_embedding_assign_agent_matches_capability_text() -> None:
    orphans = [{"id": "t1", "title": "chase invoice", "assignee": None}]
    facts = _facts(
        orphan_tasks=orphans,
        profiles=[
            {"name": "ops", "description": "billing and collections work"},
            {"name": "growth", "description": "sales outreach"},
        ],
    )
    vectors = {
        "ops billing and collections work": _unit(0),
        "growth sales outreach": _unit(1),
        "chase invoice": [0.95, 0.05, 0.0, 0.0],
    }
    suggestions = await generate_suggestions(
        facts, embed_fn=_fake_embed(vectors), full=True
    )
    agents = [s for s in suggestions if s.type == "assign_agent"]
    assert len(agents) == 1
    assert agents[0].attach_ref == "ops"
    assert agents[0].evidence["via"] == "embedding"


# ---------------------------------------------------------------------------
# needs-you mapping (pure)
# ---------------------------------------------------------------------------


def test_goal_atlas_notification_maps_to_a_review_entry() -> None:
    n = SimpleNamespace(
        id="ntf_x", kind="proactive_ask", owner_user_id="leo",
        visibility="shared", title="Goal idea: link supplier-negotiation",
        body="", reversible=True, status="pending",
        dedupe_key="goal_atlas:abc-123:S2",
        created_at=datetime.fromtimestamp(1, tz=timezone.utc),
        command="hermes goal atlas", context=None, snoozed_until=None,
    )
    rows = needs_you.notification_entries([n], "leo")
    assert len(rows) == 1
    item = rows[0]
    assert item["source"] == "goal_atlas"
    assert item["severity"] == "review"
    assert item["href"] == "/goals/abc-123/atlas"
    assert item["context"] == {"goal_id": "abc-123", "sid": "S2"}


def test_suggestion_dedupe_key_is_stable() -> None:
    a = Suggestion(type="link_project", title="t", attach_goal_id="c1",
                   attach_ref="slug")
    b = Suggestion(type="link_project", title="other", attach_goal_id="c1",
                   attach_ref="slug")
    c = Suggestion(type="link_project", title="t", attach_goal_id="c2",
                   attach_ref="slug")
    assert a.dedupe_key == b.dedupe_key
    assert a.dedupe_key != c.dedupe_key


# ---------------------------------------------------------------------------
# Docker Postgres E2E
# ---------------------------------------------------------------------------


async def _probe_postgres(dsn: str) -> None:
    connection = await asyncpg.connect(dsn, ssl=False)
    await connection.close()


@pytest.fixture(scope="module")
def postgres_dsn() -> Iterator[str]:
    if shutil.which("docker") is None:
        pytest.skip("Docker is required for the Postgres E2E test")
    daemon = subprocess.run(
        ["docker", "info"], check=False, capture_output=True, text=True
    )
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable for the Postgres E2E test")

    image = (
        "postgres@sha256:"
        "742f40ea20b9ff2ff31db5458d127452988a2164df9e17441e191f3b72252193"
    )
    subprocess.run(["docker", "pull", image], check=True, capture_output=True)
    container = f"hermes-sugg-{uuid.uuid4().hex[:12]}"
    subprocess.run(
        [
            "docker", "run", "--detach", "--rm", "--name", container,
            "--env", "POSTGRES_PASSWORD=hermes-test",
            "--env", "POSTGRES_DB=hermes_test",
            "--publish", "127.0.0.1::5432",
            image,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        port_result = subprocess.run(
            ["docker", "port", container, "5432/tcp"],
            check=True,
            capture_output=True,
            text=True,
        )
        port = port_result.stdout.strip().rsplit(":", 1)[1]
        dsn = f"postgresql://postgres:hermes-test@127.0.0.1:{port}/hermes_test"
        for _ in range(60):
            try:
                asyncio.run(_probe_postgres(dsn))
                break
            except (OSError, asyncpg.PostgresError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("Throwaway Postgres did not become ready")
        yield dsn
    finally:
        subprocess.run(
            ["docker", "rm", "--force", container],
            check=False,
            capture_output=True,
        )


@pytest.fixture()
def local_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "kanban_root"
    home = tmp_path / "hermes_home"
    (root / "kanban" / "boards" / "field").mkdir(parents=True)
    home.mkdir(parents=True)
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(root))
    monkeypatch.setenv("HERMES_HOME", str(home))
    return root


def _seed_projects_db() -> sqlite3.Connection:
    """Two projects: ``supplier-negotiation`` (unlinked, proven playbook +
    a data ref) and ``renewals`` (linked to the goal, the mark carrier)."""
    from hermes_cli import projects_db

    conn = projects_db.connect()
    conn.execute(
        "INSERT INTO projects (id, slug, name, description, board_slug, "
        "created_at) VALUES ('p1', 'supplier-negotiation', "
        "'Supplier Negotiation', 'Supplier terms and deals', 'field', 1)"
    )
    conn.execute(
        "INSERT INTO projects (id, slug, name, board_slug, created_at) "
        "VALUES ('p2', 'renewals', 'Renewals', 'field', 1)"
    )
    conn.execute(
        "INSERT INTO project_playbook (project_id, rev, active, created_at) "
        "VALUES ('p1', 2, 1, 1)"
    )
    for run_id, run_no, score in (
        ("r1", 1, 5), ("r2", 2, 5), ("r3", 3, 4),
    ):
        conn.execute(
            "INSERT INTO project_runs (id, project_id, run_no, trigger, "
            "profile, playbook_rev, status, started_at, ended_at, "
            f"score_user) VALUES ('{run_id}', 'p1', {run_no}, 'manual', "
            f"'growth', 2, 'done', 1, 10, {score})"
        )
    conn.execute(
        "INSERT INTO project_links (project_id, kind, profile, ref, label, "
        "added_at) VALUES ('p1', 'file', 'growth', '/data/wholesale.csv', "
        "'wholesale buyers', 1)"
    )
    return conn


@pytest.fixture()
def app_store(postgres_dsn: str):
    async def _reset() -> None:
        conn = await asyncpg.connect(postgres_dsn, ssl=False)
        try:
            await conn.execute("DROP SCHEMA IF EXISTS app_dev CASCADE")
        finally:
            await conn.close()

    asyncio.run(_reset())
    config = {"datastore": {"supabase_app": {"dsn": postgres_dsn}}}
    return get_store("supabase-app", "dev", config=config)


@pytest.mark.asyncio
async def test_pass_writes_suggestions_edges_and_needs_you(
    app_store, local_stores: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import projects_db
    from hermes_cli import goal_suggestions as gs

    pconn = _seed_projects_db()
    monkeypatch.setattr(gs, "make_embed_fn", lambda: None)

    registry = GoalRegistryStore(app_store)
    await registry.initialize()
    suggestions = GoalSuggestionStore(app_store)
    await suggestions.initialize()

    owner = Principal(user_id="root", display="root", role="owner")
    # tier="participant": an operational child may not hang beneath an
    # operational parent (the parent must outlive its child).
    goal = await registry.create_goal(
        owner, "Grow revenue", visibility="shared", tier="participant"
    )
    # An unmeasured metric that names the supplier work gives the term-overlap
    # arms something to match (and keeps the new_metric arm firing).
    from hermes_cli.goals import GoalMetric

    await registry.add_metric(
        owner, goal.id, GoalMetric(name="supplier deals", target=None)
    )
    child = await registry.create_goal(
        owner, "Supplier deals", visibility="shared",
        parent_goal_id=goal.id,
    )
    # The mark carrier: renewals is linked to the goal, so marking it makes
    # this goal a "marked" goal for the full generator set.
    pconn.execute(
        "INSERT INTO project_links (project_id, kind, profile, ref, added_at) "
        f"VALUES ('p2', 'goal', 'growth', '{goal.id}', 1)"
    )
    pconn.commit()

    goals = await registry.list_goals(owner, status="active")

    # Light pass only (nothing marked): deterministic arms, no bind_playbook.
    n = await run_suggestion_pass(app_store, goals, marked=set(), deliver=True)
    parent_rows = await suggestions.list_suggestions(owner, goal.id)
    types = {r["type"] for r in parent_rows}
    assert "new_metric" in types
    assert "link_project" in types
    assert "adopt_input" in types
    assert "bind_playbook" not in types
    assert n == len(parent_rows) + len(
        await suggestions.list_suggestions(owner, child.id)
    )

    # The link_project suggestions attach to the uncovered child and to the
    # goal itself; the child-attached one lands a ``suggested`` project edge
    # on the child.
    links = [r for r in parent_rows if r["type"] == "link_project"]
    assert {r["attach_goal_id"] for r in links} == {child.id, goal.id}
    assert all(r["attach_ref"] == "supplier-negotiation" for r in links)
    assert all(r["status"] == "suggested" for r in links)
    link = next(r for r in links if r["attach_goal_id"] == child.id)
    conn = await app_store.connect()
    try:
        edges = await conn.fetch(
            "SELECT kind, ref, edge_source FROM goal_correlations "
            "WHERE goal_id = $1",
            child.id,
        )
        assert [
            (e["kind"], e["ref"], e["edge_source"]) for e in edges
        ] == [("project", "supplier-negotiation", "suggested")]

        # Needs-you: one pending notification per created suggestion.
        notifs = await conn.fetch(
            "SELECT dedupe_key, kind FROM notifications "
            "WHERE dedupe_key LIKE 'goal_atlas:%'"
        )
        assert {n_["dedupe_key"].split(":")[1] for n_ in notifs} >= {goal.id}
        assert all(n_["kind"] == "proactive_ask" for n_ in notifs)
    finally:
        await conn.close()

    # Marked pass: full arms join in — the proven playbook binds.
    projects_db.mark_correlation_dirty(pconn, "p2")
    n2 = await run_suggestion_pass(app_store, goals, deliver=True)
    rows2 = await suggestions.list_suggestions(owner, goal.id)
    bound = [r for r in rows2 if r["type"] == "bind_playbook"]
    assert [r["attach_ref"] for r in bound] == ["supplier-negotiation#rev2"]
    # Earlier rows were updated in place, not duplicated.
    first_sids = [r["sid"] for r in rows2 if r["type"] != "bind_playbook"]
    assert sorted(first_sids) == [r["sid"] for r in parent_rows]

    # Suggested edge for the playbook too.
    conn = await app_store.connect()
    try:
        pb = await conn.fetchrow(
            "SELECT ref, edge_source FROM goal_correlations "
            "WHERE goal_id = $1 AND kind = 'playbook'",
            goal.id,
        )
        assert (pb["ref"], pb["edge_source"]) == (
            "supplier-negotiation#rev2", "suggested",
        )
    finally:
        await conn.close()

    # Tombstone: decline the link suggestion; it is never re-created.
    conn = await app_store.connect()
    try:
        await conn.execute(
            f"UPDATE {GOAL_SUGGESTIONS_TABLE} SET status = 'declined', "
            "resolved_at = NOW(), resolved_by = 'root' "
            "WHERE goal_id = $1 AND sid = $2",
            goal.id,
            link["sid"],
        )
    finally:
        await conn.close()
    projects_db.mark_correlation_dirty(pconn, "p2")
    n3 = await run_suggestion_pass(app_store, goals, deliver=True)
    rows3 = await suggestions.list_suggestions(owner, goal.id)
    declined = [r for r in rows3 if r["sid"] == link["sid"]]
    assert declined[0]["status"] == "declined"
    assert not [
        r for r in rows3
        if r["type"] == "link_project" and r["status"] == "suggested"
        and r["attach_goal_id"] == child.id
    ]
    pconn.close()


@pytest.mark.asyncio
async def test_activation_runs_the_mechanism_and_flips_the_edge(
    app_store, local_stores: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR6: activating a real row writes the real link, flips the suggested
    correlation edge to observed, and leaves a decline tombstone."""
    from types import SimpleNamespace

    from hermes_cli import goal_activations
    from hermes_cli import goal_suggestions as gs

    pconn = _seed_projects_db()
    monkeypatch.setattr(gs, "make_embed_fn", lambda: None)

    registry = GoalRegistryStore(app_store)
    await registry.initialize()
    suggestions = GoalSuggestionStore(app_store)
    await suggestions.initialize()

    owner = Principal(user_id="root", display="root", role="owner")
    goal = await registry.create_goal(
        owner, "Grow revenue", visibility="shared", tier="participant"
    )
    from hermes_cli.goals import GoalMetric

    await registry.add_metric(
        owner, goal.id, GoalMetric(name="supplier deals", target=None)
    )
    await run_suggestion_pass(app_store, [goal], marked=set(), deliver=False)
    rows = await suggestions.list_suggestions(owner, goal.id)
    link = next(r for r in rows if r["type"] == "link_project")
    adopt = next(r for r in rows if r["type"] == "adopt_input")

    conn = await app_store.connect()
    try:
        # Activate the link: a real project_links row lands and the
        # suggested project edge flips to observed.
        result = await goal_activations.activate(
            SimpleNamespace(registry=registry), owner,
            goal=goal, row=link, subject="root", conn=conn, pconn=pconn,
        )
        assert result["status"] == "active"
        stored = await conn.fetchrow(
            f"SELECT status, resolved_by FROM {GOAL_SUGGESTIONS_TABLE} "
            "WHERE goal_id = $1 AND sid = $2",
            goal.id, link["sid"],
        )
        assert stored["status"] == "active" and stored["resolved_by"] == "root"
        edge = await conn.fetchrow(
            "SELECT edge_source FROM goal_correlations "
            "WHERE goal_id = $1 AND kind = 'project' AND ref = $2",
            goal.id, link["attach_ref"],
        )
        assert edge["edge_source"] == "observed"
        link_row = pconn.execute(
            "SELECT kind, ref, added_by FROM project_links "
            "WHERE project_id = 'p1' AND kind = 'goal'"
        ).fetchone()
        assert link_row["ref"] == goal.id and link_row["added_by"] == "root"

        # Decline the input adoption: tombstone + the suggested data edge
        # is gone.
        result = await goal_activations.decline(
            SimpleNamespace(registry=registry), owner,
            goal=goal, row=adopt, subject="root", conn=conn,
        )
        assert result["status"] == "declined"
        edge = await conn.fetchrow(
            "SELECT edge_source FROM goal_correlations "
            "WHERE goal_id = $1 AND kind = 'data' AND ref = $2",
            goal.id, adopt["attach_ref"],
        )
        assert edge is None

        # And a declined row cannot be re-activated (fresh row — the route
        # always re-reads before deciding).
        adopt["status"] = (
            await conn.fetchval(
                f"SELECT status FROM {GOAL_SUGGESTIONS_TABLE} "
                "WHERE goal_id = $1 AND sid = $2",
                goal.id, adopt["sid"],
            )
        )
        with pytest.raises(goal_activations.SuggestionConflictError):
            await goal_activations.activate(
                SimpleNamespace(registry=registry), owner,
                goal=goal, row=adopt, subject="root", conn=conn, pconn=pconn,
            )
    finally:
        await conn.close()
        pconn.close()


@pytest.mark.asyncio
async def test_list_suggestions_respects_c2(
    app_store, local_stores: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli import goal_suggestions as gs

    _seed_projects_db()
    monkeypatch.setattr(gs, "make_embed_fn", lambda: None)

    registry = GoalRegistryStore(app_store)
    await registry.initialize()
    suggestions = GoalSuggestionStore(app_store)
    await suggestions.initialize()

    alice = Principal(user_id="alice", display="alice", role="member")
    bob = Principal(user_id="bob", display="bob", role="member")
    goal = await registry.create_goal(alice, "Secret plan")  # private:alice

    n = await run_suggestion_pass(app_store, [goal], deliver=False)
    rows = await suggestions.list_suggestions(alice, goal.id)
    assert n == len(rows) > 0
    assert await suggestions.list_suggestions(bob, goal.id) == []


@pytest.mark.asyncio
async def test_every_activation_appends_a_graph_version(
    app_store, local_stores: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR7 e2e: a real activate appends v1 (post-activation snapshot, owner
    copied, RLS applied); a second append diffs; restore copies v1 forward
    as v3 without touching history or the live edges."""
    from hermes_cli import goal_activations
    from hermes_cli import goal_suggestions as gs
    from hermes_cli.goal_graph_versions import (
        GOAL_GRAPH_VERSIONS_TABLE,
        GoalGraphVersionStore,
    )

    pconn = _seed_projects_db()
    monkeypatch.setattr(gs, "make_embed_fn", lambda: None)

    registry = GoalRegistryStore(app_store)
    await registry.initialize()
    suggestions = GoalSuggestionStore(app_store)
    await suggestions.initialize()
    versions = GoalGraphVersionStore(app_store)
    await versions.initialize()

    owner = Principal(user_id="root", display="root", role="owner")
    goal = await registry.create_goal(
        owner, "Grow revenue", visibility="shared", tier="participant"
    )
    tree = SimpleNamespace(registry=registry)
    await run_suggestion_pass(app_store, [goal], marked=set(), deliver=False)
    rows = await suggestions.list_suggestions(owner, goal.id)
    link = next(r for r in rows if r["type"] == "link_project")

    conn = await app_store.connect()
    try:
        result = await goal_activations.activate(
            tree, owner, goal=goal, row=link, subject="root",
            conn=conn, pconn=pconn,
        )
        assert result["detail"]["version"] == 1

        v1 = await versions.get_version(owner, goal.id, 1, connection=conn)
        assert v1 is not None
        assert v1["actor"] == "root" and v1["scope"] == f"goal:{goal.id}"
        # The snapshot is post-activation: the flipped edge reads observed.
        projects = v1["snapshot"]["edges"]["projects"]
        assert [(e["ref"], e["edge_source"]) for e in projects] == [
            (link["attach_ref"], "observed")
        ]
        assert v1["snapshot"]["goal"]["id"] == goal.id
        # The first version diffs against the empty graph — every edge added.
        assert {e["ref"] for e in v1["delta"]["added"]} >= {link["attach_ref"]}
        # owner/visibility copied from the goal — the RLS policy's C2 mirror.
        stored = await conn.fetchrow(
            f"SELECT owner_user_id, visibility FROM {GOAL_GRAPH_VERSIONS_TABLE}"
            " WHERE goal_id = $1 AND version = 1",
            goal.id,
        )
        assert stored["owner_user_id"] == "root"
        assert stored["visibility"] == "shared"

        # A second append — say a refresh picked up a skill edge — diffs
        # against v1 rather than re-snapshotting blind.
        await conn.execute(
            "INSERT INTO goal_correlations "
            "(goal_id, kind, ref, edge_source, owner_user_id, visibility, "
            " run_count) VALUES ($1, 'skill', 'negotiation-scripts', "
            "'observed', 'root', 'shared', 2)",
            goal.id,
        )
        r2 = await versions.record_version(
            tree, owner, goal, actor="root", connection=conn
        )
        assert r2["version"] == 2
        assert r2["delta"]["added"] == [
            {"kind": "skill", "ref": "negotiation-scripts"}
        ]

        rail = await versions.list_versions(owner, goal.id, connection=conn)
        assert [r["version"] for r in rail] == [2, 1]
        assert rail[0]["current"] is True and rail[0]["added"] == 1

        # Restore v1: a new row carrying v1's snapshot — history append-only,
        # live correlations untouched.
        r3 = await versions.restore_version(
            tree, owner, goal, version=1, actor="root", connection=conn
        )
        assert r3["version"] == 3 and r3["restored_from"] == 1
        v3 = await versions.get_version(owner, goal.id, 3, connection=conn)
        assert v3["snapshot"] == v1["snapshot"]
        assert v3["delta"]["restored_from"] == 1
        count = await conn.fetchval(
            f"SELECT COUNT(*) FROM {GOAL_GRAPH_VERSIONS_TABLE}"
            " WHERE goal_id = $1",
            goal.id,
        )
        assert count == 3
        live_skill = await conn.fetchval(
            "SELECT COUNT(*) FROM goal_correlations "
            "WHERE goal_id = $1 AND kind = 'skill'",
            goal.id,
        )
        assert live_skill == 1  # the restore wrote no edge
    finally:
        await conn.close()
        pconn.close()
