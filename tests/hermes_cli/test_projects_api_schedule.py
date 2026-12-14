"""The Projects HTTP surface — schedule, health, doctor (design §3.2,
§9.2, §12 / §17 step 5).

Behaviour contracts:

- ``PUT /schedule`` wires one ``hermes cron`` job in the host profile's
  store; §3.1 preconditions (no playbook, non-repeatable) are 409s that
  name what is missing, an invalid schedule string is a 422 (§3.1);
- ``DELETE /schedule`` removes the job and both halves of the link; a
  cadence change leaving ``repeatable`` pauses and detaches instead —
  never deletes silently — and records who changed it (§3.1);
- ``next_run_at`` rides on the detail read, refreshed from the cron
  store (§3.2 — a display cache, never a scheduling authority);
- health is the full §9.2 ladder computed on read — a broken cron link
  reads ``stalled``, because silence looks identical to success on a
  list page (§15 failure mode 1); ``GET /doctor`` names the break.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import projects_api, projects_db, projects_run, projects_schedule
from hermes_cli.access import Principal

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER_P = Principal(user_id="ada", display="Ada", role="member")  # type: ignore[arg-type]
VIEWER_P = Principal(user_id="vic", display="Vic", role="member")  # type: ignore[arg-type]
STRANGER = Principal(user_id="eve", display="Eve", role="member")  # type: ignore[arg-type]

STEPS = [
    {"key": "gather", "title": "Collect arrivals"},
    {"key": "approve", "title": "Owner reviews", "depends_on": ["gather"],
     "checkpoint": True},
    {"key": "send", "title": "Send to the list", "depends_on": ["approve"]},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    cron_dir = tmp_path / "host-cron"
    monkeypatch.setattr(
        projects_schedule, "_host_profile_cron_dir", lambda profile: cron_dir
    )
    # Deterministic host seams for the §4.1 intersection (detail reads).
    monkeypatch.setattr(
        projects_run, "_enabled_toolsets_for_profile",
        lambda profile: ["research", "web"],
    )
    monkeypatch.setattr(
        projects_run, "_available_skill_names", lambda profile: ["digest"]
    )

    state = {"actor": OWNER, "enrolled": set(), "subject": OWNER.user_id}

    async def _resolve(request, *, allow_as=True):
        return state["actor"]

    async def _enrolled(user_id):
        return set(state["enrolled"])

    async def _subject(request):
        # Playbook activation is a human act (§16); this file's scenarios
        # run under a verified session, the refusal on the main surface.
        return state["subject"]

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )
    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    monkeypatch.setattr(projects_api, "_interactive_subject", _subject)

    app = FastAPI()
    app.include_router(projects_api.router)
    return TestClient(app), state, cron_dir


def _active_project(env, **body_overrides) -> dict:
    """A fully-mandatory, ACTIVE project: leo=lead, ada=member, vic=viewer,
    host profile 'default'."""
    client, _state, _cron = env
    payload = {
        "goal": "Ship the Monday digest — to every subscriber",
        "description": "A weekly digest compiled and emailed each Monday.",
        "host_profile": "default",
        "outputs": [{"title": "The Monday digest email"}],
    }
    payload.update(body_overrides)
    resp = client.post("/api/registry/projects", json=payload)
    assert resp.status_code == 200, resp.text
    project = resp.json()
    pid = project["id"]
    with projects_db.connect_closing() as conn:
        projects_db.add_project_member(
            conn, project_id=pid, user_id="ada", role="member"
        )
        projects_db.add_project_member(
            conn, project_id=pid, user_id="vic", role="viewer"
        )
        projects_db.set_project_status(conn, pid, "active")
    resp = client.get(f"/api/registry/projects/{project['slug']}")
    return resp.json()


def _save_and_activate_playbook(env, project, steps=None):
    client, _state, _cron = env
    resp = client.post(
        f"/api/registry/projects/{project['slug']}/playbook",
        json={"body": "The weekly method", "steps": steps or STEPS},
    )
    assert resp.status_code == 200, resp.text
    rev = resp.json()["rev"]
    resp = client.post(
        f"/api/registry/projects/{project['slug']}/playbook/{rev}/activate",
        json={"note": "first method"},
    )
    assert resp.status_code == 200, resp.text
    return rev


def _jobs(cron_dir):
    path = cron_dir / "jobs.json"
    if not path.exists():
        return []
    return json.loads(path.read_text())["jobs"]


# ---------------------------------------------------------------------------
# PUT /schedule — the wiring (§3.2)
# ---------------------------------------------------------------------------


def test_put_schedule_wires_the_cron_job_and_detail_shows_next_run(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, cron_dir = env

    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["schedule"] == "every 60m"
    assert body["cron_job_id"]
    assert isinstance(body["next_run_at"], int)

    jobs = _jobs(cron_dir)
    assert len(jobs) == 1
    assert (
        jobs[0]["prompt"]
        == f"hermes projects run {project['slug']} --trigger schedule"
    )
    assert jobs[0]["origin"]["project_id"] == project["id"]

    # The detail read refreshes the display cache and shows full health.
    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["schedule"] == "every 60m"
    assert detail["next_run_at"] == body["next_run_at"]
    assert detail["health"] == "ok"
    assert detail["runs"] == []


def test_put_schedule_refuses_preconditions_with_409(env):
    client, _state, _cron = env
    # A schedule with no method is a timer that produces nothing (§3.1).
    project = _active_project(env, cadence="repeatable")
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 409
    assert "playbook" in resp.json()["detail"]

    # A one-off project never carries a schedule.
    one_off = _active_project(env, slug="one-off-lift")
    resp = client.put(
        f"/api/registry/projects/{one_off['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 409
    assert "repeatable" in resp.json()["detail"]


def test_put_schedule_invalid_string_is_422(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, _cron = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "whenever it suits me"},
    )
    assert resp.status_code == 422
    # A one-shot on a repeatable project is refused too.
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "30m"},
    )
    assert resp.status_code == 422
    assert "recurring" in resp.json()["detail"]


def test_schedule_routes_are_lead_only(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, state, _cron = env
    for actor in (MEMBER_P, VIEWER_P):
        state["actor"] = actor
        resp = client.put(
            f"/api/registry/projects/{project['slug']}/schedule",
            json={"schedule": "every 60m"},
        )
        assert resp.status_code == 403
        resp = client.delete(f"/api/registry/projects/{project['slug']}/schedule")
        assert resp.status_code == 403
    state["actor"] = STRANGER
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 404


def test_delete_schedule_removes_job_and_link(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, cron_dir = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200

    resp = client.delete(f"/api/registry/projects/{project['slug']}/schedule")
    assert resp.status_code == 200
    assert resp.json() == {"scheduled": False, "removed": True}
    assert _jobs(cron_dir) == []
    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["schedule"] is None
    assert detail["next_run_at"] is None

    # Nothing left to remove.
    resp = client.delete(f"/api/registry/projects/{project['slug']}/schedule")
    assert resp.status_code == 200
    assert resp.json() == {"scheduled": False, "removed": False}


def test_cadence_change_pauses_and_detaches_never_deletes(env):
    """§3.1: repeatable → one_off pauses and detaches the cron job, keeps
    the schedule text, and records who changed it."""
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, cron_dir = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200

    resp = client.patch(
        f"/api/registry/projects/{project['slug']}", json={"cadence": "one_off"}
    )
    assert resp.status_code == 200, resp.text

    jobs = _jobs(cron_dir)
    assert len(jobs) == 1  # paused, not deleted
    assert jobs[0]["enabled"] is False
    assert jobs[0]["state"] == "paused"

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["cadence"] == "one_off"
    assert detail["cron_job_id"] is None
    assert detail["schedule"] == "every 60m"  # one PUT away from re-scheduling
    with projects_db.connect_closing() as conn:
        directives = projects_db.list_project_directives(conn, project["id"])
    assert any(
        "paused and detached" in d["body"] and "leo" in d["author_user_id"]
        for d in directives
    )


# ---------------------------------------------------------------------------
# Health + doctor (§9.2, §15 failure mode 1)
# ---------------------------------------------------------------------------


def _break_the_cron_link(project):
    """Point ``cron_job_id`` at a job that does not exist — the silent
    automation the doctor exists to name."""
    with projects_db.connect_closing() as conn:
        projects_db.update_project_fields(
            conn, project["id"], {"cron_job_id": "ghost1234"}
        )


def test_broken_cron_link_reads_stalled_and_doctor_names_it(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, _cron = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200
    _break_the_cron_link(project)

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["health"] == "stalled"

    resp = client.get(f"/api/registry/projects/{project['slug']}/doctor")
    assert resp.status_code == 200
    body = resp.json()
    assert body["health"] == "stalled"
    assert body["clean"] is False
    assert {f["code"] for f in body["findings"]} == {"cron_job_missing"}

    # The box-wide doctor sees it too...
    resp = client.get("/api/registry/projects/doctor")
    assert resp.status_code == 200
    slugs = [item["slug"] for item in resp.json()["items"]]
    assert project["slug"] in slugs
    # ...filtered by slug...
    resp = client.get(
        f"/api/registry/projects/doctor?slug={project['slug']}"
    )
    assert [i["slug"] for i in resp.json()["items"]] == [project["slug"]]
    # ...but never to somebody without access.
    client_state = env[1]
    client_state["actor"] = STRANGER
    resp = client.get("/api/registry/projects/doctor")
    assert resp.json()["items"] == []


def test_doctor_is_clean_for_a_wired_project(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    client, _state, _cron = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200
    resp = client.get(f"/api/registry/projects/{project['slug']}/doctor")
    body = resp.json()
    assert body["clean"] is True
    assert body["findings"] == []
    assert body["health"] == "ok"
    # A stranger's doctor visit is a 404, like every other read.
    env[1]["actor"] = STRANGER
    assert (
        client.get(f"/api/registry/projects/{project['slug']}/doctor").status_code
        == 404
    )


def test_list_supports_the_health_filter(env):
    healthy = _active_project(env, cadence="repeatable", slug="healthy-digest")
    _save_and_activate_playbook(env, healthy)
    client, _state, _cron = env
    resp = client.put(
        f"/api/registry/projects/{healthy['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200

    broken = _active_project(env, cadence="repeatable", slug="broken-digest")
    _save_and_activate_playbook(env, broken)
    resp = client.put(
        f"/api/registry/projects/{broken['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 200
    _break_the_cron_link(broken)

    resp = client.get("/api/registry/projects?health=stalled")
    slugs = [item["slug"] for item in resp.json()["items"]]
    assert slugs == ["broken-digest"]

    resp = client.get("/api/registry/projects?health=ok")
    slugs = [item["slug"] for item in resp.json()["items"]]
    assert "healthy-digest" in slugs and "broken-digest" not in slugs

    # F2: ``stalled`` outranks ``attention`` (§9.2), so the chip named for
    # needing a human must surface it too — the server expands the filter.
    resp = client.get("/api/registry/projects?health=attention")
    slugs = [item["slug"] for item in resp.json()["items"]]
    assert slugs == ["broken-digest"]

# ---------------------------------------------------------------------------
# needs_completion quarantine (L2)
# ---------------------------------------------------------------------------


def _quarantine(project):
    """Force the shape a legacy import lands in: ``needs_completion`` with
    no goal, no outputs and no host profile. Raw SQL on purpose — the
    import path is the only legitimate writer of this status."""
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "UPDATE projects SET status = 'needs_completion', goal = NULL "
                "WHERE id = ?",
                (project["id"],),
            )
            conn.execute(
                "DELETE FROM project_outputs WHERE project_id = ?",
                (project["id"],),
            )
            conn.execute(
                "DELETE FROM project_profiles WHERE project_id = ?",
                (project["id"],),
            )


def test_schedule_refuses_a_quarantined_project_naming_the_missing_fields(env):
    project = _active_project(env, cadence="repeatable")
    _save_and_activate_playbook(env, project)
    _quarantine(project)
    client, _state, _cron = env
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "needs completion" in detail
    for piece in ("a goal", "at least one output", "a host profile"):
        assert piece in detail


def test_status_change_refuses_a_quarantined_project_until_completed(env):
    project = _active_project(env)
    _quarantine(project)
    client, _state, _cron = env
    resp = client.patch(
        f"/api/registry/projects/{project['slug']}", json={"status": "active"}
    )
    assert resp.status_code == 422
    assert "needs completion" in resp.json()["detail"]

    # Outputs + a host profile back, then the goal rides in the same
    # request as the activation — one PATCH completes and unlocks.
    with projects_db.connect_closing() as conn:
        projects_db.add_project_output(
            conn, project_id=project["id"], title="The Monday digest email"
        )
        projects_db.add_project_profile(
            conn, project_id=project["id"], profile="default", role="host"
        )
    resp = client.patch(
        f"/api/registry/projects/{project['slug']}",
        json={"goal": "Ship the Monday digest to every subscriber",
              "status": "active"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "active"


def test_doctor_flags_a_quarantined_project(env):
    project = _active_project(env)
    _quarantine(project)
    client, _state, _cron = env
    resp = client.get(f"/api/registry/projects/{project['slug']}/doctor")
    assert resp.status_code == 200
    body = resp.json()
    assert body["clean"] is False
    finding = next(f for f in body["findings"] if f["code"] == "needs_completion")
    assert "a goal" in finding["detail"]


# ---------------------------------------------------------------------------
# Pending schedule captured at creation and applied on plan activation
# ---------------------------------------------------------------------------


def _create_planning_repeatable(client, *, schedule="0 9 * * 1", slug="monday-prices"):
    resp = client.post(
        "/api/registry/projects",
        json={
            "slug": slug,
            "goal": "Every Monday, check competitor prices and email a table.",
            "description": "Every Monday, check competitor prices and email a table.",
            "host_profile": "default",
            "outputs": [{"title": "Competitor price table"}],
            "cadence": "repeatable",
            "schedule": schedule,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_create_stores_pending_schedule_and_rejects_invalid(env):
    client, _state, cron_dir = env
    created = _create_planning_repeatable(client, schedule="0 9 * * 1")
    assert created["pending_schedule"] == "0 9 * * 1"
    assert created["schedule"] is None
    assert created["cron_job_id"] is None
    assert _jobs(cron_dir) == []

    # Visible on both detail and list endpoints before activation.
    detail = client.get(f"/api/registry/projects/{created['slug']}").json()
    assert detail["pending_schedule"] == "0 9 * * 1"
    items = client.get("/api/registry/projects").json()["items"]
    listed = next(i for i in items if i["slug"] == created["slug"])
    assert listed["pending_schedule"] == "0 9 * * 1"

    # Non-repeatable cadence with schedule is rejected (422).
    bad_cadence = client.post(
        "/api/registry/projects",
        json={
            "goal": "One-off audit",
            "description": "One-off audit",
            "host_profile": "default",
            "outputs": [{"title": "Audit memo"}],
            "cadence": "one_off",
            "schedule": "0 9 * * 1",
        },
    )
    assert bad_cadence.status_code == 422

    # Unparseable schedule is rejected (422).
    bad_cron = client.post(
        "/api/registry/projects",
        json={
            "goal": "Weekly audit",
            "description": "Weekly audit",
            "host_profile": "default",
            "outputs": [{"title": "Audit memo"}],
            "cadence": "repeatable",
            "schedule": "not a valid cron",
        },
    )
    assert bad_cron.status_code == 422


def test_activate_playbook_applies_pending_schedule(env):
    client, _state, cron_dir = env
    project = _create_planning_repeatable(client, schedule="0 9 * * 1", slug="activate-sched")

    save = client.post(
        f"/api/registry/projects/{project['slug']}/playbook",
        json={"body": "Weekly check", "steps": STEPS},
    )
    assert save.status_code == 200, save.text
    rev = save.json()["rev"]

    act = client.post(
        f"/api/registry/projects/{project['slug']}/playbook/{rev}/activate",
        json={"note": "approve plan"},
    )
    assert act.status_code == 200, act.text
    body = act.json()
    assert body["schedule"]["schedule"] == "0 9 * * 1"
    assert body["schedule"]["cron_job_id"]

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["status"] == "active"
    assert detail["schedule"] == "0 9 * * 1"
    assert detail["pending_schedule"] is None
    assert detail["cron_job_id"] == body["schedule"]["cron_job_id"]
    assert detail["next_run_at"] is not None
    assert len(_jobs(cron_dir)) == 1


def test_first_run_applies_pending_schedule(env):
    client, _state, cron_dir = env
    project = _create_planning_repeatable(client, schedule="30 16 * * 5", slug="first-run-sched")

    save = client.post(
        f"/api/registry/projects/{project['slug']}/playbook",
        json={
            "body": "Friday check",
            "steps": [{"key": "gather", "title": "Gather prices", "kind": "agent"}],
        },
    )
    assert save.status_code == 200, save.text
    rev = save.json()["rev"]

    fr = client.post(
        f"/api/registry/projects/{project['slug']}/playbook/{rev}/first-run",
        json={},
    )
    assert fr.status_code == 200, fr.text
    body = fr.json()
    assert body["started"] is True
    assert body["schedule"]["schedule"] == "30 16 * * 5"
    assert body["schedule"]["cron_job_id"]

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["schedule"] == "30 16 * * 5"
    assert detail["pending_schedule"] is None
    assert detail["cron_job_id"] == body["schedule"]["cron_job_id"]
    assert len(_jobs(cron_dir)) == 1


def test_delete_schedule_clears_pending_schedule_before_activation(env):
    client, _state, cron_dir = env
    project = _create_planning_repeatable(client, schedule="0 9 * * 1", slug="clear-pending")

    cleared = client.delete(f"/api/registry/projects/{project['slug']}/schedule")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["removed"] is True

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["pending_schedule"] is None
    assert detail["schedule"] is None

    # Activating now does not wire any cron job.
    save = client.post(
        f"/api/registry/projects/{project['slug']}/playbook",
        json={"body": "Weekly check", "steps": STEPS},
    )
    rev = save.json()["rev"]
    act = client.post(
        f"/api/registry/projects/{project['slug']}/playbook/{rev}/activate",
        json={},
    )
    assert act.status_code == 200, act.text
    assert "schedule" not in act.json()
    assert _jobs(cron_dir) == []


def test_apply_pending_schedule_concurrent_calls_create_only_one_cron_job(env):
    import threading

    client, _state, cron_dir = env
    project = _create_planning_repeatable(client, schedule="0 9 * * 1", slug="race-sched")
    with projects_db.connect_closing() as conn:
        rev = projects_db.save_playbook_rev(
            conn, project_id=project["id"], body="Weekly check", steps=STEPS, created_by="leo"
        )
        projects_db.activate_playbook_rev(conn, project["id"], rev)
        proj_obj = projects_db.get_project(conn, project["id"])

    barrier = threading.Barrier(2)
    results: list = []

    def _worker():
        barrier.wait()
        with projects_db.connect_closing() as conn:
            results.append(
                projects_schedule.apply_pending_schedule(
                    conn, project=proj_obj, changed_by="leo"
                )
            )

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied = [r for r in results if r is not None]
    assert len(applied) == 1
    assert len(_jobs(cron_dir)) == 1


def test_approve_change_applies_pending_schedule(env):
    from hermes_cli import projects_changes_api

    client, _state, cron_dir = env
    client.app.include_router(projects_changes_api.router)
    project = _create_planning_repeatable(client, schedule="0 9 * * 2", slug="change-sched")

    with projects_db.connect_closing() as conn:
        rev = projects_db.save_playbook_rev(
            conn, project_id=project["id"], body="Tuesday check", steps=STEPS, created_by="leo"
        )
        change_id = projects_db.add_project_directive(
            conn,
            project_id=project["id"],
            kind="directive",
            body="Initial plan",
            author_user_id="leo",
        )
        projects_changes_api._write_meta(
            conn,
            change_id,
            {"kinds": ["add"], "apply": "next", "draft_rev": rev},
        )

    resp = client.post(
        f"/api/registry/projects/{project['slug']}/changes/{change_id}/approve",
        json={"rev": rev, "start": False},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["schedule"]["schedule"] == "0 9 * * 2"

    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["status"] == "active"
    assert detail["schedule"] == "0 9 * * 2"
    assert detail["pending_schedule"] is None
    assert len(_jobs(cron_dir)) == 1


def test_pause_and_resume_schedule_rest_contract(env):
    client, state, cron_dir = env
    project = _active_project(env, cadence="repeatable", slug="pause-rest")
    _save_and_activate_playbook(env, project)

    # 409 when project has no schedule yet
    assert (
        client.post(
            f"/api/registry/projects/{project['slug']}/schedule/pause",
            json={"reason": "testing first run"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/registry/projects/{project['slug']}/schedule/resume",
            json={},
        ).status_code
        == 409
    )

    # Wire schedule
    put = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "every 60m"},
    )
    assert put.status_code == 200, put.text
    assert put.json()["schedule_paused"] is False

    # 422 when reason missing, blank, too short, or too long
    for bad_body in ({}, {"reason": ""}, {"reason": "  "}, {"reason": "no"}, {"reason": "x" * 201}):
        resp = client.post(
            f"/api/registry/projects/{project['slug']}/schedule/pause",
            json=bad_body,
        )
        assert resp.status_code == 422, (bad_body, resp.status_code, resp.text)

    # Pause with valid reason
    pause = client.post(
        f"/api/registry/projects/{project['slug']}/schedule/pause",
        json={"reason": "Waiting on manual verification"},
    )
    assert pause.status_code == 200, pause.text
    body = pause.json()
    assert body["paused"] is True
    assert body["schedule_paused"] is True
    assert body["paused_reason"] == "Waiting on manual verification"
    assert body["schedule_paused_reason"] == "Waiting on manual verification"
    assert isinstance(body["paused_at"], int) and body["paused_at"] > 0
    assert body["schedule_paused_at"] == body["paused_at"]

    # Underlying cron job received the reason
    [job] = _jobs(cron_dir)
    assert job["enabled"] is False
    assert job["state"] == "paused"
    assert job["paused_reason"] == "Waiting on manual verification"

    # GET project reflects paused fields
    detail = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail["schedule_paused"] is True
    assert detail["schedule_paused_at"] == body["paused_at"]
    assert detail["schedule_paused_reason"] == "Waiting on manual verification"

    # Permission check: stranger cannot pause or resume
    state["actor"] = STRANGER
    assert (
        client.post(
            f"/api/registry/projects/{project['slug']}/schedule/resume",
            json={},
        ).status_code
        in (403, 404)
    )
    state["actor"] = OWNER

    # Resume clears paused state and recalculates next_run_at
    resume = client.post(
        f"/api/registry/projects/{project['slug']}/schedule/resume",
        json={},
    )
    assert resume.status_code == 200, resume.text
    rbody = resume.json()
    assert rbody["paused"] is False
    assert rbody["schedule_paused"] is False
    assert rbody["paused_at"] is None
    assert rbody["paused_reason"] is None
    assert rbody["next_run_at"] is not None

    detail_after = client.get(f"/api/registry/projects/{project['slug']}").json()
    assert detail_after["schedule_paused"] is False
    assert detail_after["schedule_paused_at"] is None
    assert detail_after["schedule_paused_reason"] is None


def test_put_schedule_allow_pending_stores_pending_without_playbook(env):
    client, _state, cron_dir = env
    project = _create_planning_repeatable(client, schedule=None, slug="pending-put")

    # Without allow_pending, 409 because no active playbook
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "0 8-19 * * *"},
    )
    assert resp.status_code == 409

    # With allow_pending=True, stores pending_schedule
    resp = client.put(
        f"/api/registry/projects/{project['slug']}/schedule",
        json={"schedule": "0 8-19 * * *", "allow_pending": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["pending"] is True
    assert resp.json()["pending_schedule"] == "0 8-19 * * *"
    assert _jobs(cron_dir) == []
