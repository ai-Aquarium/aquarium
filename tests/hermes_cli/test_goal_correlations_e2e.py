"""E2E for the goal_correlations rollup (Goal Atlas PR1).

Exercises the real cross-store path: throwaway Postgres (goals +
``goal_correlations``) against temp-root SQLite stores (projects.db,
kanban.db, per-profile ``skill_ledger.db``) — the same split the writer
bridges in production. Asserts the derived edge set, per-agent
attribution, idempotent re-refresh, and mark draining.
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
import subprocess
import time
import uuid
from pathlib import Path
from typing import Iterator

import asyncpg
import pytest

from hermes_cli.access import Principal
from hermes_cli.datastore import get_store
from hermes_cli.goal_correlations import (
    GOAL_CORRELATIONS_TABLE,
    GoalCorrelationStore,
    collect_goal_edges,
    marked_goal_ids,
)
from hermes_cli.goal_registry import GoalRegistryStore

GOAL_ID = "11111111-2222-3333-4444-555555555555"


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
    container = f"hermes-corr-{uuid.uuid4().hex[:12]}"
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
    """Temp kanban/projects root + profile homes with a skill ledger."""
    root = tmp_path / "kanban_root"
    home = tmp_path / "hermes_home"
    (root / "kanban" / "boards" / "field").mkdir(parents=True)
    (home / "profiles" / "ops").mkdir(parents=True)
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(root))
    monkeypatch.setenv("HERMES_HOME", str(home))
    return root


def _seed_projects_db(root: Path) -> sqlite3.Connection:
    from hermes_cli import projects_db

    conn = projects_db.connect()
    conn.execute(
        "INSERT INTO projects (id, slug, name, board_slug, created_at) "
        "VALUES ('p1', 'supplier-negotiation', 'Supplier Negotiation', "
        "        'field', 1)"
    )
    conn.execute(
        "INSERT INTO project_links (project_id, kind, profile, ref, added_at) "
        f"VALUES ('p1', 'goal', 'growth', '{GOAL_ID}', 1)"
    )
    conn.execute(
        "INSERT INTO project_links (project_id, kind, profile, ref, label, "
        "added_at) VALUES ('p1', 'file', 'growth', '/data/wholesale.csv', "
        "'wholesale buyers', 1)"
    )
    conn.execute(
        "INSERT INTO project_playbook (project_id, rev, active, created_at) "
        "VALUES ('p1', 3, 1, 1)"
    )
    for run_id, run_no, profile, status, score in (
        ("r1", 1, "growth", "done", 4),
        ("r2", 2, "growth", "done", 5),
        ("r3", 3, "ops", "failed", None),
    ):
        conn.execute(
            "INSERT INTO project_runs (id, project_id, run_no, trigger, "
            "profile, playbook_rev, status, started_at, ended_at, score_user) "
            f"VALUES ('{run_id}', 'p1', {run_no}, 'manual', '{profile}', 3, "
            f"'{status}', 1, 10, {score if score else 'NULL'})"
        )
    conn.execute(
        "INSERT INTO project_run_cards (run_id, task_id) VALUES ('r1', 't1'), "
        "('r2', 't2'), ('r3', 't3')"
    )
    conn.execute(
        "INSERT INTO project_outputs (id, project_id, seq, title, created_at) "
        "VALUES ('o1', 'p1', 1, 'Terms sheet', 1)"
    )
    conn.execute(
        "INSERT INTO project_output_deliveries (id, output_id, run_id, "
        "link_kind, link_ref, delivered_at) "
        "VALUES ('d1', 'o1', 'r1', 'file', '/data/terms-sheet.pdf', 5)"
    )
    conn.commit()
    return conn


def _seed_kanban(root: Path) -> None:
    db = root / "kanban" / "boards" / "field" / "kanban.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE tasks (id TEXT PRIMARY KEY, assignee TEXT,
                            project_id TEXT, status TEXT);
        CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT,
                                profile TEXT, outcome TEXT, ended_at INTEGER);
        """
    )
    conn.executemany(
        "INSERT INTO tasks VALUES (?, ?, 'p1', 'done')",
        [("t1", "growth"), ("t2", "growth"), ("t3", "ops")],
    )
    conn.executemany(
        "INSERT INTO task_runs (task_id, profile, outcome, ended_at) "
        "VALUES (?, ?, ?, 10)",
        [("t1", "growth", "completed"), ("t2", "growth", "completed"),
         ("t3", "ops", "crashed")],
    )
    conn.commit()
    conn.close()


def _seed_skill_ledgers(home: Path) -> None:
    schema = (
        "CREATE TABLE skill_events (id INTEGER PRIMARY KEY, ts REAL, "
        "skill_name TEXT, version_id TEXT, trigger TEXT, session_id TEXT, "
        "kanban_task_id TEXT, kanban_run_id INTEGER, kanban_board TEXT, "
        "project_slug TEXT, user_id TEXT, profile TEXT, outcome TEXT, "
        "outcome_source TEXT, rating INTEGER, note TEXT)"
    )
    for ledger_dir, skill, task_id, slug, outcome in (
        (home, "negotiation-scripts", "t1", "supplier-negotiation", "success"),
        (home / "profiles" / "ops", "negotiation-scripts", "t3",
         "supplier-negotiation", "failure"),
    ):
        ledger_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(ledger_dir / "skill_ledger.db"))
        conn.execute(schema)
        conn.execute(
            "INSERT INTO skill_events (ts, skill_name, kanban_task_id, "
            "project_slug, profile, outcome) VALUES (1, ?, ?, ?, ?, ?)",
            (skill, task_id, slug, ledger_dir.name, outcome),
        )
        conn.commit()
        conn.close()


