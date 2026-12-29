"""Build steps stay held while a clone has undecided links, and the review payload reaches agent-home."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import app_clone_api, app_clone_compare, kanban_db, projects_db, projects_run
from hermes_cli.app_clone_cmd import cmd_clone_start
from hermes_cli.app_clone_compare import build_parity_report, compare_clone_to_app
from hermes_cli.app_clone_links import record_link_decisions
from hermes_cli.app_clone_review import clone_launch_block, clone_reviews_by_app
from hermes_cli.app_clone_spec import build_clone_spec, generate_spec_for_clone
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore
from hermes_cli.tools_registry import promote_tool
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


# ── Changing a link after the build (agent-home links table) ────────────────

FULL_STEPS = [
    *STEPS,
    {"key": "build-from-spec", "title": "Build features from spec", "mode": "card", "depends_on": ["create-app"]},
    {"key": "parity-check", "title": "Parity check", "mode": "card", "depends_on": ["build-from-spec"]},
    {
        "key": "review-and-publish",
        "title": "Review & Make it live",
        "mode": "card",
        "depends_on": ["parity-check"],
        "checkpoint": True,
    },
]
TO_ABOUT = {"target": IANA, "action": "replace", "replacement": "#about", "reason": "Stay here"}
KEPT = f'<a href="{IANA}">Learn more</a>'


@pytest.fixture
def built(stores, monkeypatch):  # noqa: F811
    """A clone that was built, passed parity and waits at "Review & Make it live"."""
    monkeypatch.setattr("tests.hermes_cli.test_app_clone_link_gate.STEPS", FULL_STEPS)
    project, started, store, ev_store, clone_id = _start_clone_run("supervised", html=KEPT)
    for key, task_id in started["cards"].items():
        _set_status(task_id, "blocked" if key == "review-and-publish" else "done")

    async def principal(_request):
        return SimpleNamespace(user_id="u1", display="Yan", role="owner", is_owner=True)

    monkeypatch.setattr(app_clone_api, "_principal", principal)
    monkeypatch.setattr(app_clone_api, "_get_store", lambda: store)
    monkeypatch.setattr(app_clone_api, "_get_evidence_store", lambda: ev_store)
    app = FastAPI()
    app.include_router(app_clone_api.router)
    for dep in next(r for r in app_clone_api.router.routes if r.path.endswith("/link-decisions")).dependencies:
        app.dependency_overrides[dep.dependency] = lambda: None
    client = TestClient(app)

    def compare(html):
        compare_clone_to_app(
            "example-clone",
            clone_id=clone_id,
            clone_capture=_capture(f"{DEV}/", html),
            store=store,
            evidence_store=ev_store,
        )

    def save(*decisions):
        return client.post(f"/api/app-clones/{clone_id}/link-decisions", json={"decisions": list(decisions)})

    def row():
        viewer = SimpleNamespace(user_id="u1", role="admin")
        return clone_reviews_by_app(project=project.slug, viewer=viewer)["example-clone"]["links"][0]

    compare(KEPT)
    return SimpleNamespace(
        project=project, started=started, cards=started["cards"], store=store, clone_id=clone_id,
        compare=compare, save=save, row=row,
    )


def _run_row(built):
    with projects_db.connect_closing() as conn:
        return projects_db.get_project_run_by_id(conn, built.started["run"]["id"])


def _close(built, status):
    with projects_db.connect_closing() as conn:
        projects_db.close_project_run(conn, built.started["run"]["id"], status=status, outcome="x")


@pytest.mark.parametrize("closed", [None, "done", "failed", "cancelled"])
def test_changing_an_auto_kept_link_sends_the_run_back_to_build(built, closed):
    assert built.row()["kept_by_default"] is True and clone_launch_block("example-clone") is None
    if closed:
        _set_status(built.cards["review-and-publish"], "done")
        _close(built, closed)

    res = built.save(TO_ABOUT)
    assert res.status_code == 200 and res.json()["rebuilding"] is True
    assert {k: _status(t) for k, t in built.cards.items()} == {
        "review-spec": "done",
        "create-app": "done",
        "build-from-spec": "ready",
        "parity-check": "todo",
        "review-and-publish": "todo",
    }
    assert _run_row(built)["status"] == "running"
    with kanban_db.connect_closing() as bconn:
        context = kanban_db.build_worker_context(bconn, built.cards["build-from-spec"])
    assert IANA in context and "#about" in context and "hermes app clone spec" in context

    row = built.row()
    assert (row["rebuild"], row["decision"]["approved_by"], row["decision"]["reason"]) == ("queued", "Yan", "Stay here")
    assert "rebuilt" in clone_launch_block("example-clone")

    # Parity on the old build does not release it; parity on the new one does.
    built.compare(KEPT)
    assert "does not do what Yan chose" in clone_launch_block("example-clone")
    built.compare(ABOUT)
    assert clone_launch_block("example-clone") is None
    assert (built.row()["status"], built.row()["rebuild"]) == ("replaced", None)


def test_a_new_decision_replaces_every_earlier_one_for_the_target(built):
    built.store.add_link_override(
        built.clone_id,
        {"target": IANA, "action": "replace", "replacement": "/old", "screen": "/", "reason": "r", "approved_by": "op"},
    )
    built.save(TO_ABOUT)
    built.save({"target": IANA, "action": "remove", "reason": "Not needed"})
    (saved,) = built.store.get(built.clone_id).metadata["link_overrides"]
    assert (saved["action"], saved["screen"], saved["reason"]) == ("remove", None, "Not needed")


def test_saving_the_same_choice_again_does_not_rebuild(built):
    assert built.save({"target": IANA, "action": "keep"}).json()["rebuilding"] is False
    assert _status(built.cards["build-from-spec"]) == "done"
    assert clone_launch_block("example-clone") is None

    built.save(TO_ABOUT)
    _set_status(built.cards["build-from-spec"], "done")
    assert built.save({**TO_ABOUT, "reason": "Better reason"}).json()["rebuilding"] is False
    assert _status(built.cards["build-from-spec"]) == "done"
    assert built.row()["rebuild"] == "queued" and built.row()["decision"]["reason"] == "Better reason"


def test_nothing_is_saved_when_the_finished_run_cannot_reopen(built, monkeypatch):
    _close(built, "done")

    def full(_conn, _project_id):
        raise projects_db.RunAlreadyOpen(9, "running")

    monkeypatch.setattr(projects_db, "check_active_run_room", full)
    res = built.save(TO_ABOUT)
    assert res.status_code == 400 and "can't be rebuilt right now" in res.json()["detail"]
    assert not built.store.get(built.clone_id).metadata.get("link_overrides")
    assert _status(built.cards["build-from-spec"]) == "done"


def test_a_running_build_is_restarted(built):
    _set_status(built.cards["build-from-spec"], "running")
    for key in ("parity-check", "review-and-publish"):
        _set_status(built.cards[key], "todo")
    with kanban_db.connect_closing() as bconn:
        bconn.execute("UPDATE tasks SET claim_lock = 'gone:1' WHERE id = ?", (built.cards["build-from-spec"],))
        bconn.commit()
    assert built.save(TO_ABOUT).json()["rebuilding"] is True
    assert _status(built.cards["build-from-spec"]) == "ready"


def test_only_owners_and_admins_get_the_change_action(built):
    def can_change(role):
        viewer = SimpleNamespace(user_id="x", role=role)
        return clone_reviews_by_app(project=built.project.slug, viewer=viewer)["example-clone"]["can_change_links"]

    assert [can_change(r) for r in ("owner", "admin", "member")] == [True, True, False]


def test_promotion_is_refused_until_the_rebuild_passes(built):
    built.save(TO_ABOUT)
    with pytest.raises(ValueError, match="can go live after"):
        asyncio.run(promote_tool(SimpleNamespace(mode="prod"), "example-clone", actor="u1", approved=True))


@pytest.mark.parametrize("href", ["/pricing", "#top", "#", "mailto:a@b.co"])
def test_any_link_in_the_spec_can_be_changed(tmp_path, href):
    html = f'<a href="{href}">Link</a>'
    store, ev_store = AppCloneStore(tmp_path / "c.db"), EvidenceStore(tmp_path / "ev")
    rec = store.create(
        requester="leo", source_urls=[SOURCE], allowed_origins=["https://example.com"], permission_statement="Mine."
    )
    _write_spec(store, ev_store, rec.id, html)
    spec = ev_store.read_artifact_json(rec.id, "spec", "clone-spec.json")
    target = spec["screens"][0]["nav_links"][0]["url"]
    saved = record_link_decisions(
        rec.id, [{**TO_ABOUT, "target": target}], approved_by="Yan", store=store, evidence_store=ev_store
    )
    clone = ABOUT.replace("Learn more", "Link")
    report = build_parity_report(spec, _capture(f"{DEV}/", clone), slug="example-clone", link_overrides=saved)
    assert report["links"]["items"][0]["status"] == "replaced"


def test_restoring_a_link_that_inherited_a_replacement_rebuilds(built):
    override = {"action": "replace", "replacement": "#about", "screen": None, "reason": "r", "approved_by": "op"}
    built.store.add_link_override(built.clone_id, {"target": f"{IANA}/", **override})
    assert built.save({"target": IANA, "action": "keep"}).json()["rebuilding"] is True


def test_parity_started_before_the_change_does_not_release_the_app(built, monkeypatch):
    real = app_clone_compare.build_parity_report

    def change_midway(*args, **kwargs):
        built.save(TO_ABOUT)
        return real(*args, **kwargs)

    monkeypatch.setattr(app_clone_compare, "build_parity_report", change_midway)
    built.compare(KEPT)
    assert "can go live after" in clone_launch_block("example-clone")


def test_another_link_to_the_section_does_not_stand_in_for_the_changed_one():
    nav = '<a href="#about">About</a><div id="about"></div>'
    spec = build_clone_spec([_capture(SOURCE, KEPT + nav)])
    overrides = [{**TO_ABOUT, "approved_by": "Yan"}]

    def status(html):
        report = build_parity_report(spec, _capture(f"{DEV}/", html), slug="example-clone", link_overrides=overrides)
        return next(i["status"] for i in report["links"]["items"] if i["label"] == "Learn more")

    assert status(nav) == "missing"
    assert status(nav + '<a href="#about">Learn more</a>') == "replaced"


@pytest.mark.parametrize("closed,step", [("done", "check_active_run_room"), ("failed", "resume_run")])
def test_a_refused_reopen_changes_neither_the_cards_nor_the_decision(built, monkeypatch, closed, step):
    built.save(TO_ABOUT)
    for task_id in built.cards.values():
        _set_status(task_id, "done")
    _close(built, closed)
    before = built.store.get(built.clone_id).metadata["link_overrides"]
    calls = []

    def refuse(*_args, **_kwargs):
        calls.append(step)
        # The room check also runs before saving; the slot is taken between the two.
        if step == "resume_run" or len(calls) > 1:
            raise projects_db.RunAlreadyOpen(9, "running")

    monkeypatch.setattr(projects_db if step == "check_active_run_room" else projects_run, step, refuse)
    assert built.save({"target": IANA, "action": "remove", "reason": "Not needed"}).status_code == 400
    assert {_status(t) for t in built.cards.values()} == {"done"}
    assert built.store.get(built.clone_id).metadata["link_overrides"] == before
    assert _run_row(built)["status"] == closed
    with kanban_db.connect_closing() as bconn:
        assert "Not needed" not in kanban_db.build_worker_context(bconn, built.cards["build-from-spec"])


def test_a_rebuild_that_breaks_halfway_keeps_the_new_decision_and_can_be_retried(built, monkeypatch):
    real = kanban_db.requeue_task

    def broken(conn, task_id, **kwargs):
        if task_id == built.cards["parity-check"]:
            raise RuntimeError("database is locked")
        return real(conn, task_id, **kwargs)

    monkeypatch.setattr(kanban_db, "requeue_task", broken)
    res = built.save(TO_ABOUT)
    assert res.status_code == 200 and res.json()["rebuilding"] is False
    assert _status(built.cards["build-from-spec"]) == "todo"
    assert (built.row()["decision"]["replacement"], built.row()["rebuild"]) == ("#about", "waiting")
    assert clone_launch_block("example-clone")

    monkeypatch.setattr(kanban_db, "requeue_task", real)
    assert built.save(TO_ABOUT).json()["rebuilding"] is True
    assert (_status(built.cards["parity-check"]), built.row()["rebuild"]) == ("todo", "queued")


def test_an_icon_only_link_can_be_replaced():
    icon = '<a href="{}"><svg></svg></a>'
    about = icon.format("#about") + '<div id="about"></div>'

    def status(original, clone):
        spec = build_clone_spec([_capture(SOURCE, original)])
        overrides = [{**TO_ABOUT, "approved_by": "Yan"}]
        report = build_parity_report(spec, _capture(f"{DEV}/", clone), slug="example-clone", link_overrides=overrides)
        return next(i["status"] for i in report["links"]["items"] if i["target"] == IANA)

    assert status(icon.format(IANA), about) == "replaced"
    # Another icon already went to the section: only the changed one leaving its old target counts.
    assert status(icon.format(IANA) + about, icon.format(IANA) + about) == "missing"
    assert status(icon.format(IANA) + about, about) == "replaced"


def test_changing_one_record_icon_ignores_the_kept_one():
    icon = '<a href="{}"><svg></svg></a>'
    spec = build_clone_spec([_capture(SOURCE, icon.format("/orders/1") + icon.format("/orders/2"))])
    target = next(x["url"] for x in spec["screens"][0]["nav_links"] if x["path"] == "/orders/1")
    clone = _capture(f"{DEV}/", icon.format("#about") + '<div id="about"></div>' + icon.format(f"{DEV}/orders/2"))
    overrides = [{**TO_ABOUT, "target": target, "approved_by": "Yan"}]
    report = build_parity_report(spec, clone, slug="example-clone", link_overrides=overrides)
    assert next(i["status"] for i in report["links"]["items"] if i["target"] == target) == "replaced"


def test_a_run_requeued_while_its_outputs_are_delivered_is_not_closed(built, monkeypatch):
    for task_id in built.cards.values():
        _set_status(task_id, "done")
    monkeypatch.setattr(projects_run, "auto_deliver_run_apps", lambda *_a, **_k: built.save(TO_ABOUT))
    with projects_db.connect_closing() as conn, kanban_db.connect_closing() as bconn:
        assert projects_run.maybe_close_completed_run(conn, bconn, project=built.project, run=_run_row(built)) is None
    assert _run_row(built)["status"] == "running"
    assert _status(built.cards["build-from-spec"]) == "ready"
