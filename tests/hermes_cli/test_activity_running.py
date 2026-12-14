"""``GET /api/activity/running`` — the activity bar's feed.

The contract: every row is scoped exactly like the page it links to. The
owner/admin see everything; a member sees only their own chats, project
work in projects they can read (never another user's private card) and
cron jobs driving such projects.
"""

from __future__ import annotations

import json
import os
import socket
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from hermes_cli import activity_running as act
from hermes_cli import kanban_db, projects_db
from hermes_cli.access import Principal
from tests.hermes_cli.test_projects_api import (  # noqa: F401 — fixture
    MEMBER_P,
    OWNER,
    STRANGER,
    _activate,
    _create,
    _member,
    env,
)

ADMIN = Principal(user_id="ann", display="Ann", role="admin")  # type: ignore[arg-type]


def _running_project(env):
    """An active project with a running run, a shared running card and
    someone else's private running card."""
    project = _create(env)
    _activate(env, project)
    with projects_db.connect_closing() as conn:
        projects_db.open_project_run(
            conn, project_id=project["id"], trigger="manual", profile="default"
        )
    with kanban_db.connect_closing() as bconn:
        shared = kanban_db.create_task(bconn, title="Shared card", project_id=project["id"])
        private = kanban_db.create_task(
            bconn, title="Mallory's private card", project_id=project["id"],
            owner_user_id="mallory", visibility="private:mallory", triage=True,
        )
        kanban_db.create_task(bconn, title="Idle", project_id=project["id"])
        bconn.execute(
            "UPDATE tasks SET status = 'running', started_at = 1700000000 "
            "WHERE id IN (?, ?)", (shared, private),
        )
        bconn.commit()
    return project, shared, private


def _names(items):
    return sorted((i["kind"], i["name"]) for i in items)


def test_project_work_follows_project_and_card_visibility(env):
    project, _shared, _private = _running_project(env)

    # Owner sees the running run + both running cards (shared + Mallory's private) grouped into 1 project chip.
    owner_view = act.project_items(OWNER, set())
    assert len(owner_view) == 1
    row = owner_view[0]
    assert row["kind"] == "project"
    assert row["id"] == project["id"]
    assert row["name"] == project["name"]
    assert row["href"] == f"/projects/{project['slug']}"
    assert row["status"] == "running"
    assert row["count"] == 3
    assert row["started_at"] == 1700000000

    # Member sees the running run + shared card (not Mallory's private card) -> count 2.
    _member(project["id"], "ada", "lead")
    member_view = act.project_items(MEMBER_P, set())
    assert len(member_view) == 1
    assert member_view[0]["kind"] == "project"
    assert member_view[0]["id"] == project["id"]
    assert member_view[0]["href"] == f"/projects/{project['slug']}"
    assert member_view[0]["count"] == 2
    assert member_view[0]["started_at"] == 1700000000

    # Not a member, not enrolled in the project's profile: nothing.
    assert act.project_items(STRANGER, set()) == []
    # The private card's owner sees their own card + shared + run -> count 3.
    mallory = Principal(user_id="mallory", display="M", role="member")  # type: ignore[arg-type]
    _member(project["id"], "mallory", "member")
    mallory_view = act.project_items(mallory, set())
    assert len(mallory_view) == 1
    assert mallory_view[0]["count"] == 3


def test_finished_work_is_not_listed(env):
    project, shared, _private = _running_project(env)
    with projects_db.connect_closing() as conn:
        conn.execute("UPDATE project_runs SET status = 'done'")
        conn.commit()
    with kanban_db.connect_closing() as bconn:
        bconn.execute("UPDATE tasks SET status = 'done'")
        bconn.commit()
    assert act.project_items(OWNER, set()) == []


def _held_run(env, card_status, block_kind=None):
    """An active project whose run's only card is in ``card_status``."""
    project = _create(env)
    _activate(env, project)
    with projects_db.connect_closing() as conn:
        run = projects_db.open_project_run(
            conn, project_id=project["id"], trigger="manual", profile="default"
        )
    with kanban_db.connect_closing() as bconn:
        card = kanban_db.create_task(bconn, title="Step", project_id=project["id"])
        bconn.execute(
            "UPDATE tasks SET status = ?, block_kind = ? WHERE id = ?",
            (card_status, block_kind, card),
        )
        bconn.commit()
    with projects_db.connect_closing() as conn:
        projects_db.link_run_card(conn, run["id"], card, step_key="step")
    return project


def test_a_run_blocked_on_a_person_is_dropped(env):
    _held_run(env, "blocked", "needs_input")
    assert act.project_items(OWNER, set()) == []


def test_a_run_held_at_a_review_checkpoint_is_dropped(env, monkeypatch):
    from hermes_cli import projects_run

    _held_run(env, "triage")
    items = act.project_items(OWNER, set())
    assert len(items) == 1 and items[0]["kind"] == "project" and items[0]["status"] == "running"
    monkeypatch.setattr(
        projects_run, "checkpoint_wait_info", lambda *a, **k: {"checkpoint_step_key": "review"}
    )
    assert act.project_items(OWNER, set()) == []


def _marker(cron_dir, job_id, name):
    d = cron_dir / "running"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{job_id}.json").write_text(json.dumps({
        "job_id": job_id, "name": name, "started_at": time.time(),
        "pid": os.getpid(), "host": socket.gethostname(),
    }))


def test_cron_jobs_visible_to_admins_or_through_a_readable_project(env, tmp_path):
    project = _create(env)
    _activate(env, project)
    with projects_db.connect_closing() as conn:
        conn.execute(
            "UPDATE projects SET cron_job_id = 'job-p' WHERE id = ?", (project["id"],)
        )
        conn.commit()
    cron_dir = tmp_path / "cron"
    _marker(cron_dir, "job-p", "Project digest")
    _marker(cron_dir, "job-x", "Operator backup")
    dirs = [("default", cron_dir)]

    assert _names(act.cron_items(OWNER, set(), dirs)) == [
        ("cron", "Operator backup"), ("cron", "Project digest"),
    ]
    assert len(act.cron_items(ADMIN, set(), dirs)) == 2

    assert act.cron_items(MEMBER_P, set(), dirs) == []
    _member(project["id"], "ada", "member")
    [row] = act.cron_items(MEMBER_P, set(), dirs)
    assert row["name"] == "Project digest"
    assert row["href"] == f"/projects/{project['slug']}"
    assert row["id"] == "default:job-p" and row["profile"] == "default"


# ---------------------------------------------------------------------------
# Scheduled: the landing "Scheduled N" button
# ---------------------------------------------------------------------------


