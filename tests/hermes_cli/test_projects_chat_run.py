""""Run it" in the project chat: the agent opens a real run, and makes the
plan active on the way only for a lead/admin in their own project chat turn."""

from __future__ import annotations

import pytest

from hermes_cli import projects_api, projects_chat_api, projects_db
from hermes_cli.access import Principal
from tests.hermes_cli.test_projects_api_lifecycle import (  # noqa: F401 - env is a fixture
    PREFIX,
    STEPS,
    _create_active_project,
    _save_and_activate_playbook,
    env,
)

ADA = Principal(user_id="ada", display="Ada", role="member")  # type: ignore[arg-type]
NEW_STEPS = STEPS + [
    {"key": "archive", "title": "Archive the report", "depends_on": ["send"]}
]


@pytest.fixture
def chat(env, monkeypatch):
    client, state = env
    project = _create_active_project(env)
    v1 = _save_and_activate_playbook(env, project)
    turn = {"user_id": "leo", "session_id": "home_1_chat"}
    linked = {("leo", "home_1_chat"), ("ada", "home_2_chat")}

    async def _turn(request):
        return turn

    monkeypatch.setattr(projects_api, "_chat_turn", _turn)
    monkeypatch.setattr(
        projects_chat_api, "is_project_chat",
        lambda project_id, user_id, sid: (user_id, sid) in linked,
    )
    state["subject"] = None  # the agent's terminal: no signed-in session
    return {"client": client, "state": state, "project": project, "v1": v1,
            "turn": turn, "linked": linked, "slug": project["slug"]}


def _draft(chat, steps=NEW_STEPS, user="leo"):
    with projects_db.connect_closing() as conn:
        projects_db.put_playbook_draft(
            conn, project_id=chat["project"]["id"], user_id=user, steps=steps,
            updated_by="agent",
        )


def _active_rev(chat):
    with projects_db.connect_closing() as conn:
        return projects_db.get_playbook(conn, chat["project"]["id"])["rev"]


def _runs(chat):
    with projects_db.connect_closing() as conn:
        return projects_db.list_project_runs(conn, chat["project"]["id"])


def test_asked_in_the_chat_the_agent_runs_the_draft(chat):
    _draft(chat)
    resp = chat["client"].post(f"{PREFIX}/{chat['slug']}/runs", json={"from_draft": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["activated_rev"] == 2 and body["plan_changed"] is True
    assert body["run"]["playbook_rev"] == 2 and body["run"]["run_no"] == 1
    assert body["run_ref"].endswith("-R1")
    assert "project chat" in (body["run"]["note"] or "")
    assert _active_rev(chat) == 2
    with projects_db.connect_closing() as conn:
        assert projects_db.get_playbook_draft(conn, chat["project"]["id"], "leo") is None
        activity = projects_db.list_project_activity(conn, chat["project"]["id"])
    activated = [a for a in activity if a["action"] == "playbook_activated"]
    assert any(
        (a.get("detail") or {}).get("via") == "project chat"
        and (a.get("detail") or {}).get("by") == "agent"
        for a in activated
    ), activated
    # A retry has no draft left to save, and opens nothing more.
    again = chat["client"].post(f"{PREFIX}/{chat['slug']}/runs", json={"from_draft": True})
    assert again.status_code == 404
    assert len(_runs(chat)) == 1


def test_a_plain_run_uses_the_active_plan(chat):
    resp = chat["client"].post(f"{PREFIX}/{chat['slug']}/runs", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run"]["playbook_rev"] == chat["v1"]
    assert "activated_rev" not in resp.json()


@pytest.mark.parametrize("break_it", ["other chat", "no turn", "someone else"])
def test_activation_needs_the_askers_own_project_chat_turn(chat, monkeypatch, break_it):
    _draft(chat)
    if break_it == "other chat":
        chat["turn"]["session_id"] = "home_9_elsewhere"
    elif break_it == "no turn":
        async def _none(request):
            return None

        monkeypatch.setattr(projects_api, "_chat_turn", _none)
    else:
        chat["turn"]["user_id"] = "ada"
    resp = chat["client"].post(f"{PREFIX}/{chat['slug']}/runs", json={"from_draft": True})
    assert resp.status_code == 403, resp.text
    # Nothing saved, activated or started.
    assert _active_rev(chat) == chat["v1"]
    assert _runs(chat) == []
    with projects_db.connect_closing() as conn:
        assert projects_db.get_playbook_draft(conn, chat["project"]["id"], "leo") is not None


def test_a_member_cannot_activate_even_in_their_chat(chat):
    chat["state"]["actor"] = ADA
    chat["turn"].update(user_id="ada", session_id="home_2_chat")
    _draft(chat, user="ada")
    resp = chat["client"].post(f"{PREFIX}/{chat['slug']}/runs", json={"from_draft": True})
    assert resp.status_code == 403
    assert "lead or an admin" in resp.json()["detail"]
    assert _runs(chat) == []


def test_a_scheduled_run_never_activates(chat):
    resp = chat["client"].post(
        f"{PREFIX}/{chat['slug']}/runs",
        json={"activate": True, "playbook_rev": chat["v1"], "trigger": "schedule"},
    )
    assert resp.status_code == 422


def test_the_agent_cannot_run_a_revision_nobody_made_active(chat):
    client, slug = chat["client"], chat["slug"]
    resp = client.post(f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": NEW_STEPS})
    assert resp.status_code == 200, resp.text
    rev = resp.json()["rev"]
    resp = client.post(f"{PREFIX}/{slug}/runs", json={"playbook_rev": rev})
    assert resp.status_code == 409, resp.text
    assert _runs(chat) == []
    # Asked in the chat, --activate makes it active and runs it.
    resp = client.post(f"{PREFIX}/{slug}/runs", json={"playbook_rev": rev, "activate": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["activated_rev"] == rev and _active_rev(chat) == rev


def test_a_person_in_the_app_still_picks_any_revision(chat):
    client, slug = chat["client"], chat["slug"]
    rev = client.post(
        f"{PREFIX}/{slug}/playbook", json={"body": "v2", "steps": NEW_STEPS}
    ).json()["rev"]
    chat["state"]["subject"] = "leo"
    resp = client.post(f"{PREFIX}/{slug}/runs", json={"playbook_rev": rev})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run"]["playbook_rev"] == rev
    assert _active_rev(chat) == chat["v1"]