@pytest.mark.asyncio
async def test_collect_refresh_and_stale_removal(
    postgres_dsn: str, local_stores: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path(__import__("os").environ["HERMES_HOME"])
    pconn = _seed_projects_db(local_stores)
    _seed_kanban(local_stores)
    _seed_skill_ledgers(home)

    # --- collectors: the derived edge set ------------------------------- #
    edges = collect_goal_edges(GOAL_ID, pconn=pconn)
    kinds = {(kind, ref) for kind, ref in edges}
    assert ("project", "supplier-negotiation") in kinds
    assert ("playbook", "supplier-negotiation#rev3") in kinds
    assert ("data", "/data/wholesale.csv") in kinds
    assert ("data", "/data/terms-sheet.pdf") in kinds
    assert ("skill", "negotiation-scripts") in kinds
    assert ("agent", "growth") in kinds
    assert ("agent", "ops") in kinds

    project_edge = edges[("project", "supplier-negotiation")]
    assert project_edge.run_count == 3
    assert project_edge.outcome_stats["done"] == 2
    assert project_edge.outcome_stats["failed"] == 1
    assert project_edge.outcome_stats["score_user_avg"] == 4.5
    assert project_edge.evidence["cards"] == 3

    growth = edges[("agent", "growth")]
    # 2 project_runs + 2 card task_runs.
    assert growth.run_count == 4
    assert growth.outcome_stats.get("done") == 2
    assert growth.outcome_stats.get("completed") == 2
    skill = edges[("skill", "negotiation-scripts")]
    assert skill.run_count == 2
    assert skill.outcome_stats == {"success": 1, "failure": 1}

    # --- Postgres write -------------------------------------------------- #
    dsn = postgres_dsn
    conn = await asyncpg.connect(dsn, ssl=False)
    try:
        await conn.execute("DROP SCHEMA IF EXISTS app_dev CASCADE")
    finally:
        await conn.close()
    config = {"datastore": {"supabase_app": {"dsn": dsn}}}
    app_store = get_store("supabase-app", "dev", config=config)
    registry = GoalRegistryStore(app_store)
    await registry.initialize()

    owner = Principal(user_id="root", display="root", role="owner")
    goal = await registry.create_goal(owner, "Revenue", visibility="shared")
    # The seed rows link to a fixed goal id; point them at the real one.
    pconn.execute("UPDATE project_links SET ref = ? WHERE kind = 'goal'",
                  (goal.id,))
    pconn.commit()

    corr = GoalCorrelationStore(app_store)
    await corr.initialize()
    result = await corr.refresh_goal(goal)
    assert result["edges"] == len(edges)
    assert result["by_kind"]["project"] == 1
    assert result["by_kind"]["agent"] == 2

    rows = await corr.list_edges(owner, goal.id)
    assert len(rows) == len(edges)
    first_seen = {r["ref"]: r["first_seen_at"] for r in rows}

    # Idempotent re-refresh: same edges, first_seen preserved.
    await corr.refresh_goal(goal)
    rows2 = await corr.list_edges(owner, goal.id)
    assert len(rows2) == len(edges)
    assert {r["ref"]: r["first_seen_at"] for r in rows2} == first_seen

    # Stale removal: un-link the file input → its data edge drops.
    pconn.execute(
        "DELETE FROM project_links WHERE kind = 'file' "
        "AND ref = '/data/wholesale.csv'"
    )
    pconn.commit()
    await corr.refresh_goal(goal)
    refs = {r["ref"] for r in await corr.list_edges(owner, goal.id)}
    assert "/data/wholesale.csv" not in refs
    assert "/data/terms-sheet.pdf" in refs  # delivery-derived edge survives


@pytest.mark.asyncio
async def test_marks_drain_and_rls(
    postgres_dsn: str, local_stores: Path
) -> None:
    from hermes_cli import projects_db

    pconn = _seed_projects_db(local_stores)
    projects_db.mark_correlation_dirty(pconn, "p1")
    # Marks resolve projects → goals without draining.
    marked = marked_goal_ids(drain=False)
    assert marked == {GOAL_ID}
    marked = marked_goal_ids(drain=True)
    assert marked == {GOAL_ID}
    assert marked_goal_ids(drain=False) == set()

    # RLS: a non-owner member must not read another's private-goal edges.
    dsn = postgres_dsn
    conn = await asyncpg.connect(dsn, ssl=False)
    try:
        await conn.execute("DROP SCHEMA IF EXISTS app_dev CASCADE")
    finally:
        await conn.close()
    config = {"datastore": {"supabase_app": {"dsn": dsn}}}
    app_store = get_store("supabase-app", "dev", config=config)
    registry = GoalRegistryStore(app_store)
    await registry.initialize()

    alice = Principal(user_id="alice", display="alice", role="member")
    bob = Principal(user_id="bob", display="bob", role="member")
    goal = await registry.create_goal(alice, "Secret")  # private:alice
    pconn.execute("UPDATE project_links SET ref = ? WHERE kind = 'goal'",
                  (goal.id,))
    pconn.commit()

    corr = GoalCorrelationStore(app_store)
    await corr.initialize()
    await corr.refresh_goal(goal)

    assert await corr.list_edges(bob, goal.id) == []       # C2 app layer
    assert await corr.list_edges(alice, goal.id) != []     # own edges visible
    pconn.close()