def _schedule(project_id, job_id, next_run_at=None):
    with projects_db.connect_closing() as conn:
        conn.execute(
            "UPDATE projects SET cron_job_id = ?, next_run_at = ? WHERE id = ?",
            (job_id, next_run_at, project_id),
        )
        conn.commit()


def _scheduled_card(project_id, title, **kw):
    with kanban_db.connect_closing() as bconn:
        task = kanban_db.create_task(bconn, title=title, project_id=project_id, **kw)
        bconn.execute("UPDATE tasks SET status = 'scheduled' WHERE id = ?", (task,))
        bconn.commit()
    return task


def _counts(summary):
    return (summary["projects"], summary["cards"], summary["cron_jobs"], summary["total"])


def test_scheduled_projects_count_only_readable_active_schedules(env):
    readable = _create(env, body={"goal": "Weekly report for the team", "visibility": "shared"})
    private = _create(env, body={"goal": "Mallory's private digest", "visibility": "private"})
    archived = _create(env, body={"goal": "An archived schedule"})
    paused = _create(env, body={"goal": "A paused schedule"})
    unscheduled = _create(env, body={"goal": "No schedule at all"})
    for project in (readable, private, archived, paused, unscheduled):
        _activate(env, project)
    _schedule(readable["id"], "job-r", 1_800_000_500)
    _schedule(private["id"], "job-m", 1_800_000_100)
    _schedule(archived["id"], "job-a", 1_800_000_000)
    _schedule(paused["id"], "job-p", 1_800_000_000)
    with projects_db.connect_closing() as conn:
        conn.execute("UPDATE projects SET archived = 1 WHERE id = ?", (archived["id"],))
        conn.execute("UPDATE projects SET status = 'paused' WHERE id = ?", (paused["id"],))
        conn.commit()

    _member(readable["id"], "ada", "member")
    member = act.scheduled_summary(MEMBER_P, set(), job_dirs=[])
    assert _counts(member) == (1, 0, 0, 1)
    assert member["next_run_at"] == 1_800_000_500

    # Shared-read through an enrolment in the project's profile counts too;
    # a private project never does.
    assert act.scheduled_summary(STRANGER, set(), job_dirs=[])["projects"] == 0
    assert act.scheduled_summary(STRANGER, {"default"}, job_dirs=[])["projects"] == 1

    owner = act.scheduled_summary(OWNER, set(), job_dirs=[])
    assert _counts(owner) == (2, 0, 0, 2)
    assert owner["next_run_at"] == 1_800_000_100


def test_scheduled_cards_count_on_their_own_board_and_respect_privacy(env, tmp_path, monkeypatch):
    # Real per-board databases, so a card on a foreign board is a separate row.
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path / "kanban-home"))
    project = _create(env)
    _activate(env, project)
    _scheduled_card(project["id"], "Parked until Friday")
    _scheduled_card(
        project["id"], "Mallory's parked card",
        owner_user_id="mallory", visibility="private:mallory",
    )
    kanban_db.create_board("elsewhere")
    with kanban_db.connect_closing(board="elsewhere") as bconn:
        stray = kanban_db.create_task(bconn, title="Wrong board", project_id=project["id"])
        bconn.execute("UPDATE tasks SET status = 'scheduled' WHERE id = ?", (stray,))
        bconn.commit()

    assert _counts(act.scheduled_summary(OWNER, set(), job_dirs=[])) == (0, 2, 0, 2)
    _member(project["id"], "ada", "member")
    assert _counts(act.scheduled_summary(MEMBER_P, set(), job_dirs=[])) == (0, 1, 0, 1)
    assert act.scheduled_summary(STRANGER, set(), job_dirs=[])["cards"] == 0
    mallory = Principal(user_id="mallory", display="M", role="member")  # type: ignore[arg-type]
    _member(project["id"], "mallory", "member")
    assert act.scheduled_summary(mallory, set(), job_dirs=[])["cards"] == 2


def _jobs_file(cron_dir, jobs):
    cron_dir.mkdir(parents=True, exist_ok=True)
    (cron_dir / "jobs.json").write_text(json.dumps({"jobs": jobs}))


def test_standalone_cron_jobs_count_for_admins_only(env, tmp_path):
    project = _create(env)
    _activate(env, project)
    _schedule(project["id"], "job-p", 1_800_000_900)
    default_dir, work_dir = tmp_path / "cron-default", tmp_path / "cron-work"
    _jobs_file(default_dir, [
        {"id": "job-p", "name": "Project digest", "enabled": True,
         "next_run_at": "2027-02-01T08:00:00+00:00"},
        {"id": "job-x", "name": "Nightly backup", "enabled": True,
         "next_run_at": "2027-02-01T02:00:00+00:00"},
        {"id": "job-off", "name": "Disabled", "enabled": False,
         "next_run_at": "2027-01-01T00:00:00+00:00"},
    ])
    _jobs_file(work_dir, [{"id": "job-w", "name": "Work sync"}])
    dirs = [("default", default_dir), ("work", work_dir)]

    admin = act.scheduled_summary(ADMIN, set(), job_dirs=dirs)
    assert _counts(admin) == (1, 0, 2, 3)
    assert admin["next_run_at"] == 1_800_000_900  # sooner than the backup
    _schedule(project["id"], "job-p", None)
    assert act.scheduled_summary(OWNER, set(), job_dirs=dirs)["next_run_at"] == int(
        datetime.fromisoformat("2027-02-01T02:00:00+00:00").timestamp()
    )

    _member(project["id"], "ada", "member")
    assert _counts(act.scheduled_summary(MEMBER_P, set(), job_dirs=dirs)) == (1, 0, 0, 1)


def test_cron_job_dirs_finds_every_profile_store(tmp_path, monkeypatch):
    from hermes_cli import profiles as profiles_mod

    default_home, root = tmp_path / "home", tmp_path / "home" / "profiles"
    _jobs_file(default_home / "cron", [])
    _jobs_file(root / "work" / "cron", [])
    (root / "empty" / "cron").mkdir(parents=True)
    monkeypatch.setattr(profiles_mod, "get_profile_dir", lambda name: default_home)
    monkeypatch.setattr(profiles_mod, "_get_profiles_root", lambda: root)
    assert act.cron_job_dirs() == [
        ("default", default_home / "cron"), ("work", root / "work" / "cron"),
    ]


def test_unreadable_jobs_file_counts_nothing(tmp_path):
    (tmp_path / "jobs.json").write_text("{not json")
    assert act._read_jobs(tmp_path) == []
    (tmp_path / "jobs.json").write_text(json.dumps([{"id": "a"}, "junk"]))
    assert act._read_jobs(tmp_path) == [{"id": "a"}]


class _FakeDB:
    def __init__(self, owners, titles):
        self.owners, self.titles, self.closed = owners, titles, False

    def session_owner_user_id(self, sid):
        return self.owners.get(sid)

    def get_session_title(self, sid):
        return self.titles.get(sid)

    def close(self):
        self.closed = True


