"""Typed ``task_links``: precedes / blocks / relates."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from hermes_cli import kanban as kc
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_swarm, kanban_view, projects_api, projects_run


@pytest.fixture
def conn(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    with kb.connect_closing() as c:
        yield c


def _pair(conn):
    return (
        kb.create_task(conn, title="parent", assignee="a"),
        kb.create_task(conn, title="child", assignee="b"),
    )


def _status(conn, tid):
    return kb.get_task(conn, tid).status


def test_legacy_links_migrate_to_precedes(conn, tmp_path):
    db = tmp_path / "legacy.db"
    kb.init_db(db)
    with kb.connect_closing(db) as c:
        parent, child = _pair(c)
    raw = sqlite3.connect(db)
    raw.executescript(
        "DROP TABLE task_links;"
        "CREATE TABLE task_links (parent_id TEXT NOT NULL, child_id TEXT NOT NULL,"
        " PRIMARY KEY (parent_id, child_id));"
    )
    raw.execute("INSERT INTO task_links VALUES (?, ?)", (parent, child))
    raw.commit()
    raw.close()
    kb._INITIALIZED_PATHS.clear()

    with kb.connect_closing(db) as c:
        assert kb.task_relations(c, child) == [
            {"parent_id": parent, "child_id": child, "relation_type": "precedes"}
        ]
        assert kb.parent_ids(c, child) == [parent]
        kb._migrate_add_optional_columns(c)
        assert kb.claim_task(c, child) is None


def test_unknown_type_and_self_link_rejected(conn):
    parent, child = _pair(conn)
    with pytest.raises(ValueError, match="relation_type"):
        kb.link_tasks(conn, parent, child, "parent_of")
    for kind in kb.VALID_LINK_TYPES:
        with pytest.raises(ValueError, match="itself"):
            kb.link_tasks(conn, parent, parent, kind)


def test_precedes_is_default_and_gates_start(conn):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child)
    assert _status(conn, child) == "todo"
    assert kb.recompute_ready(conn) == 0
    assert kb.promote_task(conn, child, actor="t")[0] is False
    with pytest.raises(ValueError, match="cycle"):
        kb.link_tasks(conn, child, parent)
    assert kb.complete_task(conn, parent, result="handoff")
    assert _status(conn, child) == "ready"
    assert kb.parent_results(conn, child) == [(parent, "handoff")]


@pytest.mark.parametrize("close", [kb.complete_task, kb.archive_task])
def test_blocks_allows_start_but_not_completion(conn, close):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child, "blocks")
    assert _status(conn, child) == "ready"
    assert kb.claim_task(conn, child) is not None

    with pytest.raises(ValueError, match=parent) as exc:
        kb.complete_task(conn, child, summary="done")
    assert exc.value.blockers == [parent]
    task = kb.get_task(conn, child)
    assert task.status == "running"
    assert task.current_run_id is not None
    assert task.completed_at is None

    assert close(conn, parent)
    assert kb.complete_task(conn, child, summary="done")


def test_blocks_does_not_gate_unblock_or_promotion(conn):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child, "blocks")
    assert kb.block_task(conn, child, reason="input")
    assert kb.unblock_task(conn, child)
    assert _status(conn, child) == "ready"
    with kb.write_txn(conn):
        conn.execute("UPDATE tasks SET status = 'todo' WHERE id = ?", (child,))
    assert kb.recompute_ready(conn) == 1


def test_blocks_cycle_checked_across_blocks_edges(conn):
    a, b = _pair(conn)
    c = kb.create_task(conn, title="c")
    kb.link_tasks(conn, a, b, "blocks")
    kb.link_tasks(conn, b, c, "blocks")
    with pytest.raises(ValueError, match="cycle"):
        kb.link_tasks(conn, c, a, "blocks")
    # Only same-type edges count.
    kb.link_tasks(conn, c, a, "relates")


def test_relates_gates_nothing(conn):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child, "relates")
    kb.link_tasks(conn, child, parent, "relates")
    assert _status(conn, parent) == _status(conn, child) == "ready"
    kb.link_tasks(conn, child, parent, "precedes")
    assert kb.claim_task(conn, child) is not None
    assert kb.complete_task(conn, child)


def test_relinking_replaces_type(conn):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child)
    assert _status(conn, child) == "todo"
    kb.link_tasks(conn, parent, child, "relates")
    assert _status(conn, child) == "ready"
    kb.link_tasks(conn, parent, child, "precedes")
    assert _status(conn, child) == "todo"
    assert len(kb.task_relations(conn, child)) == 1


@pytest.mark.parametrize("kind", ["blocks", "relates"])
def test_other_types_are_not_dependencies(conn, kind):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child, kind)
    assert kb.parent_ids(conn, child) == kb.child_ids(conn, parent) == []
    cards = {
        t["id"]: t
        for col in kanban_view.build_board_view(conn)["columns"]
        for t in col["tasks"]
    }
    assert cards[parent]["link_counts"] == {"parents": 0, "children": 0}
    assert cards[parent]["progress"] is None

    scratch = kb.resolve_workspace(kb.get_task(conn, parent))
    kb.set_workspace_path(conn, parent, str(scratch))
    assert kb.complete_task(conn, parent, result="secret-handoff")
    assert not scratch.exists()
    assert kb.parent_results(conn, child) == []
    assert "secret-handoff" not in kb.build_worker_context(conn, child)


def test_stopping_a_run_only_follows_dependencies(conn, monkeypatch):
    root, dependent = _pair(conn)
    related = kb.create_task(conn, title="related")
    gated = kb.create_task(conn, title="gated")
    kb.link_tasks(conn, root, dependent)
    kb.link_tasks(conn, root, related, "relates")
    kb.link_tasks(conn, root, gated, "blocks")
    monkeypatch.setattr(
        projects_run.projects_db, "get_run_cards", lambda *_: [{"task_id": root}]
    )
    assert projects_run._run_card_subtree(None, conn, {"id": "r"}) == [root, dependent]


def test_project_card_move_reports_blocker(conn):
    parent, child = _pair(conn)
    kb.link_tasks(conn, parent, child, "blocks")
    ok, why = projects_api._move_card_sync(conn, kb.get_task(conn, child), "done", "me")
    assert not ok and parent in why


def test_swarm_graph_uses_precedes(conn):
    swarm = kanban_swarm.create_swarm(
        conn,
        goal="g",
        workers=[kanban_swarm.SwarmWorkerSpec(profile="w", title="work", body="do it")],
        verifier_assignee="v",
        synthesizer_assignee="s",
        created_by="me",
    )
    assert _status(conn, swarm.worker_ids[0]) == "ready"
    assert _status(conn, swarm.verifier_id) == "todo"
    types = {r["relation_type"] for r in conn.execute("SELECT relation_type FROM task_links")}
    assert types == {"precedes"}


def test_cli_link_type_show_and_bulk_complete(conn):
    parent, child = _pair(conn)
    other = kb.create_task(conn, title="other")
    assert "(blocks)" in kc.run_slash(f"link {parent} {child} --type blocks")
    assert f"{parent} blocks {child}" in kc.run_slash(f"show {child}")
    shown = json.loads(kc.run_slash(f"show {child} --json"))
    assert shown["parents"] == []
    assert shown["links"][0]["relation_type"] == "blocks"

    out = kc.run_slash(f"complete {child} {other}")
    assert parent in out
    assert _status(conn, child) == "ready"
    assert _status(conn, other) == "done"

    kc.run_slash(f"link {parent} {child}")
    assert kb.parent_ids(conn, child) == [parent]
