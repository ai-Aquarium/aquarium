"""The Projects HTTP surface — lifecycle: archive / restore / hard delete
(design §13, §16 "Lifecycle", decision 17).

Behaviour contracts:

- Archive sets ``archived=1`` **and** ``status='archived'`` in one call,
  detaches the schedule by the same call, records who did it, and answers
  with the updated row — never an ack. A ``needs_completion`` record is
  refused with the missing fields named (L2).
- Restore lands in ``paused`` — never ``active`` — and does not resurrect
  the schedule. An archived project is absent from the default list and
  present under ``archived=true``.
- Hard delete is the narrow exception: human-only, owner or lead,
  ``?confirm=<slug>``, and refused ``409`` naming what it found unless the
  project is already archived and carries no run, no delivered/accepted
  output and no card. A permitted delete leaves nothing behind.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import (
    kanban_db,
    projects_api,
    projects_db,
    projects_run,
    projects_schedule,
)
from hermes_cli.access import Principal, private

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER_P = Principal(user_id="ada", display="Ada", role="member")  # type: ignore[arg-type]
VIEWER_P = Principal(user_id="vic", display="Vic", role="member")  # type: ignore[arg-type]
# Instance-"member" with a project-level lead membership (added in the
# U8 test) — the delete gate's "owner or lead" means the PROJECT role.
LEAD_P = Principal(user_id="lea", display="Lea", role="member")  # type: ignore[arg-type]


class _FakeApprovalStore:
    """Records the ``NotificationStore.create`` kwargs (the H1 seam)."""

    def __init__(self):
        self.calls: list = []

    async def initialize(self):
        pass

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return object()


APPROVALS = _FakeApprovalStore()

PREFIX = "/api/registry/projects"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    cron_dir = tmp_path / "host-cron"
    monkeypatch.setattr(
        projects_schedule, "_host_profile_cron_dir", lambda profile: cron_dir
    )
    APPROVALS.calls.clear()
    monkeypatch.setattr(
        "hermes_cli.datastore.get_store", lambda *a, **k: object()
    )
    monkeypatch.setattr(
        projects_run, "_approval_store",
        lambda app_store, *, config: APPROVALS,
    )
    # Deterministic host seams for the §4.1 intersection.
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
        # Delete is a human act (§8.1/§8.2); ``subject=None`` simulates the
        # session-less caller the gate must refuse.
        return state["subject"]

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )
    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    monkeypatch.setattr(projects_api, "_interactive_subject", _subject)

    app = FastAPI()
    app.include_router(projects_api.router)
    return TestClient(app), state


def _create_active_project(env, **body_overrides) -> dict:
    """A fully-mandatory ACTIVE project: leo=lead, ada=member, vic=viewer,
    host profile 'default'."""
    client, _state = env
    payload = {
        "goal": "Ship the Monday digest — to every subscriber",
        "description": "A weekly digest compiled and emailed each Monday.",
        "host_profile": "default",
        "outputs": [{"title": "The Monday digest email"}],
    }
    payload.update(body_overrides)
    resp = client.post(PREFIX, json=payload)
    assert resp.status_code == 200, resp.text
    project = resp.json()
    with projects_db.connect_closing() as conn:
        projects_db.add_project_member(
            conn, project_id=project["id"], user_id="ada", role="member"
        )
        projects_db.add_project_member(
            conn, project_id=project["id"], user_id="vic", role="viewer"
        )
        projects_db.set_project_status(conn, project["id"], "active")
    return client.get(f"{PREFIX}/{project['slug']}").json()


def _archive(env, project) -> dict:
    client, _state = env
    resp = client.post(f"{PREFIX}/{project['slug']}/archive", json={})
    assert resp.status_code == 200, resp.text
    return resp.json()


STEPS = [
    {"key": "gather", "title": "Collect arrivals"},
    {"key": "approve", "title": "Owner reviews", "depends_on": ["gather"],
     "checkpoint": True},
    {"key": "send", "title": "Send to the list", "depends_on": ["approve"]},
]


def _save_and_activate_playbook(env, project) -> int:
    client, _state = env
    resp = client.post(
        f"{PREFIX}/{project['slug']}/playbook",
        json={"body": "The weekly method", "steps": STEPS},
    )
    assert resp.status_code == 200, resp.text
    rev = resp.json()["rev"]
    resp = client.post(
        f"{PREFIX}/{project['slug']}/playbook/{rev}/activate",
        json={"note": "first method"},
    )
    assert resp.status_code == 200, resp.text
    return rev


# ---------------------------------------------------------------------------
# Playbook revisions — discard is the paired judgement to activate
# ---------------------------------------------------------------------------


def test_discard_removes_a_proposed_revision(env):
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    _save_and_activate_playbook(env, project)

    resp = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": STEPS}
    )
    rev2 = resp.json()["rev"]
    listed = client.get(f"{PREFIX}/{slug}/playbook").json()
    assert any(r["rev"] == rev2 and not r["active"] for r in listed["revisions"])

    resp = client.delete(f"{PREFIX}/{slug}/playbook/{rev2}")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"rev": rev2, "discarded": True}
    listed = client.get(f"{PREFIX}/{slug}/playbook").json()
    assert all(r["rev"] != rev2 for r in listed["revisions"])
    # Kept only as ancestry: never listed, activated or discarded again.
    assert [d["rev"] for d in listed["discarded"]] == [rev2]
    assert set(listed["discarded"][0]) == {"rev", "base_rev", "activated_at"}
    assert client.delete(f"{PREFIX}/{slug}/playbook/{rev2}").status_code == 404
    assert client.post(
        f"{PREFIX}/{slug}/playbook/{rev2}/activate", json={}
    ).status_code == 404
    assert client.post(f"{PREFIX}/{slug}/playbook/{rev2}/rebase").status_code == 404


def test_discard_refuses_the_active_revision_and_pinned_revs(env):
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    rev = _save_and_activate_playbook(env, project)

    # The live plan cannot be discarded — activate another revision first.
    resp = client.delete(f"{PREFIX}/{slug}/playbook/{rev}")
    assert resp.status_code == 409
    assert "active" in resp.json()["detail"]

    # A rev a run pinned is that run's recorded plan — history stays.
    with projects_db.connect_closing() as conn:
        conn.execute(
            "INSERT INTO project_runs "
            "(id, project_id, run_no, trigger, triggered_by, profile, "
            " playbook_rev, status, started_at, trace_id) "
            "VALUES ('run_p', ?, 1, 'manual', 'leo', 'default', ?, 'done', "
            " datetime('now'), NULL)",
            (project["id"], rev),
        )
        conn.commit()
        # Now supersede it so the pinned rev is inactive.
        projects_db.save_playbook_rev(
            conn, project_id=project["id"], body="v2", steps=[], created_by="leo"
        )
        projects_db.activate_playbook_rev(conn, project["id"], 2)
    resp = client.delete(f"{PREFIX}/{slug}/playbook/{rev}")
    assert resp.status_code == 409
    assert "run 1" in resp.json()["detail"]


def test_a_member_discards_only_their_own_proposal(env):
    project = _create_active_project(env)
    client, state = env
    slug = project["slug"]
    _save_and_activate_playbook(env, project)
    leos = client.post(f"{PREFIX}/{slug}/playbook", json={"body": "leo", "steps": STEPS}).json()["rev"]

    state["subject"] = "ada"
    state["actor"] = MEMBER_P
    adas = client.post(f"{PREFIX}/{slug}/playbook", json={"body": "ada", "steps": STEPS}).json()["rev"]
    resp = client.delete(f"{PREFIX}/{slug}/playbook/{leos}")
    assert resp.status_code == 403 and "own" in resp.json()["detail"]
    resp = client.delete(f"{PREFIX}/{slug}/playbook/{adas}")
    assert resp.status_code == 200, resp.text

    # A viewer proposes nothing and discards nothing.
    state["subject"] = "vic"
    state["actor"] = VIEWER_P
    assert client.delete(f"{PREFIX}/{slug}/playbook/{leos}").status_code == 403

    # A lead still discards anyone's proposal.
    state["subject"] = "ada"
    state["actor"] = MEMBER_P
    again = client.post(f"{PREFIX}/{slug}/playbook", json={"body": "ada 2", "steps": STEPS}).json()["rev"]
    state["subject"] = "leo"
    state["actor"] = OWNER
    assert client.delete(f"{PREFIX}/{slug}/playbook/{again}").status_code == 200


def test_discard_is_a_human_act(env):
    """The §16 gate: a session-less caller (an agent turn) cannot discard
    a proposed revision, same as it cannot activate one."""
    project = _create_active_project(env)
    client, state = env
    slug = project["slug"]
    resp = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v1", "steps": STEPS}
    )
    rev = resp.json()["rev"]
    state["subject"] = ""  # an agent turn, not a verified human
    try:
        resp = client.delete(f"{PREFIX}/{slug}/playbook/{rev}")
        assert resp.status_code == 403
        assert "human" in resp.json()["detail"].lower()
    finally:
        state["subject"] = OWNER.user_id


def test_a_card_edit_is_a_new_proposal_while_another_waits(env):
    """v1 active, v2 proposed: an edit written from v2 is v3, v2 is kept,
    and each records the revision it was written from."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    v1 = _save_and_activate_playbook(env, project)
    v2 = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": STEPS}
    ).json()["rev"]
    edited = [{**STEPS[0], "title": "Collect arrivals (3h)"}, *STEPS[1:]]
    resp = client.post(
        f"{PREFIX}/{slug}/playbook",
        json={"body": "v2", "steps": edited, "base_rev": v2},
    )
    assert resp.status_code == 200, resp.text
    v3 = resp.json()["rev"]
    assert v3 == v2 + 1 and resp.json()["active"] is False
    revs = {r["rev"]: r for r in client.get(f"{PREFIX}/{slug}/playbook").json()["revisions"]}
    assert revs[v2]["base_rev"] == v1 and revs[v3]["base_rev"] == v2
    assert not revs[v2]["active"] and not revs[v3]["active"]