def test_chats_are_scoped_to_their_owner():
    db = _FakeDB({"s-ada": "ada", "s-eve": "eve"}, {"s-ada": "Ada's chat"})
    runs = [
        {"session_id": "s-ada", "profile": None, "started_at": 100.0},
        {"session_id": "s-eve", "profile": None, "started_at": 200.0},
    ]
    member = act.chat_items(runs, "ada", lambda p: db)
    assert [(i["id"], i["name"]) for i in member] == [("s-ada", "Ada's chat")]
    assert member[0]["href"] == "/chat?session=s-ada"
    assert member[0]["started_at"] == 100.0
    assert db.closed

    everyone = act.chat_items(runs, None, lambda p: db)
    assert sorted(i["id"] for i in everyone) == ["s-ada", "s-eve"]
    assert next(i for i in everyone if i["id"] == "s-eve")["name"] == "Chat"


def test_named_profile_chat_links_carry_the_profile():
    db = _FakeDB({}, {})
    [row] = act.chat_items(
        [{"session_id": "s1", "profile": "work", "started_at": 1.0}], None, lambda p: db
    )
    assert row["href"] == "/chat?session=s1&profile=work"
    assert row["profile"] == "work"


class _LineageDB(_FakeDB):
    def __init__(self, owners, titles, sessions):
        super().__init__(owners, titles)
        self.sessions = sessions

    def get_session(self, sid):
        return self.sessions.get(sid)


def test_project_chat_folds_into_project_chip(env):
    """Running project chats fold into their project's chip (with count and
    earliest started_at); non-project chats stay kind 'chat'."""
    project = _create(env)
    with projects_db.connect_closing() as conn:
        projects_db.add_project_link(
            conn, project_id=project["id"], kind="conversation", profile="default",
            ref="s-group", label="project group chat",
        )
        projects_db.add_project_link(
            conn, project_id=project["id"], kind="conversation", profile="default",
            ref="s-mine", label="project chat",
        )
    db = _LineageDB({}, {}, {
        "s-tip": {"parent_session_id": "s-group"},
        "s-group": {"end_reason": "compression"},
        "s-branch": {"parent_session_id": "s-mine"},
        "s-mine": {"end_reason": "branched"},
    })
    runs = [
        {"session_id": "s-group", "profile": None, "started_at": 20.0},
        {"session_id": "s-mine", "profile": None, "started_at": 10.0},
        {"session_id": "s-tip", "profile": None, "started_at": 30.0},
        {"session_id": "s-branch", "profile": None, "started_at": 40.0},
        {"session_id": "s-plain", "profile": None, "started_at": 50.0},
    ]
    items = act.chat_items(runs, None, lambda p: db)
    by_id = {i["id"]: i for i in items}
    assert set(by_id) == {project["id"], "s-branch", "s-plain"}
    proj_item = by_id[project["id"]]
    assert proj_item["kind"] == "project"
    assert proj_item["href"] == f"/projects/{project['slug']}"
    assert proj_item["count"] == 3
    assert proj_item["started_at"] == 10.0
    assert by_id["s-branch"]["kind"] == "chat"
    assert by_id["s-branch"]["href"] == "/chat?session=s-branch"
    assert by_id["s-plain"]["kind"] == "chat"
    assert by_id["s-plain"]["href"] == "/chat?session=s-plain"


def test_finalize_orders_newest_first_and_bounds():
    items = [act._item("chat", str(i), "c", float(i), None, None, "running") for i in range(80)]
    out = act.finalize(items)
    assert len(out) == act.MAX_ITEMS
    assert out[0]["id"] == "79"


# ---------------------------------------------------------------------------
# The HTTP route: live chat turns from the in-memory registry
# ---------------------------------------------------------------------------


@pytest.fixture
def route(tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    import hermes_state

    monkeypatch.setattr(hermes_state, "DEFAULT_DB_PATH", tmp_path / "state.db")
    from hermes_cli import web_server
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    state = {"actor": SimpleNamespace(user_id="leo", role="owner", is_owner=True,
                                      private_visibility="private:leo")}

    async def _principal(request, *, allow_as=False):
        return state["actor"]

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _principal)
    monkeypatch.setattr(act, "project_items", lambda *a, **k: [])
    monkeypatch.setattr(act, "cron_dirs", lambda: [])
    c = TestClient(app)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    db = hermes_state.SessionDB()
    db.create_session("s-ada", "web", user_id="ada")
    db.create_session("s-eve", "web", user_id="eve")
    db.set_session_title("s-ada", "Plan the launch")
    db.close()
    web_server._CHAT_RUNS.update({
        "r1": {"session_id": "s-ada", "done": False, "profile": None, "started_at": 50.0},
        "r2": {"session_id": "s-eve", "done": False, "profile": None, "started_at": 60.0},
        "r3": {"session_id": "s-ada", "done": True, "profile": None, "started_at": 10.0},
    })
    yield c, state
    for k in ("r1", "r2", "r3"):
        web_server._CHAT_RUNS.pop(k, None)


def test_route_lists_live_turns_scoped_by_role(route):
    client, state = route
    body = client.get("/api/activity/running").json()
    assert [(i["id"], i["started_at"]) for i in body] == [("s-eve", 60.0), ("s-ada", 50.0)]

    state["actor"] = SimpleNamespace(user_id="ada", role="member", is_owner=False,
                                     private_visibility="private:ada")
    body = client.get("/api/activity/running").json()
    assert body == [{
        "kind": "chat", "id": "s-ada", "name": "Plan the launch", "started_at": 50.0,
        "href": "/chat?session=s-ada", "profile": None, "status": "running",
        "owner_user_id": "ada",
    }]


def test_route_requires_the_session_token(route):
    from starlette.testclient import TestClient
    from hermes_cli.web_server import app

    assert TestClient(app).get("/api/activity/running").status_code == 401


def test_route_lists_nothing_without_the_multi_user_datastore(route, monkeypatch):
    """No datastore → no principal to scope by: fail closed (empty), never
    fall back to an all-seeing view."""
    from hermes_cli import web_server

    client, _state = route

    async def _unconfigured(request, *, allow_as=False):
        raise web_server._CommsNotConfigured("multi user datastore not configured")

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _unconfigured)
    res = client.get("/api/activity/running")
    assert res.status_code == 200
    assert res.json() == []


