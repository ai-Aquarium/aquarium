"""``step_historical_hints``: a step's typical time comes from this project's
own ended runs, needs two samples, and never breaks the page reading it."""

from __future__ import annotations

import sqlite3

import pytest

from hermes_cli import kanban_db, projects_db, projects_run


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    with projects_db.connect_closing() as pconn, kanban_db.connect_closing() as bconn:
        yield pconn, bconn


def _project(pconn, goal="Ship the digest — to every subscriber"):
    pid = projects_db.create_full_project(
        pconn, goal=goal, description="A weekly digest.", owner_user_id="leo",
    )
    return projects_db.get_project(pconn, pid)


def _run(pconn, bconn, project, steps, *, ended=True):
    """One run; ``steps`` is ``[(step_key, seconds, outcome)]``."""
    run = projects_db.open_project_run(
        pconn, project_id=project.id, trigger="manual", triggered_by="leo",
        profile="default",
    )
    for key, seconds, outcome in steps:
        tid = kanban_db.create_task(bconn, title=key or "ad hoc", project_id=project.id)
        projects_db.link_run_card(pconn, run["id"], tid, key)
        with kanban_db.write_txn(bconn):
            bconn.execute(
                "INSERT INTO task_runs (task_id, status, started_at, ended_at, outcome)"
                " VALUES (?, 'done', 1000, ?, ?)",
                (tid, None if seconds is None else 1000 + seconds, outcome),
            )
    if ended:
        projects_db.update_project_run(pconn, run["id"], status="done", ended_at=9_999)
    return run


def test_median_over_past_runs_with_at_least_two_samples(stores):
    pconn, bconn = stores
    project = _project(pconn)
    for seconds in (100, 5_000, 240):
        _run(pconn, bconn, project, [("draft", seconds, "completed")])
    _run(pconn, bconn, project, [("send", 30, "completed")])
    assert projects_run.step_historical_hints(pconn, bconn, project) == {
        "draft": {"median_duration_seconds": 240, "samples": 3}
    }


def test_only_real_completions_of_ended_runs_of_this_project_count(stores):
    pconn, bconn = stores
    project = _project(pconn)
    other = _project(pconn, goal="Close the books — for the finance team")
    _run(pconn, bconn, project, [("draft", 100, "completed")])
    _run(pconn, bconn, project, [("draft", 900, "crashed")])
    _run(pconn, bconn, project, [("draft", None, None)])
    _run(pconn, bconn, project, [("draft", 0, "completed")])  # closed by hand
    _run(pconn, bconn, project, [(None, 100, "completed")])
    _run(pconn, bconn, other, [("draft", 100, "completed")])
    _run(pconn, bconn, project, [("draft", 100, "completed")], ended=False)
    assert projects_run.step_historical_hints(pconn, bconn, project) == {}


def test_a_run_page_only_sees_the_runs_before_it(stores):
    pconn, bconn = stores
    project = _project(pconn)
    runs = [
        _run(pconn, bconn, project, [("draft", s, "completed")]) for s in (100, 200, 900)
    ]
    hints = projects_run.step_historical_hints(
        pconn, bconn, project, before_run_no=runs[2]["run_no"]
    )
    assert hints["draft"] == {"median_duration_seconds": 150, "samples": 2}


def test_empty_history_and_unreadable_board_give_no_hints(stores):
    pconn, bconn = stores
    project = _project(pconn)
    assert projects_run.step_historical_hints(pconn, bconn, project) == {}
    _run(pconn, bconn, project, [("draft", 100, "completed")])
    empty = sqlite3.connect(":memory:")
    assert projects_run.step_historical_hints(pconn, empty, project) == {}
    empty.close()