def test_update_onto_active_rebases_a_proposal_written_from_an_older_version(env):
    project = _create_active_project(env)
    client, state = env
    slug = project["slug"]
    v1 = _save_and_activate_playbook(env, project)
    agent = client.post(
        f"{PREFIX}/{slug}/playbook",
        json={"body": "v2", "steps": [*STEPS[:2], {**STEPS[2], "title": "Send it"}]},
    ).json()["rev"]
    mine = client.post(
        f"{PREFIX}/{slug}/playbook",
        json={
            "body": "The weekly method",
            "steps": [{**STEPS[0], "title": "Collect arrivals (3h)"}, *STEPS[1:]],
            "base_rev": v1,
        },
    ).json()["rev"]
    resp = client.post(f"{PREFIX}/{slug}/playbook/{mine}/rebase", json={})
    assert resp.status_code == 409 and "already based" in resp.json()["detail"]

    assert client.post(
        f"{PREFIX}/{slug}/playbook/{agent}/activate", json={}
    ).status_code == 200
    resp = client.post(f"{PREFIX}/{slug}/playbook/{mine}/rebase", json={})
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["from_rev"] == mine and updated["base_rev"] == agent
    assert updated["conflicts"] == [] and updated["rev"] > mine
    listed = client.get(f"{PREFIX}/{slug}/playbook").json()
    assert listed["active"]["rev"] == agent  # still a proposal, nothing activated
    assert mine in [r["rev"] for r in listed["revisions"]]  # left as it was
    rebased = next(r for r in listed["revisions"] if r["rev"] == updated["rev"])
    assert [s["title"] for s in rebased["steps"]] == [
        "Collect arrivals (3h)", "Owner reviews", "Send it",
    ]
    assert client.post(f"{PREFIX}/{slug}/playbook/{v1}/rebase", json={}).status_code == 409
    assert client.post(f"{PREFIX}/{slug}/playbook/99/rebase", json={}).status_code == 404