def test_scheduled_route_counts_for_the_caller(route, monkeypatch):
    from hermes_cli import projects_api

    client, state = route
    seen = []

    def _summary(principal, enrolled):
        seen.append((principal.user_id, set(enrolled)))
        return {"total": 3, "projects": 1, "cards": 2, "cron_jobs": 0, "next_run_at": 99}

    async def _enrolled(user_id):
        return {"work"}

    monkeypatch.setattr(act, "scheduled_summary", _summary)
    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    res = client.get("/api/activity/scheduled")
    assert res.status_code == 200
    assert res.json() == {"total": 3, "projects": 1, "cards": 2, "cron_jobs": 0, "next_run_at": 99}

    state["actor"] = SimpleNamespace(user_id="ada", role="member", is_owner=False,
                                     private_visibility="private:ada")
    client.get("/api/activity/scheduled")
    # The owner reads box-wide; a member through their enrolments.
    assert seen == [("leo", set()), ("ada", {"work"})]


def test_scheduled_route_requires_the_session_token(route):
    from starlette.testclient import TestClient
    from hermes_cli.web_server import app

    assert TestClient(app).get("/api/activity/scheduled").status_code == 401


def test_scheduled_route_counts_nothing_without_the_multi_user_datastore(route, monkeypatch):
    from hermes_cli import web_server

    client, _state = route

    async def _unconfigured(request, *, allow_as=False):
        raise web_server._CommsNotConfigured("multi user datastore not configured")

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _unconfigured)
    res = client.get("/api/activity/scheduled")
    assert res.status_code == 200
    assert res.json() == {
        "total": 0, "projects": 0, "cards": 0, "cron_jobs": 0, "next_run_at": None,
        "paused": 0, "items": [], "items_truncated": False,
    }


def test_route_signed_in_owner_opens_on_just_me(route, monkeypatch):
    """"Whose data" (FG-38): the owner sees others' running chats only by option."""
    from hermes_cli import web_server

    client, _state = route
    monkeypatch.setattr(web_server, "_comms_session_subject", lambda request: "leo")
    assert client.get("/api/activity/running").json() == []
    body = client.get("/api/activity/running?owners=leo,eve").json()
    assert [(i["id"], i["owner_user_id"]) for i in body] == [("s-eve", "eve")]


def test_a_running_standalone_job_is_its_owner_s(env, tmp_path):
    # The live marker carries no owner; the job record does.
    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [{"id": "job-a", "name": "Ada's digest", "owner_user_id": "ada"}])
    _marker(cron_dir, "job-a", "Ada's digest")
    dirs = [("default", cron_dir)]
    [row] = act.cron_items(MEMBER_P, set(), dirs, mine="ada")
    assert row["owner_user_id"] == "ada"
    assert act.cron_items(MEMBER_P, set(), dirs, mine="sam") == []


def test_a_widened_schedule_counts_only_the_picked_people(env, tmp_path):
    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [
        {"id": "job-l", "name": "Mine", "enabled": True, "owner_user_id": "leo"},
        {"id": "job-a", "name": "Ada's", "enabled": True, "owner_user_id": "ada"},
        {"id": "job-s", "name": "Sam's", "enabled": True, "owner_user_id": "sam"},
    ])
    dirs = [("default", cron_dir)]
    everyone = _counts(act.scheduled_summary(OWNER, set(), job_dirs=dirs))
    picked = _counts(act.scheduled_summary(
        OWNER, set(), job_dirs=dirs, mine="leo", owners={"ada"},
    ))
    assert everyone[2] == 3 and picked[2] == 2


# -- every running thing counts; waiting is unfinished project work ----------


def test_a_running_card_outside_any_project_is_listed(env):
    with kanban_db.connect_closing() as bconn:
        card = kanban_db.create_task(bconn, title="Quick task")
        bconn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (card,))
        bconn.commit()
    items = act.project_items(OWNER, set())
    row = next(i for i in items if i["id"] == card)
    assert (row["kind"], row["status"], row["href"]) == ("card", "running", None)


def test_a_run_whose_card_is_at_work_is_not_counted_twice(env):
    _held_run(env, "running")
    items = act.project_items(OWNER, set())
    assert len(items) == 1
    assert items[0]["kind"] == "project"
    assert items[0]["status"] == "running"
    assert items[0]["count"] == 1


def test_a_run_between_cards_is_dropped(env):
    _held_run(env, "done")
    assert act.project_items(OWNER, set()) == []


def test_a_run_with_a_card_about_to_start_is_running(env):
    _held_run(env, "ready")
    items = act.project_items(OWNER, set())
    assert len(items) == 1
    assert items[0]["kind"] == "project"
    assert items[0]["status"] == "running"
    assert items[0]["count"] == 1


def test_a_held_project_card_outside_a_run_is_dropped(env):
    project = _create(env)
    _activate(env, project)
    with kanban_db.connect_closing() as bconn:
        card = kanban_db.create_task(bconn, title="Sign the contract", project_id=project["id"])
        bconn.execute("UPDATE tasks SET status = 'blocked' WHERE id = ?", (card,))
        bconn.commit()
    assert act.project_items(OWNER, set()) == []
    assert act.project_items(STRANGER, set()) == []


def test_a_held_card_of_an_open_run_is_dropped(env):
    _held_run(env, "blocked", "needs_input")
    assert act.project_items(OWNER, set()) == []


def test_merge_items_combines_project_work_across_sources():
    merged = act.merge_items([
        act._item("project", "p1", "Market research", 200.0, "/projects/mr", "default", "running", "leo", count=1),
        act._item("project", "p1", "Market research", 100.0, "/projects/mr", "default", "running", "leo", count=2),
        act._item("chat", "s1", "Quick chat", 150.0, "/chat?session=s1", None, "running", "leo"),
    ])
    by_key = {(i["kind"], i["id"]): i for i in merged}
    assert by_key[("project", "p1")]["count"] == 3
    assert by_key[("project", "p1")]["started_at"] == 100.0
    assert ("chat", "s1") in by_key


