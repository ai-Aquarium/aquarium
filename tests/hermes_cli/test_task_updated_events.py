"""``task_updated``: every edit of a card's attributes leaves a field-level
diff, long text is capped, and a write that changes nothing leaves none."""

from __future__ import annotations

import pytest

from hermes_cli import kanban_db


@pytest.fixture
def conn(tmp_path):
    with kanban_db.connect_closing(tmp_path / "kanban.db") as c:
        yield c


def _diffs(conn, tid):
    return [
        e.payload for e in kanban_db.list_events(conn, tid) if e.kind == "task_updated"
    ]


def _edit(conn, tid, *, actor=None, **values):
    sets = ", ".join(f"{k} = ?" for k in values)
    with kanban_db.write_txn(conn):
        with kanban_db.record_task_edits(conn, tid, actor=actor):
            conn.execute(
                f"UPDATE tasks SET {sets} WHERE id = ?", [*values.values(), tid]
            )


def test_every_editable_field_is_diffed_and_others_are_not(conn):
    tid = kanban_db.create_task(conn, title="Old")
    new = {
        "title": "New", "body": "b", "assignee": "coder", "priority": 3,
        "skills": '["digest"]', "model_override": "m1",
        "max_runtime_seconds": 60, "max_retries": 4,
    }
    _edit(conn, tid, actor="user:ada", **new, result="not an editable attribute")
    (diff,) = _diffs(conn, tid)
    assert diff["actor"] == "user:ada"
    assert {k: v["new"] for k, v in diff["changes"].items()} == new
    assert diff["changes"]["title"]["old"] == "Old"
    assert diff["changes"]["body"]["old"] is None


def test_unchanged_values_emit_nothing(conn):
    tid = kanban_db.create_task(conn, title="Same", body="b", assignee="coder")
    _edit(conn, tid, title="Same", body="b", priority=0)
    assert kanban_db.assign_task(conn, tid, "coder")
    assert _diffs(conn, tid) == []


def test_long_bodies_are_capped_but_compared_whole(conn):
    old = "x" * 50_000
    tid = kanban_db.create_task(conn, title="Big", body=old)
    _edit(conn, tid, body=old + "tail")
    (diff,) = _diffs(conn, tid)
    capped = "x" * 200 + "…"
    assert diff["changes"] == {"body": {"old": capped, "new": capped}}
    row = conn.execute(
        "SELECT LENGTH(payload) FROM task_events WHERE kind = 'task_updated'"
    ).fetchone()
    assert row[0] < 1_000


def test_assign_and_specify_record_their_diffs(conn):
    tid = kanban_db.create_task(conn, title="Rough", triage=True)
    assert kanban_db.assign_task(conn, tid, "coder", actor="user:ada")
    assert kanban_db.specify_triage_task(conn, tid, title="Clear", body="Spec")
    assigned, specified = _diffs(conn, tid)
    assert assigned == {
        "changes": {"assignee": {"old": None, "new": "coder"}}, "actor": "user:ada",
    }
    assert set(specified["changes"]) == {"title", "body"}


def test_a_rolled_back_edit_leaves_no_event(conn):
    tid = kanban_db.create_task(conn, title="Old")
    with pytest.raises(RuntimeError):
        with kanban_db.write_txn(conn):
            with kanban_db.record_task_edits(conn, tid):
                conn.execute("UPDATE tasks SET title = 'New' WHERE id = ?", (tid,))
                raise RuntimeError("boom")
    assert _diffs(conn, tid) == []
    assert kanban_db.get_task(conn, tid).title == "Old"


def test_versioned_edits_record_a_diff_and_refused_ones_do_not(conn):
    tid = kanban_db.create_task(conn, title="Old")
    version = kanban_db.get_task(conn, tid).lock_version
    assert kanban_db.update_task(
        conn, tid, title="New", max_retries=4,
        expected_lock_version=version, actor="user:ada",
    )
    with pytest.raises(kanban_db.ConflictError):
        kanban_db.update_task(conn, tid, title="Stale", expected_lock_version=version)
    with pytest.raises(kanban_db.ConflictError):
        kanban_db.assign_task(conn, tid, "coder", expected_lock_version=version)
    kanban_db.update_task(conn, tid, title="New")
    (diff,) = _diffs(conn, tid)
    assert diff == {
        "changes": {
            "title": {"old": "Old", "new": "New"},
            "max_retries": {"old": None, "new": 4},
        },
        "actor": "user:ada",
    }
    assert kanban_db.get_task(conn, tid).title == "New"