# ---------------------------------------------------------------------------
# Archive (§13: the ordinary removal verb)
# ---------------------------------------------------------------------------


def test_archive_sets_both_flags_and_returns_the_row(env):
    project = _create_active_project(env)

    archived = _archive(env, project)
    # One call, both halves of the state, and the answer is the row itself.
    assert archived["slug"] == project["slug"]
    assert archived["archived"] is True
    assert archived["status"] == "archived"

    client, _state = env
    detail = client.get(f"{PREFIX}/{project['slug']}").json()
    assert detail["archived"] is True
    assert detail["status"] == "archived"


def test_archive_records_who_did_it(env):
    project = _create_active_project(env)
    client, _state = env

    resp = client.post(
        f"{PREFIX}/{project['slug']}/archive", json={"reason": "done for term"}
    )
    assert resp.status_code == 200, resp.text

    directives = client.get(f"{PREFIX}/{project['slug']}/directives").json()
    bodies = " ".join(d.get("body", "") for d in directives["directives"])
    assert "archived" in bodies.lower()
    assert "done for term" in bodies


def test_archive_detaches_the_schedule(env):
    project = _create_active_project(env)
    # A live schedule on the record (the cron store itself is irrelevant —
    # the invariant is the project row).
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "UPDATE projects SET cron_job_id = 'job-x', "
                "cadence = 'repeatable' WHERE id = ?",
                (project["id"],),
            )

    archived = _archive(env, project)
    # No archived project keeps a live cron pointer.
    assert archived["cron_job_id"] is None
    with projects_db.connect_closing() as conn:
        row = conn.execute(
            "SELECT cron_job_id, next_run_at FROM projects WHERE id = ?",
            (project["id"],),
        ).fetchone()
    assert row["cron_job_id"] is None
    assert row["next_run_at"] is None


def test_archive_refuses_a_needs_completion_record(env):
    project = _create_active_project(env)
    # The shape a legacy import lands in (L2).
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "UPDATE projects SET status = 'needs_completion', goal = NULL "
                "WHERE id = ?",
                (project["id"],),
            )

    client, _state = env
    resp = client.post(f"{PREFIX}/{project['slug']}/archive", json={})
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "needs completion" in detail
    assert "a goal" in detail

    # Nothing moved.
    with projects_db.connect_closing() as conn:
        row = conn.execute(
            "SELECT archived, status FROM projects WHERE id = ?",
            (project["id"],),
        ).fetchone()
    assert row["archived"] == 0
    assert row["status"] == "needs_completion"


def test_archive_is_a_lead_write(env):
    project = _create_active_project(env)
    client, state = env

    state["actor"] = VIEWER_P
    assert client.post(f"{PREFIX}/{project['slug']}/archive").status_code == 403
    state["actor"] = MEMBER_P
    assert client.post(f"{PREFIX}/{project['slug']}/archive").status_code == 403

    state["actor"] = OWNER
    assert client.post(f"{PREFIX}/{project['slug']}/archive").status_code == 200
    # Archiving twice is a conflict, not a silent no-op.
    resp = client.post(f"{PREFIX}/{project['slug']}/archive")
    assert resp.status_code == 409
    assert "already archived" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Restore (§13: re-entry is a decision)
# ---------------------------------------------------------------------------


def test_restore_lands_paused_never_active(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, _state = env

    restored = client.post(f"{PREFIX}/{project['slug']}/restore").json()
    assert restored["archived"] is False
    assert restored["status"] == "paused"
    # The schedule is not resurrected by the same call.
    assert restored["cron_job_id"] is None


def test_restore_refuses_a_live_project(env):
    project = _create_active_project(env)
    client, _state = env
    resp = client.post(f"{PREFIX}/{project['slug']}/restore")
    assert resp.status_code == 409
    assert "not archived" in resp.json()["detail"]


def test_archived_project_list_membership(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, _state = env

    default = client.get(f"{PREFIX}?status=active").json()
    assert all(p["slug"] != project["slug"] for p in default["items"])

    shelved = client.get(f"{PREFIX}?archived=true").json()
    assert any(p["slug"] == project["slug"] for p in shelved["items"])


def test_default_list_shows_planning_projects(env):
    """A freshly created project sits in ``planning`` until its plan is
    activated; the default (``status=active``) view must show it — that is
    where the user goes next — while ``paused`` stays out."""
    client, _state = env
    resp = client.post(PREFIX, json={
        "goal": "Draft the Monday digest",
        "description": "A weekly digest compiled and emailed each Monday.",
        "host_profile": "default",
        "outputs": [{"title": "The Monday digest email"}],
    })
    assert resp.status_code == 200, resp.text
    fresh = resp.json()
    assert fresh["status"] == "planning"
    paused = _create_active_project(env)
    with projects_db.connect_closing() as conn:
        projects_db.set_project_status(conn, paused["id"], "paused")

    default = client.get(f"{PREFIX}?status=active").json()
    slugs = {p["slug"] for p in default["items"]}
    assert fresh["slug"] in slugs
    assert paused["slug"] not in slugs
    only_paused = client.get(f"{PREFIX}?status=paused").json()
    assert {p["slug"] for p in only_paused["items"]} == {paused["slug"]}


# ---------------------------------------------------------------------------
# Hard delete (decision 17: the narrow exception)
# ---------------------------------------------------------------------------


def test_delete_refuses_when_not_archived(env):
    project = _create_active_project(env)
    client, _state = env
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 409
    assert "not archived" in resp.json()["detail"]


def test_delete_refuses_a_project_with_runs(env):
    project = _create_active_project(env)
    _archive(env, project)
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "INSERT INTO project_runs "
                "(id, project_id, run_no, trigger, profile, status, started_at) "
                "VALUES ('run-1', ?, 1, 'manual', 'default', 'done', 1700000000)",
                (project["id"],),
            )
    client, _state = env
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 409
    assert "1 run" in resp.json()["detail"]


def test_delete_refuses_delivered_or_accepted_outputs(env):
    project = _create_active_project(env)
    _archive(env, project)
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "UPDATE project_outputs SET status = 'delivered', "
                "delivered_at = 1700000000 WHERE project_id = ?",
                (project["id"],),
            )
    client, _state = env
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 409
    assert "output" in resp.json()["detail"]