def test_site_sync_items_respects_access_and_owners(monkeypatch):
    import asyncio
    from hermes_cli import site_sources as ss
    from hermes_cli.access import personal_view

    site_leo = SimpleNamespace(
        id="site-1", slug="acme", name="Acme Portal", profile="default", owner_user_id="leo",
    )
    site_eve = SimpleNamespace(
        id="site-2", slug="beta", name="Beta Portal", profile="default", owner_user_id="eve",
    )
    site_granted = SimpleNamespace(
        id="site-3", slug="gamma", name="Gamma Portal", profile="default", owner_user_id="sam",
    )

    async def _list_sites(*, profile=None, db=None):
        return [site_leo, site_eve, site_granted]

    async def _grants_of(user_id, *, db=None):
        return {"site-3": "read"} if user_id == "ada" else {}

    async def _list_running_runs(site, *, limit=10, db=None):
        return [
            {"id": f"run-{site.id}", "status": "running", "started_at": "2026-11-10T12:00:00Z"},
        ]

    monkeypatch.setattr(ss, "list_sites", _list_sites)
    monkeypatch.setattr(ss, "grants_of", _grants_of)
    monkeypatch.setattr(ss, "list_running_runs", _list_running_runs)
    monkeypatch.setattr(ss, "current_profile", lambda: "default")

    # Owner in personal view ("Just me"): only own site
    just_me = asyncio.run(act.site_sync_items(OWNER, reader=personal_view(OWNER), others=set()))
    assert len(just_me) == 1
    assert just_me[0]["kind"] == "site_sync"
    assert just_me[0]["name"] == "Acme Portal"
    assert just_me[0]["href"] == "/sites/site-1?tab=runs"
    assert just_me[0]["started_at"] == datetime(2026, 11, 10, 12, 0, 0, tzinfo=__import__("datetime").timezone.utc).timestamp()

    # Owner widened with owners={eve}: sees own + eve's
    widened = asyncio.run(act.site_sync_items(OWNER, reader=personal_view(OWNER), others={"eve"}))
    assert sorted(i["name"] for i in widened) == ["Acme Portal", "Beta Portal"]

    # Member ada: sees only site granted to ada
    ada_items = asyncio.run(act.site_sync_items(MEMBER_P, reader=personal_view(MEMBER_P), others=set()))
    assert [i["name"] for i in ada_items] == ["Gamma Portal"]


def test_triage_turns_are_their_owner_s(tmp_path):
    from hermes_cli import triage_agent

    marker = triage_agent._mark_running(tmp_path, "email", "triage_email_1", "bob")
    assert marker is not None and marker.exists()
    dirs = [("default", tmp_path / triage_agent.RUNNING_DIR)]
    assert [i["name"] for i in act.triage_items(dirs, False, "bob")] == ["Email triage"]
    assert act.triage_items(dirs, False, "carol") == []
    assert len(act.triage_items(dirs, True, "carol")) == 1
    assert act.triage_items(dirs, True, "carol", whose={"carol"}) == []


def test_a_triage_turn_clears_its_marker(tmp_path, monkeypatch):
    from hermes_cli import profiles, triage_agent

    seen = []

    def runner(prompt, **kw):
        seen.append(triage_agent.list_running_triage(tmp_path / triage_agent.RUNNING_DIR))
        return '{"action": "ignore"}'

    monkeypatch.setattr(profiles, "profile_exists", lambda name: True)
    monkeypatch.setattr(profiles, "get_profile_dir", lambda name: tmp_path)
    monkeypatch.setattr(triage_agent, "_resolve_owner", lambda home, owner: None)
    monkeypatch.setattr(triage_agent, "build_triage_prompt", lambda *a, **k: "p")
    triage_agent.run_profile_triage(
        "email", {"id": "m1"}, profile="default", owner_user_id="bob", runner=runner,
    )
    assert len(seen) == 1 and len(seen[0]) == 1
    assert triage_agent.list_running_triage(tmp_path / triage_agent.RUNNING_DIR) == []


def test_a_dead_triage_writer_is_not_running(tmp_path):
    from hermes_cli import triage_agent

    d = tmp_path / triage_agent.RUNNING_DIR
    d.mkdir(parents=True)
    (d / "x.json").write_text(json.dumps({
        "id": "x", "started_at": time.time(), "pid": 999_999_999,
        "host": socket.gethostname(),
    }))
    assert triage_agent.list_running_triage(d) == []


def test_folder_syncs_list_while_they_run(monkeypatch):
    import asyncio

    from hermes_cli import folder_links

    link = folder_links.FolderLink(
        id="l1", owner_user_id="bob", source_kind="box", source_id="/x", label="Tenders",
        project_id=None,
    )
    during = []

    async def fake(rag, principal, link, *, limit):
        during.append(act.sync_items(False, "bob"))
        return {}

    monkeypatch.setattr(folder_links, "_sync_link", fake)
    asyncio.run(folder_links.sync_link(None, None, link))
    assert [i["name"] for i in during[0]] == ["Sync · Tenders"]
    assert act.sync_items(False, "carol") == [] and act.sync_items(True, "bob") == []


def test_the_install_owner_s_own_view_counts_jobs_with_no_owner(env, tmp_path):
    """A job with no ``owner_user_id`` runs as the install owner (pre-FG-38
    jobs, sessionless creates), so it is theirs in the "just me" view."""
    from hermes_cli.access import personal_view

    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [
        {"id": "job-u", "name": "Daily report", "enabled": True},
        {"id": "job-a", "name": "Ada's", "enabled": True, "owner_user_id": "ada"},
    ])
    _marker(cron_dir, "job-u", "Daily report")
    dirs = [("default", cron_dir)]
    me = OWNER.user_id

    own = act.scheduled_summary(personal_view(OWNER), set(), job_dirs=dirs, mine=me,
                                owns_unowned=True)
    assert own["cron_jobs"] == 1 and own["total"] == 1
    widened = act.scheduled_summary(OWNER, set(), job_dirs=dirs, mine=me, owners={"ada"},
                                    owns_unowned=True)
    assert widened["cron_jobs"] == 2
    [row] = act.cron_items(personal_view(OWNER), set(), dirs, mine=me, owns_unowned=True)
    assert row["name"] == "Daily report"

    # Anyone else's own view still leaves the box's jobs out.
    assert act.scheduled_summary(personal_view(ADMIN), set(), job_dirs=dirs,
                                 mine=ADMIN.user_id)["cron_jobs"] == 0
    assert act.cron_items(personal_view(ADMIN), set(), dirs, mine=ADMIN.user_id) == []


def test_scheduled_route_gives_the_owner_the_box_s_unowned_jobs(route, monkeypatch):
    from hermes_cli import projects_api, web_server

    client, state = route
    seen = []

    def _summary(principal, enrolled, job_dirs=None, mine=None, owners=None,
                 personal=None, owns_unowned=False):
        seen.append((mine, owns_unowned))
        return {"total": 0, "projects": 0, "cards": 0, "cron_jobs": 0, "next_run_at": None}

    async def _enrolled(user_id):
        return set()

    monkeypatch.setattr(act, "scheduled_summary", _summary)
    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    monkeypatch.setattr(web_server, "_comms_session_subject", lambda request: "leo")
    assert client.get("/api/activity/scheduled").status_code == 200
    state["actor"] = SimpleNamespace(user_id="ann", role="admin", is_owner=False,
                                     private_visibility="private:ann")
    client.get("/api/activity/scheduled")
    assert seen == [("leo", True), ("ann", False)]


# ---------------------------------------------------------------------------
# Scheduled items contract (GET /api/activity/scheduled items / items_truncated)
# ---------------------------------------------------------------------------

