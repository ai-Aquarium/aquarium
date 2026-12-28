"""Build steps stay held while a clone has undecided links, and the review payload reaches agent-home."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hermes_cli import kanban_db, projects_db, projects_run
from hermes_cli.app_clone_cmd import cmd_clone_start
from hermes_cli.app_clone_compare import compare_clone_to_app
from hermes_cli.app_clone_links import record_link_decisions
from hermes_cli.app_clone_review import clone_reviews_by_app
from hermes_cli.app_clone_spec import generate_spec_for_clone
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore
from tests.hermes_cli.test_app_clone_link_decisions import ABOUT, ASKED, DEV, IANA, INVITE, ORIGINAL, SOURCE, _capture
from tests.hermes_cli.test_projects_run import _make_project, _save_playbook, _start, stores  # noqa: F401

STEPS = [
    {"key": "review-spec", "title": "Review spec", "mode": "card", "checkpoint": True},
    {"key": "create-app", "title": "Create the app", "mode": "card", "depends_on": ["review-spec"]},
]


def _start_clone_run(autonomy: str, *, with_spec: bool = True, html: str = ASKED):
    project, _ = _make_project(max_in_progress=4, autonomy=autonomy)
    _save_playbook(project.id, steps=STEPS)
    with projects_db.connect_closing() as conn:
        projects_db.activate_playbook_rev(conn, project.id, 1)
        project = projects_db.get_project(conn, project.id)
    store, ev_store = AppCloneStore(), EvidenceStore()
    rec = store.create(
        requester="leo",
        source_urls=[SOURCE],
        allowed_origins=["https://example.com"],
        permission_statement="Mine.",
        project=project.slug,
        target_app_slug="example-clone",
    )
    if with_spec:
        _write_spec(store, ev_store, rec.id, html)
    return project, _start(project.id), store, ev_store, rec.id


def _write_spec(store, ev_store, clone_id, html=ASKED):
    ev_store.write_raw(clone_id, "scenario.evidence.json", json.dumps(_capture(SOURCE, html)))
    generate_spec_for_clone(clone_id, store=store, evidence_store=ev_store)


def _set_status(task_id: str, status: str) -> None:
    with kanban_db.connect_closing() as bconn:
        bconn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
        bconn.commit()


def _status(task_id: str) -> str:
    with kanban_db.connect_closing() as bconn:
        return kanban_db.get_task(bconn, task_id).status


def _continue(project, run):
    with projects_db.connect_closing() as conn, kanban_db.connect_closing() as bconn:
        return projects_run.continue_run(conn, bconn, project=project, run=run)


def _sweep(project, run):
    with projects_db.connect_closing() as conn, kanban_db.connect_closing() as bconn:
        return projects_run.promote_run_cards(
            bconn, conn, project=project, run_id=run["id"], steps=STEPS, autonomy=project.autonomy, held=set()
        )


def _decide(store, ev_store, clone_id):
    record_link_decisions(
        clone_id,
        [
            {"target": INVITE, "action": "keep"},
            {"target": IANA, "action": "replace", "replacement": "#about", "reason": "Stay here"},
        ],
        approved_by="Yan",
        store=store,
        evidence_store=ev_store,
    )


@pytest.mark.parametrize("review_status", ["done", "blocked"])
def test_continue_is_refused_until_links_are_decided(stores, review_status):  # noqa: F811
    project, started, store, ev_store, clone_id = _start_clone_run("supervised")
    _set_status(started["cards"]["review-spec"], review_status)
    with pytest.raises(ValueError, match="1 link.*Needs you"):
        _continue(project, started["run"])
    assert _status(started["cards"]["create-app"]) == "triage"

    _decide(store, ev_store, clone_id)
    assert started["cards"]["create-app"] in _continue(project, started["run"])["promoted"]


def test_autonomous_run_waits_too(stores):  # noqa: F811
    project, started, store, ev_store, clone_id = _start_clone_run("autonomous", with_spec=False)
    build = started["cards"]["create-app"]
    assert _status(build) == "triage"

    _write_spec(store, ev_store, clone_id)
    _set_status(started["cards"]["review-spec"], "done")
    assert _sweep(project, started["run"]) == []

    _decide(store, ev_store, clone_id)
    assert _sweep(project, started["run"]) == [build]


def test_plain_external_links_do_not_hold_the_build(stores):  # noqa: F811
    project, started, *_ = _start_clone_run("supervised", html=ORIGINAL)
    _set_status(started["cards"]["review-spec"], "done")
    assert started["cards"]["create-app"] in _continue(project, started["run"])["promoted"]


def test_plain_external_links_do_not_hold_an_autonomous_run(stores):  # noqa: F811
    project, started, *_ = _start_clone_run("autonomous", html=ORIGINAL)
    _set_status(started["cards"]["review-spec"], "done")
    assert _sweep(project, started["run"]) == [started["cards"]["create-app"]]


def test_clone_started_by_a_project_card_belongs_to_that_project(tmp_path, monkeypatch):
    monkeypatch.setattr("hermes_cli.app_clone_cmd._agent_requester", lambda: None)
    monkeypatch.setattr("hermes_cli.app_clone_cmd._raise_approval_notification", lambda _record: None)
    monkeypatch.setattr("hermes_cli.app_clone_cmd._card_project_context", lambda: {"project_slug": "clone-example"})
    store = AppCloneStore(tmp_path / "clones.db")
    args = SimpleNamespace(url=[SOURCE], permission_statement="Mine.", as_user="leo", json=True)
    assert cmd_clone_start(args, store=store) == 0
    assert store.list()[0].project == "clone-example"


def test_review_payload_carries_link_rows_and_approval(stores):  # noqa: F811
    project, _started, store, ev_store, clone_id = _start_clone_run("supervised")
    requester = SimpleNamespace(user_id="leo", role="member")
    assert clone_reviews_by_app(["example-clone"], viewer=requester) == {}
    _decide(store, ev_store, clone_id)
    compare_clone_to_app(
        "example-clone",
        clone_id=clone_id,
        clone_capture=_capture(f"{DEV}/", ABOUT),
        store=store,
        evidence_store=ev_store,
    )
    review = clone_reviews_by_app(project=project.slug)["example-clone"]
    assert review["source_site"] == "example.com" and review["passed"] is False
    rows = {r["label"]: r for r in review["links"]}
    assert (rows["Learn more"]["original_target"], rows["Learn more"]["clone_target"]) == (IANA, "#about")
    assert rows["Learn more"]["status"] == "replaced"
    assert rows["Learn more"]["approval"]["approved_by"] == "Yan"
    assert rows["Learn more"]["approval"]["reason"] == "Stay here"
    assert rows["Docs"]["status"] == "missing" and rows["Docs"]["clone_target"] is None
    assert clone_reviews_by_app(["other-app"], viewer=requester) == {}
    # A member who can only see the shared app does not see the source site or approver notes.
    assert clone_reviews_by_app(["example-clone"], viewer=SimpleNamespace(user_id="mo", role="member")) == {}
    assert clone_reviews_by_app(["example-clone"], project="other", viewer=None) == {}
    for allowed in ({"viewer": requester}, {"viewer": SimpleNamespace(user_id="x", role="admin")}, {"project": project.slug}):
        assert "example-clone" in clone_reviews_by_app(["example-clone"], **allowed)