def test_delete_refuses_a_project_with_cards(env):
    project = _create_active_project(env)
    client, _state = env
    resp = client.post(
        f"{PREFIX}/{project['slug']}/cards", json={"title": "Draft the summary"}
    )
    assert resp.status_code == 200, resp.text
    _archive(env, project)

    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 409
    assert "1 card" in resp.json()["detail"]
    # The card survives the refusal — the board is somebody's work.
    with kanban_db.connect_closing() as bconn:
        tasks = kanban_db.list_tasks(bconn, project_id=project["id"])
    assert len(tasks) == 1


def test_delete_needs_the_typed_slug(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, _state = env
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": "something-else"}
    )
    assert resp.status_code == 422
    assert "confirm" in resp.json()["detail"]


def test_delete_is_a_human_act(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, state = env

    state["subject"] = None  # session-less / agent caller
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 403
    assert "human act" in resp.json()["detail"]

    # A member who is not a lead never reaches the human gate.
    state["subject"] = "ada"
    state["actor"] = MEMBER_P
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 403


def test_delete_leaves_nothing_behind(env):
    project = _create_active_project(env)
    with projects_db.connect_closing() as conn:
        projects_db.set_active(conn, project["id"])
        assert projects_db.get_active_id(conn) == project["id"]
    _archive(env, project)

    client, _state = env
    resp = client.request(
        "DELETE", f"{PREFIX}/{project['slug']}", params={"confirm": project["slug"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": project["slug"]}

    # The record is gone for everyone…
    assert client.get(f"{PREFIX}/{project['slug']}").status_code == 404
    with projects_db.connect_closing() as conn:
        # …the active pointer no longer names it…
        assert projects_db.get_active_id(conn) != project["id"]
        # …and the cascade stopped at the projects store.
        assert not conn.execute(
            "SELECT 1 FROM project_outputs WHERE project_id = ?",
            (project["id"],),
        ).fetchone()


# ---------------------------------------------------------------------------
# An archived project stays inert (§13: a shelved project does not run
# and does not learn)
# ---------------------------------------------------------------------------


def test_archived_project_refuses_every_mutating_route(env):
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]

    # Seed a FINISHED run so the run-level writes have a real target:
    # archive may shelve a done run (step 1 only blocks open ones).
    _save_and_activate_playbook(env, project)
    resp = client.post(f"{PREFIX}/{slug}/runs", json={})
    assert resp.status_code == 200, resp.text
    run = resp.json()["run"]
    with projects_db.connect_closing() as conn:
        projects_db.update_project_run(conn, run["id"], status="done")
    _archive(env, project)
    baseline_cards = client.get(f"{PREFIX}/{slug}").json()["card_rollup"][
        "total_all_principals"
    ]

    # Every act that grows the record — the full enumeration, so route
    # 13 arriving ungated is what the table catches.
    attempts = [
        ("POST", f"{PREFIX}/{slug}/runs", {}),
        ("POST", f"{PREFIX}/{slug}/outputs/output-1/accept", {}),
        ("POST", f"{PREFIX}/{slug}/directives", {"body": "Keep emails short."}),
        ("PUT", f"{PREFIX}/{slug}/schedule", {"schedule": "0 9 * * 1"}),
        ("PATCH", f"{PREFIX}/{slug}/tools", {"toolsets": []}),
        ("POST", f"{PREFIX}/{slug}/runs/{run['run_no']}/continue", {}),
        ("POST", f"{PREFIX}/{slug}/runs/{run['run_no']}/retro",
         {"retro": "Late learning"}),
        ("POST", f"{PREFIX}/{slug}/runs/{run['run_no']}/score", {"score": 4}),
        ("POST", f"{PREFIX}/{slug}/cards", {"title": "One more thing"}),
        ("POST", f"{PREFIX}/{slug}/playbook", {"steps": STEPS}),
        ("POST", f"{PREFIX}/{slug}/playbook/1/activate", {}),
        ("POST", f"{PREFIX}/{slug}/playbook/1/first-run", {}),
        ("POST", f"{PREFIX}/{slug}/outputs", {"title": "Late artefact"}),
        ("POST", f"{PREFIX}/{slug}/outputs/output-1/deliver", {}),
        ("PATCH", f"{PREFIX}/{slug}/outputs/output-1", {"status": "delivered"}),
        ("PATCH", f"{PREFIX}/{slug}/autonomy", {"autonomy": "supervised"}),
        ("POST", f"{PREFIX}/{slug}/summarise", {"summary": "Late summary"}),
        ("POST", f"{PREFIX}/{slug}/directives/d-1/activate", {}),
    ]
    for method, url, body in attempts:
        resp = client.request(method, url, json=body)
        assert resp.status_code == 409, (method, url, resp.text)
        detail = resp.json()["detail"]
        assert "archived" in detail and "restore" in detail

    # Nothing slipped through: no NEW run, no guidance, no schedule, no
    # card — and the seeded run's retro/score stayed untouched.
    detail = client.get(f"{PREFIX}/{slug}").json()
    assert len(detail["runs"]) == 1
    assert not detail.get("cron_job_id")
    assert detail["card_rollup"]["total_all_principals"] == baseline_cards
    seeded = client.get(f"{PREFIX}/{slug}/runs/{run['run_no']}").json()
    assert seeded["retro"] is None
    assert seeded["score_user"] is None
    directives = client.get(f"{PREFIX}/{slug}/directives").json()
    # The archive act's own record is the only guidance present.
    bodies = [d["body"] for d in directives["directives"]]
    assert "Keep emails short." not in bodies


def test_archived_project_still_accepts_a_patch_and_restore_unblocks(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, _state = env
    slug = project["slug"]

    # Correcting a typo is not learning — it stays allowed while archived.
    resp = client.patch(f"{PREFIX}/{slug}", json={"goal": "Ship the digest, fixed."})
    assert resp.status_code == 200, resp.text

    # Restore is the unblocking act: the same write now lands.
    resp = client.post(f"{PREFIX}/{slug}/restore", json={})
    assert resp.status_code == 200, resp.text
    resp = client.post(
        f"{PREFIX}/{slug}/directives", json={"body": "Keep emails short."}
    )
    assert resp.status_code == 200, resp.text


def test_archived_chip_finds_legacy_rows_shelved_by_flag_alone(env):
    project = _create_active_project(env)
    # A legacy writer shelved the row by flag alone — no status change.
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            conn.execute(
                "UPDATE projects SET archived = 1 WHERE id = ?", (project["id"],)
            )
    client, _state = env

    default = client.get(f"{PREFIX}?status=active").json()
    assert all(p["slug"] != project["slug"] for p in default["items"])
    shelved = client.get(
        f"{PREFIX}?archived=true&status=archived"
    ).json()
    assert any(p["slug"] == project["slug"] for p in shelved["items"])


def test_detail_rollup_counts_archived_cards_for_the_delete_gate(env):
    project = _create_active_project(env)
    client, _state = env
    resp = client.post(
        f"{PREFIX}/{project['slug']}/cards", json={"title": "Draft the summary"}
    )
    assert resp.status_code == 200, resp.text
    with kanban_db.connect_closing() as bconn:
        tasks = kanban_db.list_tasks(bconn, project_id=project["id"])
    assert len(tasks) == 1
    with kanban_db.connect_closing() as bconn:
        assert kanban_db.archive_task(bconn, tasks[0].id)

    detail = client.get(f"{PREFIX}/{project['slug']}").json()
    # The live count is zero…
    assert detail["card_rollup"]["total"] == 0
    # …but the delete gate must still see the archived card.
    assert detail["card_rollup"]["total_with_archived"] == 1


def test_archive_refuses_while_a_run_is_open(env):
    """U7 step 1: the shelf may not trap a resumable run — archive names
    the open run and refuses; cancel is the sanctioned way out."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    _save_and_activate_playbook(env, project)
    resp = client.post(f"{PREFIX}/{slug}/runs", json={})
    assert resp.status_code == 200, resp.text
    run = resp.json()["run"]

    # The fresh run is held at its checkpoint — the shelf must refuse.
    resp = client.post(f"{PREFIX}/{slug}/archive", json={})
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "open run" in detail and f"run {run['run_no']}" in detail

    # Cancel is the sanctioned way out…
    resp = client.post(f"{PREFIX}/{slug}/runs/{run['run_no']}/cancel", json={})
    assert resp.status_code == 200, resp.text
    # …and the shelf lands afterwards.
    archived = _archive(env, project)
    assert archived["archived"] is True


def test_cancel_still_works_on_an_archived_project(env):
    """Cancel *reduces* the record — the deliberately-open list keeps it
    working even on a shelved project."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    _save_and_activate_playbook(env, project)
    resp = client.post(f"{PREFIX}/{slug}/runs", json={})
    assert resp.status_code == 200, resp.text
    run = resp.json()["run"]
    # `blocked` is a card-level stall with no resume affordance — archive
    # tolerates it…
    with projects_db.connect_closing() as conn:
        projects_db.update_project_run(conn, run["id"], status="blocked")
    _archive(env, project)
    # …and cancel still lands on top of the shelf.
    resp = client.post(f"{PREFIX}/{slug}/runs/{run['run_no']}/cancel", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"


def test_delete_gate_counts_cards_it_cannot_see(env):
    """U8: the delete gate must agree with what the delete ROUTE counts —
    a principal-blind total, not the caller-visible one."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    for title in ("Shared card", "Ada's private card"):
        resp = client.post(f"{PREFIX}/{slug}/cards", json={"title": title})
        assert resp.status_code == 200, resp.text
    # One card becomes private to ada — invisible to leo.
    with kanban_db.connect_closing() as bconn:
        tasks = kanban_db.list_tasks(bconn, project_id=project["id"])
        private_id = next(
            t.id for t in tasks if t.title == "Ada's private card"
        )
        with kanban_db.write_txn(bconn):
            bconn.execute(
                "UPDATE tasks SET visibility = ? WHERE id = ?",
                (private("ada"), private_id),
            )

    # A non-owner lead joins the project — the owner sees every card,
    # so the visibility gap only shows for a lesser principal.
    client, state = env
    with projects_db.connect_closing() as conn:
        projects_db.add_project_member(
            conn, project_id=project["id"], user_id="lea", role="lead"
        )
    state["actor"] = LEAD_P

    detail = client.get(f"{PREFIX}/{slug}").json()
    # The caller-visible total sees one…
    assert detail["card_rollup"]["total_with_archived"] == 1
    # …but the delete gate shows what the route counts: both.
    assert detail["card_rollup"]["total_all_principals"] == 2

    state["actor"] = OWNER
    _archive(env, project)
    state["actor"] = LEAD_P
    resp = client.request("DELETE", f"{PREFIX}/{slug}", params={"confirm": slug})
    assert resp.status_code == 409
    assert "2 cards" in resp.json()["detail"]


def test_archive_refuses_an_old_open_run_beyond_the_page_window(env):
    """U10: the gate must not page — a waiting run 1 buried under 51 newer
    finished runs still blocks the shelf (fails against the limit=50 scan)."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]
    with projects_db.connect_closing() as conn:
        with projects_db.write_txn(conn):
            # Run 1 is stuck at a checkpoint…
            conn.execute(
                "INSERT INTO project_runs "
                "(id, project_id, run_no, trigger, triggered_by, profile, "
                " playbook_rev, status, started_at, trace_id) "
                "VALUES (?, ?, 1, 'manual', 'leo', 'default', 1, 'waiting', "
                " datetime('now'), NULL)",
                ("run_old", project["id"]),
            )
            # …under 51 finished runs — more than one page of the
            # newest-first listing.
            for n in range(2, 53):
                conn.execute(
                    "INSERT INTO project_runs "
                    "(id, project_id, run_no, trigger, triggered_by, profile, "
                    " playbook_rev, status, started_at, trace_id) "
                    "VALUES (?, ?, ?, 'manual', 'leo', 'default', 1, 'done', "
                    " datetime('now'), NULL)",
                    (f"run_{n}", project["id"], n),
                )

    resp = client.post(f"{PREFIX}/{slug}/archive", json={})
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "open run" in detail and "run 1 (waiting)" in detail

    # Still not shelved.
    with projects_db.connect_closing() as conn:
        row = conn.execute(
            "SELECT archived FROM projects WHERE id = ?", (project["id"],)
        ).fetchone()
    assert row["archived"] == 0


def test_run_detail_flags_stalled_run_and_lists_blocked_tree(env):
    """A ``running`` run whose cards have no worker behind them is orphaned:
    the detail read says ``stalled`` and lists the blocked tasks from the
    run's dependency tree (with the failure that blocked them) so the run
    page can offer stop / retry / repeat instead of a lying pill."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]

    with projects_db.connect_closing() as conn:
        run = projects_db.open_project_run(
            conn,
            project_id=project["id"],
            trigger="manual",
            triggered_by="leo",
            profile="default",
            playbook_rev=1,
        )
    with kanban_db.connect_closing() as bconn:
        # The decomposed subtask is a prerequisite of the run's card — the
        # card waits, todo, while the subtask blocks.
        sub = kanban_db.create_task(
            bconn,
            title="Extract objectives",
            project_id=project["id"],
            owner_user_id="leo",
            initial_status="running",
        )
        card = kanban_db.create_task(
            bconn,
            title="Draft the outline",
            project_id=project["id"],
            owner_user_id="leo",
            initial_status="running",
            parents=[sub],
        )
        assert kanban_db.block_task(bconn, sub, reason="worker died")
        with kanban_db.write_txn(bconn):
            bconn.execute(
                "UPDATE tasks SET last_failure_error = ? WHERE id = ?",
                ("worker exited cleanly (rc=0) — protocol violation", sub),
            )
            # The card waits on its blocked parent — todo, no worker.
            bconn.execute(
                "UPDATE tasks SET status = 'todo' WHERE id = ?", (card,)
            )
    with projects_db.connect_closing() as conn:
        projects_db.link_run_card(conn, run["id"], card, "draft-outline")

    resp = client.get(f"{PREFIX}/{slug}/runs/{run['run_no']}")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["stalled"] is True
    assert [t["task_id"] for t in payload["blocked_tasks"]] == [sub]
    assert "protocol violation" in payload["blocked_tasks"][0]["error"]
    # The run's own card stays a card — not duplicated as blocked work.
    assert [c["task_id"] for c in payload["cards"]] == [card]

    # A worker picking the card up makes the run honest again.
    with kanban_db.connect_closing() as bconn:
        with kanban_db.write_txn(bconn):
            bconn.execute(
                "UPDATE tasks SET status = 'running' WHERE id = ?", (card,)
            )
    payload = client.get(f"{PREFIX}/{slug}/runs/{run['run_no']}").json()
    assert payload["stalled"] is False


def test_run_detail_not_stalled_while_fresh_and_unblocked(env):
    """The stall flag must not cry wolf on a freshly opened run whose cards
    simply have not been claimed yet (the dispatcher needs a tick)."""
    project = _create_active_project(env)
    client, _state = env
    slug = project["slug"]

    with projects_db.connect_closing() as conn:
        run = projects_db.open_project_run(
            conn, project_id=project["id"], trigger="manual",
            triggered_by="leo", profile="default",
        )
    with kanban_db.connect_closing() as bconn:
        card = kanban_db.create_task(
            bconn,
            title="Draft the outline",
            project_id=project["id"],
            owner_user_id="leo",
            initial_status="running",
        )
        with kanban_db.write_txn(bconn):
            bconn.execute(
                "UPDATE tasks SET status = 'todo' WHERE id = ?", (card,)
            )
    with projects_db.connect_closing() as conn:
        projects_db.link_run_card(conn, run["id"], card, "draft-outline")

    payload = client.get(f"{PREFIX}/{slug}/runs/{run['run_no']}").json()
    assert payload["stalled"] is False
    assert payload["blocked_tasks"] == []


# ---------------------------------------------------------------------------
# Make v1 active & run 1 — one idempotent human act (the chat's project card)
# ---------------------------------------------------------------------------


def _planning_project_with_v1(env) -> tuple[str, int]:
    project = _create_active_project(env)
    client, _state = env
    with projects_db.connect_closing() as conn:
        projects_db.set_project_status(conn, project["id"], "planning")
    resp = client.post(
        f"{PREFIX}/{project['slug']}/playbook", json={"body": "v1", "steps": STEPS}
    )
    assert resp.status_code == 200, resp.text
    return project["slug"], resp.json()["rev"]


def _pid(env, slug) -> str:
    client, _state = env
    return client.get(f"{PREFIX}/{slug}").json()["id"]


def _runs(env, slug) -> list[int]:
    client, _state = env
    return [r["run_no"] for r in client.get(f"{PREFIX}/{slug}/runs").json()["runs"]]


def test_first_run_makes_the_proposal_active_and_starts_run_1(env):
    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["started"] is True and body["run"]["run_no"] == 1
    assert body["run"]["playbook_rev"] == rev
    detail = client.get(f"{PREFIX}/{slug}").json()
    assert detail["status"] == "active"
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"]["rev"] == rev
    assert _runs(env, slug) == [1]


def test_first_run_repeated_returns_run_1_and_starts_nothing(env):
    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    first = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={}).json()
    again = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    assert again.status_code == 200, again.text
    assert again.json()["started"] is False
    assert again.json()["run"]["id"] == first["run"]["id"]
    assert _runs(env, slug) == [1]


def test_concurrent_first_run_clicks_start_one_run(env):
    import threading

    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    barrier = threading.Barrier(2)
    results: list = []

    def click():
        barrier.wait()
        results.append(client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={}))

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
    assert sorted(r.json()["started"] for r in results) == [False, True]
    assert {r.json()["run"]["run_no"] for r in results} == {1}
    assert _runs(env, slug) == [1]


def test_first_run_that_loses_the_race_inside_the_start_returns_the_winner(env, monkeypatch):
    """Another process opens run 1 between this request's check and its
    start: the run row's transaction refuses, and the answer is that run."""
    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    real_start = projects_run.start_run

    def start_after_another(pconn, bconn, **kwargs):
        real_start(pconn, bconn, **kwargs)
        return real_start(pconn, bconn, **kwargs)

    monkeypatch.setattr(projects_run, "start_run", start_after_another)
    resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["started"] is False and resp.json()["run"]["run_no"] == 1
    assert _runs(env, slug) == [1]


def test_open_project_run_first_only_refuses_once_a_run_exists(env):
    _slug, _rev = _planning_project_with_v1(env)
    with projects_db.connect_closing() as conn:
        pid = _pid(env, _slug)
        projects_db.open_project_run(
            conn, project_id=pid, trigger="manual", profile="default"
        )
        projects_db.update_project_run(
            conn, projects_db.get_project_run(conn, pid, 1)["id"], status="done"
        )
        with pytest.raises(projects_db.FirstRunTaken):
            projects_db.open_project_run(
                conn, project_id=pid, trigger="manual", profile="default",
                first_only=True,
            )


def test_first_run_refuses_a_project_that_already_ran_and_changes_nothing(env):
    client, _state = env
    project = _create_active_project(env)
    slug = project["slug"]
    _save_and_activate_playbook(env, project)
    run = client.post(f"{PREFIX}/{slug}/runs", json={}).json()["run"]
    with projects_db.connect_closing() as conn:
        projects_db.update_project_run(conn, run["id"], status="done")
    v2 = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": STEPS}
    ).json()["rev"]
    resp = client.post(f"{PREFIX}/{slug}/playbook/{v2}/first-run", json={})
    assert resp.status_code == 409 and "already run" in resp.json()["detail"]
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"]["rev"] == 1
    assert _runs(env, slug) == [1]


@pytest.mark.parametrize("status", ["paused", "done"])
def test_first_run_refuses_a_project_that_is_not_planning_or_active(env, status):
    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    with projects_db.connect_closing() as conn:
        pid = _pid(env, slug)
        projects_db.set_project_status(conn, pid, status)
    resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    assert resp.status_code == 409 and status in resp.json()["detail"]
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"] is None
    assert _runs(env, slug) == []


def test_first_run_unknown_revision_is_404(env):
    client, _state = env
    slug, _rev = _planning_project_with_v1(env)
    assert client.post(f"{PREFIX}/{slug}/playbook/99/first-run", json={}).status_code == 404
    assert _runs(env, slug) == []


@pytest.mark.parametrize(
    "who,expected",
    [(MEMBER_P, 403), (VIEWER_P, 403)],
    ids=["member", "viewer"],
)
def test_first_run_is_for_a_lead_or_admin(env, who, expected):
    client, state = env
    slug, rev = _planning_project_with_v1(env)
    state["actor"] = who
    state["subject"] = who.user_id
    try:
        resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    finally:
        state["actor"] = OWNER
        state["subject"] = OWNER.user_id
    assert resp.status_code == expected
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"] is None
    assert _runs(env, slug) == []


def test_first_run_for_a_project_lead_who_is_an_instance_member(env):
    client, state = env
    slug, rev = _planning_project_with_v1(env)
    with projects_db.connect_closing() as conn:
        pid = _pid(env, slug)
        projects_db.add_project_member(conn, project_id=pid, user_id="lea", role="lead")
    state["actor"] = LEAD_P
    state["subject"] = LEAD_P.user_id
    try:
        resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    finally:
        state["actor"] = OWNER
        state["subject"] = OWNER.user_id
    assert resp.status_code == 200, resp.text
    assert resp.json()["started"] is True


def test_first_run_is_a_human_act(env):
    client, state = env
    slug, rev = _planning_project_with_v1(env)
    state["subject"] = ""
    try:
        resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    finally:
        state["subject"] = OWNER.user_id
    assert resp.status_code == 403 and "human" in resp.json()["detail"].lower()
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"] is None
    assert _runs(env, slug) == []


def test_first_run_that_loses_to_another_revision_leaves_the_winners_plan(env, monkeypatch):
    """Two tabs: one starts v2 between this request's check and its start.
    This v1 request is refused and v1 is not made active behind v2's run."""
    client, _state = env
    slug, v1 = _planning_project_with_v1(env)
    v2 = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": STEPS}
    ).json()["rev"]
    real_start = projects_run.start_run

    def other_tab_first(pconn, bconn, **kwargs):
        real_start(pconn, bconn, **{**kwargs, "playbook_rev": v2})
        return real_start(pconn, bconn, **kwargs)

    monkeypatch.setattr(projects_run, "start_run", other_tab_first)
    resp = client.post(f"{PREFIX}/{slug}/playbook/{v1}/first-run", json={})
    assert resp.status_code == 409, resp.text
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"]["rev"] == v2
    runs = client.get(f"{PREFIX}/{slug}/runs").json()["runs"]
    assert [(r["run_no"], r["playbook_rev"]) for r in runs] == [(1, v2)]


def test_first_run_archived_mid_request_stays_archived(env, monkeypatch):
    client, _state = env
    slug, rev = _planning_project_with_v1(env)
    pid = _pid(env, slug)
    real_start = projects_run.start_run

    def archived_meanwhile(pconn, bconn, **kwargs):
        projects_db.archive_project(pconn, pid)
        return real_start(pconn, bconn, **kwargs)

    monkeypatch.setattr(projects_run, "start_run", archived_meanwhile)
    resp = client.post(f"{PREFIX}/{slug}/playbook/{rev}/first-run", json={})
    assert resp.status_code == 409 and "archived" in resp.json()["detail"]
    with projects_db.connect_closing() as conn:
        row = projects_db.get_project(conn, pid)
    assert row.archived and row.status == "archived"
    assert client.get(f"{PREFIX}/{slug}/playbook").json()["active"] is None
    assert _runs(env, slug) == []


# ---------------------------------------------------------------------------
# Duplicate — a new project with the same method and none of the record
# ---------------------------------------------------------------------------

def test_duplicate_copies_the_method_and_starts_an_empty_record(env):
    project = _create_active_project(env, cadence="repeatable")
    rev = _save_and_activate_playbook(env, project)
    client, _state = env
    resp = client.post(
        f"{PREFIX}/{project['slug']}/directives",
        json={"kind": "directive", "body": "Always cite the source auction"},
    )
    assert resp.status_code == 200, resp.text
    with projects_db.connect_closing() as conn:
        projects_db.update_project_fields(
            conn, project["id"], {"toolsets": "research", "skills": "digest"}
        )
        out = projects_db.get_project_outputs(conn, project["id"])[0]
        projects_db.record_output_delivery(
            conn, output_id=out["id"], link_kind="file", link_ref="/tmp/x.md"
        )

    resp = client.post(f"{PREFIX}/{project['slug']}/duplicate", json={})
    assert resp.status_code == 200, resp.text
    copy = resp.json()
    assert copy["slug"] != project["slug"]
    assert copy["name"] == f"{project['name']} (copy)"
    assert copy["duplicated_from"] == project["slug"]
    assert copy["status"] == "planning"
    assert copy["cadence"] == "repeatable"
    assert copy["toolsets"] == "research"
    assert copy["skills"] == "digest"

    detail = client.get(f"{PREFIX}/{copy['slug']}").json()
    assert detail["runs"] == []
    assert [o["title"] for o in detail["outputs"]] == ["The Monday digest email"]
    assert all(o["status"] == "pending" for o in detail["outputs"])
    roles = {m["user_id"]: m["role"] for m in detail["members"]}
    assert roles == {"leo": "lead", "ada": "member", "vic": "viewer"}
    assert [p["profile"] for p in detail["profiles"]] == ["default"]

    playbook = client.get(f"{PREFIX}/{copy['slug']}/playbook").json()
    assert playbook["active"]["rev"] == 1
    assert playbook["active"]["body"] == "The weekly method"
    assert [s["key"] for s in playbook["active"]["steps"]] == [
        s["key"] for s in STEPS
    ]
    assert f"v{rev}" in (playbook["active"]["note"] or "")

    guidance = client.get(f"{PREFIX}/{copy['slug']}/directives").json()
    bodies = [d["body"] for d in guidance.get("directives", guidance)]
    assert "Always cite the source auction" in bodies

    # The source is untouched.
    source = client.get(f"{PREFIX}/{project['slug']}").json()
    assert source["status"] == "active"


def test_duplicate_takes_a_name_and_works_from_the_shelf(env):
    project = _create_active_project(env)
    _archive(env, project)
    client, _state = env
    resp = client.post(
        f"{PREFIX}/{project['slug']}/duplicate", json={"name": "Auction 111826"}
    )
    assert resp.status_code == 200, resp.text
    copy = resp.json()
    assert copy["name"] == "Auction 111826"
    assert copy["archived"] is False
    guidance = client.get(f"{PREFIX}/{copy['slug']}/directives").json()
    bodies = [d["body"] for d in guidance.get("directives", guidance)]
    assert not any(b.startswith("Project archived") for b in bodies)


def test_a_member_duplicates_and_leads_the_copy_a_viewer_cannot(env):
    project = _create_active_project(env)
    client, state = env
    state["actor"] = VIEWER_P
    assert client.post(f"{PREFIX}/{project['slug']}/duplicate").status_code == 403

    state["actor"] = MEMBER_P
    resp = client.post(f"{PREFIX}/{project['slug']}/duplicate")
    assert resp.status_code == 200, resp.text
    copy = resp.json()
    assert copy["owner_user_id"] == "ada"
    detail = client.get(f"{PREFIX}/{copy['slug']}").json()
    roles = {m["user_id"]: m["role"] for m in detail["members"]}
    assert roles["ada"] == "lead"


def test_duplicate_name_fits_the_limit():
    long = "x" * projects_db.NAME_MAX_CHARS
    name = projects_db.duplicate_name(long)
    assert name.endswith(" (copy)")
    assert len(name) == projects_db.NAME_MAX_CHARS