_SCHEDULED_ITEM_KEYS = {
    "kind",
    "id",
    "name",
    "schedule",
    "next_run_at",
    "profile",
    "owner_user_id",
    "owner_name",
    "project_id",
    "last_run_at",
    "last_status",
    "state",
    "paused_at",
    "paused_reason",
}


def test_scheduled_items_match_counts_and_carry_contract_fields(env, tmp_path):
    project = _create(env, body={"goal": "Weekly team digest", "visibility": "shared"})
    _activate(env, project)
    with projects_db.connect_closing() as conn:
        conn.execute(
            "UPDATE projects SET cron_job_id = ?, schedule = ?, next_run_at = ? WHERE id = ?",
            ("job-proj", "every Monday at 09:00", 1_800_000_500, project["id"]),
        )
        conn.commit()
    card_id = _scheduled_card(
        project["id"], "Draft intro", assignee="writer", owner_user_id="ada",
    )
    cron_dir = tmp_path / "cron-work"
    _jobs_file(cron_dir, [
        {
            "id": "job-proj", "name": "Linked project job", "enabled": True,
            "schedule_display": "every Monday at 09:00",
            "next_run_at": "2027-02-01T09:00:00+00:00",
        },
        {
            "id": "job-1", "name": "Nightly backup", "enabled": True,
            "schedule_display": "daily 02:00",
            "next_run_at": "2027-02-01T02:00:00+00:00",
            "last_run_at": "2027-01-31T02:00:00+00:00",
            "last_status": "ok",
            "owner_user_id": "leo",
        },
        {
            "id": "job-noname", "enabled": True,
            "schedule": {"display": "every 6h"},
            "last_status": "skipped",
        },
    ])

    summary = act.scheduled_summary(OWNER, set(), job_dirs=[("work", cron_dir)])
    assert _counts(summary) == (1, 1, 2, 4)
    assert summary["items_truncated"] is False
    assert len(summary["items"]) == summary["total"]
    for item in summary["items"]:
        assert set(item.keys()) == _SCHEDULED_ITEM_KEYS

    by_key = {(i["kind"], i["id"]): i for i in summary["items"]}
    assert ("job", "job-proj") not in by_key  # linked job is under project, not duplicated

    proj_item = by_key[("project", project["id"])]
    assert proj_item["name"] == project["name"]
    assert proj_item["schedule"] == "every Monday at 09:00"
    assert proj_item["next_run_at"] == 1_800_000_500
    assert proj_item["profile"] == "default"
    assert proj_item["project_id"] == project["id"]
    assert proj_item["last_run_at"] is None and proj_item["last_status"] is None

    card_item = by_key[("card", card_id)]
    assert card_item["name"] == "Draft intro"
    assert card_item["schedule"] is None
    assert card_item["next_run_at"] is None
    assert card_item["profile"] == "writer"
    assert card_item["owner_user_id"] == "ada"
    assert card_item["project_id"] == project["id"]

    job_item = by_key[("job", "job-1")]
    assert job_item["name"] == "Nightly backup"
    assert job_item["schedule"] == "daily 02:00"
    assert job_item["next_run_at"] == int(
        datetime.fromisoformat("2027-02-01T02:00:00+00:00").timestamp()
    )
    assert job_item["last_run_at"] == int(
        datetime.fromisoformat("2027-01-31T02:00:00+00:00").timestamp()
    )
    assert job_item["last_status"] == "ok"
    assert job_item["profile"] == "work"
    assert job_item["owner_user_id"] == "leo"
    assert job_item["project_id"] is None

    fallback_job = by_key[("job", "job-noname")]
    assert fallback_job["name"] == "job-noname"
    assert fallback_job["schedule"] == "every 6h"
    assert fallback_job["last_status"] is None


def test_scheduled_items_scoping_never_leaks_other_users_schedules(env, tmp_path):
    shared_proj = _create(env, body={"goal": "Team sync", "visibility": "shared"})
    private_proj = _create(env, body={"goal": "Secret exec plan", "visibility": "private"})
    for p in (shared_proj, private_proj):
        _activate(env, p)
    _schedule(shared_proj["id"], "job-shared", 1_800_000_200)
    _schedule(private_proj["id"], "job-secret", 1_800_000_100)
    _scheduled_card(shared_proj["id"], "Shared card")
    _scheduled_card(
        shared_proj["id"], "Mallory's secret card",
        owner_user_id="mallory", visibility="private:mallory",
    )
    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [
        {"id": "job-leo", "name": "Leo's private cron", "enabled": True, "owner_user_id": "leo"},
        {"id": "job-ada", "name": "Ada's cron", "enabled": True, "owner_user_id": "ada"},
        {"id": "job-sam", "name": "Sam's cron", "enabled": True, "owner_user_id": "sam"},
    ])
    dirs = [("default", cron_dir)]

    _member(shared_proj["id"], "ada", "member")
    member = act.scheduled_summary(MEMBER_P, set(), job_dirs=dirs)
    member_names = {i["name"] for i in member["items"]}
    assert len(member["items"]) == member["total"] == 2
    assert shared_proj["name"] in member_names
    assert "Shared card" in member_names
    assert private_proj["name"] not in member_names
    assert "Mallory's secret card" not in member_names
    assert "Leo's private cron" not in member_names
    assert "Sam's cron" not in member_names

    # Widened "Whose data" for a non-admin member (e.g. role_reads picking a viewer):
    # members must still never see another user's standalone cron jobs.
    member_widened = act.scheduled_summary(
        MEMBER_P, set(), job_dirs=dirs, mine="ada", owners={"sam"},
    )
    member_widened_job_ids = {i["id"] for i in member_widened["items"] if i["kind"] == "job"}
    assert member_widened_job_ids == {"job-ada"}
    assert "Sam's cron" not in {i["name"] for i in member_widened["items"]}

    # Widened "Whose data" for owner with picked={ada}: Leo's + Ada's jobs, never Sam's.
    widened = act.scheduled_summary(
        OWNER, set(), job_dirs=dirs, mine="leo", owners={"ada"},
    )
    widened_job_ids = {i["id"] for i in widened["items"] if i["kind"] == "job"}
    assert widened_job_ids == {"job-leo", "job-ada"}
    assert len(widened["items"]) == widened["total"]


def test_scheduled_items_sort_soonest_first_nulls_last_then_name(env, tmp_path):
    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [
        {"id": "j-null-z", "name": "Zebra no time", "enabled": True},
        {"id": "j-late", "name": "Alpha late", "enabled": True,
         "next_run_at": "2027-02-02T10:00:00+00:00"},
        {"id": "j-tie-b", "name": "Beta tie", "enabled": True,
         "next_run_at": "2027-02-01T10:00:00+00:00"},
        {"id": "j-tie-a", "name": "Alpha tie", "enabled": True,
         "next_run_at": "2027-02-01T10:00:00+00:00"},
        {"id": "j-null-a", "name": "Alpha no time", "enabled": True},
    ])
    summary = act.scheduled_summary(OWNER, set(), job_dirs=[("default", cron_dir)])
    assert [i["id"] for i in summary["items"]] == [
        "j-tie-a",
        "j-tie-b",
        "j-late",
        "j-null-a",
        "j-null-z",
    ]
    assert summary["next_run_at"] == summary["items"][0]["next_run_at"]


def test_scheduled_items_truncate_at_50_keeping_soonest(env, tmp_path):
    cron_dir = tmp_path / "cron"
    base = 1_800_000_000
    jobs_50 = [
        {"id": f"job-{n:02d}", "name": f"Job {n:02d}", "enabled": True,
         "next_run_at": datetime.fromtimestamp(base + n * 60).isoformat() + "+00:00"}
        for n in range(50)
    ]
    _jobs_file(cron_dir, jobs_50)
    exact = act.scheduled_summary(OWNER, set(), job_dirs=[("default", cron_dir)])
    assert exact["total"] == 50
    assert exact["items_truncated"] is False
    assert len(exact["items"]) == 50

    jobs_55 = jobs_50 + [
        {"id": f"job-{n:02d}", "name": f"Job {n:02d}", "enabled": True,
         "next_run_at": datetime.fromtimestamp(base + n * 60).isoformat() + "+00:00"}
        for n in range(50, 53)
    ] + [
        {"id": "job-null-1", "name": "Unscheduled 1", "enabled": True},
        {"id": "job-null-2", "name": "Unscheduled 2", "enabled": True},
    ]
    _jobs_file(cron_dir, list(reversed(jobs_55)))
    over = act.scheduled_summary(OWNER, set(), job_dirs=[("default", cron_dir)])
    assert over["total"] == 55
    assert over["cron_jobs"] == 55
    assert over["items_truncated"] is True
    assert len(over["items"]) == 50
    assert [i["id"] for i in over["items"]] == [f"job-{n:02d}" for n in range(50)]


def test_unowned_jobs_carry_install_owner_id_only_for_owner(env, tmp_path):
    from hermes_cli.access import personal_view

    cron_dir = tmp_path / "cron"
    _jobs_file(cron_dir, [
        {"id": "job-unowned", "name": "Box heartbeat", "enabled": True},
    ])
    dirs = [("default", cron_dir)]

    owner_view = act.scheduled_summary(
        personal_view(OWNER), set(), job_dirs=dirs, mine=OWNER.user_id, owns_unowned=True,
    )
    assert len(owner_view["items"]) == 1
    assert owner_view["items"][0]["id"] == "job-unowned"
    assert owner_view["items"][0]["owner_user_id"] == OWNER.user_id

    admin_view = act.scheduled_summary(
        personal_view(ADMIN), set(), job_dirs=dirs, mine=ADMIN.user_id, owns_unowned=False,
    )
    assert admin_view["items"] == []
    assert admin_view["total"] == 0

    member_view = act.scheduled_summary(
        personal_view(MEMBER_P), set(), job_dirs=dirs, mine=MEMBER_P.user_id, owns_unowned=False,
    )
    assert member_view["items"] == []
    assert member_view["total"] == 0


def test_busy_board_over_200_scheduled_cards_does_not_drop_readable_cards(env):
    """Over 200 scheduled cards in an unreadable project must neither undercount
    nor crowd out a newer scheduled card in a project the caller can read."""
    unreadable = _create(env, body={"goal": "Private bulk project", "visibility": "private"})
    readable = _create(env, body={"goal": "Member project", "visibility": "shared"})
    for p in (unreadable, readable):
        _activate(env, p)
    _member(readable["id"], "ada", "member")

    with kanban_db.connect_closing() as bconn:
        for i in range(205):
            bconn.execute(
                "INSERT INTO tasks (id, title, status, visibility, created_at, project_id) "
                "VALUES (?, ?, 'scheduled', 'shared', ?, ?)",
                (f"bulk-{i:03d}", f"Bulk {i:03d}", 1_700_000_000 + i, unreadable["id"]),
            )
        bconn.execute(
            "INSERT INTO tasks (id, title, status, visibility, created_at, project_id) "
            "VALUES (?, ?, 'scheduled', 'shared', ?, ?)",
            ("ada-card", "Ada's scheduled card", 1_700_001_000, readable["id"]),
        )
        bconn.commit()

    member = act.scheduled_summary(MEMBER_P, set(), job_dirs=[])
    assert _counts(member) == (0, 1, 0, 1)
    assert member["items_truncated"] is False
    assert [i["id"] for i in member["items"]] == ["ada-card"]

    owner = act.scheduled_summary(OWNER, set(), job_dirs=[])
    assert _counts(owner) == (0, 206, 0, 206)
    assert owner["items_truncated"] is True
    assert len(owner["items"]) == act.MAX_ITEMS
    assert owner["items"][0]["id"] == "ada-card"  # alphabetically before "Bulk 000"


# ---------------------------------------------------------------------------
# Paused schedules: listed after active ones, never counted as scheduled
# ---------------------------------------------------------------------------


def _iso(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat()


def _host_cron_dir(tmp_path, monkeypatch):
    """The real ``default`` profile cron store under a temp HERMES_HOME —
    where a project's attached job lives (``projects_schedule``)."""
    from hermes_cli import projects_schedule

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    cron_dir = projects_schedule._host_profile_cron_dir("default")
    assert str(cron_dir).startswith(str(tmp_path))
    return cron_dir


def test_paused_schedules_are_listed_after_active_ones_but_never_counted(
    env, tmp_path, monkeypatch,
):
    host_dir = _host_cron_dir(tmp_path, monkeypatch)
    hourly = _create(env, body={"goal": "Hourly inbox check", "visibility": "shared"})
    weekly = _create(env, body={"goal": "Weekly report", "visibility": "shared"})
    for p in (hourly, weekly):
        _activate(env, p)
    _schedule(hourly["id"], "job-hourly", 1_800_000_100)
    _schedule(weekly["id"], "job-weekly", 1_800_000_900)
    _jobs_file(host_dir, [
        {"id": "job-hourly", "name": "Hourly inbox check", "enabled": False,
         "state": "paused", "paused_at": _iso(1_799_000_000),
         "paused_reason": "paused pending your test run"},
        {"id": "job-weekly", "name": "Weekly report", "enabled": True,
         "state": "scheduled"},
    ])
    jobs_dir = tmp_path / "cron-work"
    _jobs_file(jobs_dir, [
        {"id": "job-on", "name": "Nightly backup", "enabled": True,
         "next_run_at": _iso(1_800_000_500)},
        # pause_job leaves the stale next_run_at in the store.
        {"id": "job-old", "name": "Old pause", "enabled": False, "state": "paused",
         "next_run_at": _iso(1_800_000_050),
         "paused_at": _iso(1_798_000_000), "paused_reason": "  waiting on keys  "},
        {"id": "job-new", "name": "New pause", "enabled": False, "state": "paused",
         "paused_at": _iso(1_799_500_000), "paused_reason": None},
        # A one-shot that already ran is finished, not paused.
        {"id": "job-done", "name": "Done once", "enabled": False, "state": "completed"},
        # A legacy disabled job with no state is a paused one (cron normalizes it so).
        {"id": "job-legacy", "name": "Legacy off", "enabled": False},
    ])

    summary = act.scheduled_summary(OWNER, set(), job_dirs=[("work", jobs_dir)])
    assert _counts(summary) == (1, 0, 1, 2)
    # The paused hourly project (cached 1_800_000_100) is not the next run.
    assert summary["next_run_at"] == 1_800_000_500
    assert summary["paused"] == 4
    assert summary["items_truncated"] is False
    assert len(summary["items"]) == summary["total"] + summary["paused"]

    states = [i["state"] for i in summary["items"]]
    assert states == ["active"] * 2 + ["paused"] * 4  # every active one first
    paused = summary["items"][2:]
    # Most recently paused first; no paused_at sorts last.
    assert [(i["kind"], i["id"]) for i in paused] == [
        ("job", "job-new"),
        ("project", hourly["id"]),
        ("job", "job-old"),
        ("job", "job-legacy"),
    ]
    project_item = paused[1]
    assert project_item["paused_at"] == 1_799_000_000
    assert project_item["paused_reason"] == "paused pending your test run"
    # A paused schedule never fires: no next run, even a stale stored one.
    assert all(i["next_run_at"] is None for i in paused)
    assert project_item["project_id"] == hourly["id"]
    assert paused[2]["paused_reason"] == "waiting on keys"
    assert paused[0]["paused_reason"] is None
    assert paused[3]["paused_at"] is None
    assert "job-done" not in {i["id"] for i in summary["items"]}
    for item in summary["items"][:2]:
        assert item["paused_at"] is None and item["paused_reason"] is None


def test_paused_schedules_follow_the_same_scoping_as_active_ones(env, tmp_path, monkeypatch):
    from hermes_cli.access import personal_view

    host_dir = _host_cron_dir(tmp_path, monkeypatch)
    shared = _create(env, body={"goal": "Team digest", "visibility": "shared"})
    private = _create(env, body={"goal": "Mallory's digest", "visibility": "private"})
    for p in (shared, private):
        _activate(env, p)
    _schedule(shared["id"], "job-shared")
    _schedule(private["id"], "job-private")
    paused_job = {"enabled": False, "state": "paused", "paused_at": _iso(1_799_000_000),
                  "paused_reason": "testing first"}
    _jobs_file(host_dir, [
        {"id": "job-shared", "name": "Team digest", **paused_job},
        {"id": "job-private", "name": "Mallory's digest", **paused_job},
    ])
    jobs_dir = tmp_path / "cron"
    _jobs_file(jobs_dir, [
        {"id": "job-ada", "name": "Ada's paused job", "owner_user_id": "ada", **paused_job},
        {"id": "job-sam", "name": "Sam's paused job", "owner_user_id": "sam", **paused_job},
        {"id": "job-box", "name": "Unowned paused job", **paused_job},
    ])
    dirs = [("default", jobs_dir)]

    def paused_ids(summary):
        assert summary["paused"] == len(summary["items"])
        assert summary["total"] == 0
        return {i["id"] for i in summary["items"]}

    _member(shared["id"], "ada", "member")
    # A member: paused schedules of projects they can read, and their own jobs only.
    assert paused_ids(act.scheduled_summary(MEMBER_P, set(), job_dirs=dirs)) == {shared["id"]}
    assert paused_ids(act.scheduled_summary(
        personal_view(MEMBER_P), set(), job_dirs=dirs, mine="ada",
    )) == {shared["id"], "job-ada"}
    assert paused_ids(act.scheduled_summary(
        MEMBER_P, set(), job_dirs=dirs, mine="ada", owners={"sam"},
    )) == {"job-ada"}
    assert paused_ids(act.scheduled_summary(STRANGER, set(), job_dirs=dirs)) == set()

    # The owner sees everything; the unowned job is theirs in their own view.
    assert paused_ids(act.scheduled_summary(OWNER, set(), job_dirs=dirs)) == {
        shared["id"], private["id"], "job-ada", "job-sam", "job-box",
    }
    own = act.scheduled_summary(
        personal_view(OWNER), set(), job_dirs=dirs, mine=OWNER.user_id, owns_unowned=True,
    )
    assert "job-box" in paused_ids(own)
    assert "job-sam" not in paused_ids(own)
    # An admin's own view never gets the unowned job.
    assert "job-box" not in paused_ids(act.scheduled_summary(
        personal_view(ADMIN), set(), job_dirs=dirs, mine=ADMIN.user_id,
    ))


def test_paused_items_fill_only_what_the_cap_leaves(env, tmp_path):
    cron_dir = tmp_path / "cron"
    base = 1_800_000_000
    active = [
        {"id": f"job-{n:02d}", "name": f"Job {n:02d}", "enabled": True,
         "next_run_at": _iso(base + n * 60)}
        for n in range(48)
    ]
    paused = [
        {"id": f"pause-{n}", "name": f"Paused {n}", "enabled": False, "state": "paused",
         "paused_at": _iso(base - n * 60)}
        for n in range(5)
    ]
    _jobs_file(cron_dir, paused + active)
    summary = act.scheduled_summary(OWNER, set(), job_dirs=[("default", cron_dir)])
    assert summary["total"] == summary["cron_jobs"] == 48
    assert summary["paused"] == 5
    assert summary["items_truncated"] is True
    assert len(summary["items"]) == act.MAX_ITEMS
    assert [i["id"] for i in summary["items"]] == (
        [f"job-{n:02d}" for n in range(48)] + ["pause-0", "pause-1"]
    )

    # With 50+ active schedules no paused one is listed, but it is still counted.
    more = active + [
        {"id": f"job-{n:02d}", "name": f"Job {n:02d}", "enabled": True,
         "next_run_at": _iso(base + n * 60)}
        for n in range(48, 51)
    ]
    _jobs_file(cron_dir, paused + more)
    full = act.scheduled_summary(OWNER, set(), job_dirs=[("default", cron_dir)])
    assert full["total"] == 51 and full["paused"] == 5
    assert {i["state"] for i in full["items"]} == {"active"}
    assert len(full["items"]) == act.MAX_ITEMS
