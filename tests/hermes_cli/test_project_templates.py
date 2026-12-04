"""Project templates: a reusable method an agent starts projects from.

Behaviour contracts:

- A template holds a project's method (brief, outputs, playbook, guidance,
  settings, files to ask for) and never its record: no runs, cards, chat,
  deliveries, input files or memory.
- Using one starts a fresh project in ``planning`` with the caller as lead,
  the brief's ``{fields}`` filled in, and the template + version recorded.
- Editing the method writes a new version; a project already started keeps
  the version it started from, and an unchanged method writes nothing.
- Only the agent's owners and admins manage templates; anyone enrolled in an
  agent the template belongs to or is shared with may use it.
- Archiving hides it and refuses new projects; started projects are untouched.
"""

from __future__ import annotations

import argparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import (
    project_templates_api,
    projects_api,
    projects_cli,
    projects_db,
    projects_run,
)
from hermes_cli.access import Principal

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
MEMBER_P = Principal(user_id="ada", display="Ada", role="member")  # type: ignore[arg-type]

PREFIX = "/api/registry/projects"
TPL = "/api/registry/project-templates"

STEPS = [
    {"key": "gather", "title": "Collect the {auction date} lots"},
    {"key": "price", "title": "Price each lot", "depends_on": ["gather"]},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        projects_run, "_enabled_toolsets_for_profile",
        lambda profile: ["research", "web"],
    )
    monkeypatch.setattr(
        projects_run, "_available_skill_names", lambda profile: ["digest"]
    )
    monkeypatch.setattr(
        project_templates_api, "_known_profiles", lambda: {"default", "scout"}
    )
    state = {"actor": OWNER, "enrolled": set()}

    async def _resolve(request, *, allow_as=True):
        return state["actor"]

    async def _enrolled(user_id):
        return set(state["enrolled"])

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )
    async def _subject(request):
        return state["actor"].user_id

    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    monkeypatch.setattr(projects_api, "_interactive_subject", _subject)
    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(project_templates_api.router)
    return TestClient(app), state


def _project(client) -> dict:
    resp = client.post(PREFIX, json={
        "goal": "Price the {auction date} auction",
        "description": "Build the pricing workbook for the {auction date} sale.",
        "host_profile": "default",
        "outputs": [{"title": "Pricing workbook"}],
        "cadence": "repeatable",
    })
    assert resp.status_code == 200, resp.text
    project = resp.json()
    resp = client.post(f"{PREFIX}/{project['slug']}/playbook",
                       json={"body": "Method for {auction date}", "steps": STEPS})
    assert resp.status_code == 200, resp.text
    rev = resp.json()["rev"]
    assert client.post(f"{PREFIX}/{project['slug']}/playbook/{rev}/activate",
                       json={}).status_code == 200
    resp = client.post(f"{PREFIX}/{project['slug']}/directives",
                       json={"kind": "directive", "body": "Never read the answer sheet"})
    assert resp.status_code == 200, resp.text
    with projects_db.connect_closing() as conn:
        out = projects_db.get_project_outputs(conn, project["id"])[0]
        projects_db.record_output_delivery(
            conn, output_id=out["id"], link_kind="file", link_ref="/tmp/x.xlsx"
        )
        projects_db.add_project_member(
            conn, project_id=project["id"], user_id="ada", role="lead"
        )
    return project


def _save(client, project, **extra) -> dict:
    body = {"from_project": project["slug"], "name": "Auction pricing",
            "inputs": [{"title": "Raw auction workbook", "accept": ".xlsx"}], **extra}
    resp = client.post(TPL, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_save_as_template_keeps_the_method_not_the_record(env):
    client, _state = env
    project = _project(client)
    t = _save(client, project)
    assert t["owner_profile"] == "default"
    assert t["rev"] == 1
    assert t["fields"] == ["auction date"]
    assert t["step_count"] == 2 and t["output_count"] == 1
    assert t["inputs"] == [{"title": "Raw auction workbook", "accept": ".xlsx",
                            "required": True}]
    method = t["method"]
    assert method["guidance"] == ["Never read the answer sheet"]
    assert method["settings"]["cadence"] == "repeatable"
    assert set(method) == {"goal", "description", "outputs", "playbook",
                           "guidance", "settings", "inputs"}


def test_only_owners_and_admins_manage_templates(env):
    client, state = env
    project = _project(client)
    t = _save(client, project)
    state["actor"] = MEMBER_P  # a project lead, not an agent admin
    state["enrolled"] = {"default"}
    assert client.post(TPL, json={"from_project": project["slug"]}).status_code == 403
    assert client.patch(f"{TPL}/{t['slug']}", json={"name": "x"}).status_code == 403
    assert client.post(f"{TPL}/{t['slug']}/archive").status_code == 403
    assert client.put(f"{TPL}/{t['slug']}/profiles",
                      json={"profiles": ["scout"]}).status_code == 403
    listed = client.get(TPL).json()
    assert [i["slug"] for i in listed["items"]] == [t["slug"]]
    assert listed["can_manage"] is False


def test_use_template_starts_a_fresh_project(env):
    client, state = env
    project = _project(client)
    t = _save(client, project)
    state["actor"] = MEMBER_P
    state["enrolled"] = {"default"}
    resp = client.post(f"{TPL}/{t['slug']}/use", json={})
    assert resp.status_code == 422 and "auction date" in resp.text

    resp = client.post(f"{TPL}/{t['slug']}/use",
                       json={"name": "Auction 120226", "values": {"auction date": "12/02"}})
    assert resp.status_code == 200, resp.text
    fresh = resp.json()
    assert fresh["name"] == "Auction 120226"
    assert fresh["status"] == "planning"
    assert fresh["goal"] == "Price the 12/02 auction"
    assert fresh["template_id"] == t["id"] and fresh["template_rev"] == 1
    assert fresh["cadence"] == "repeatable"

    detail = client.get(f"{PREFIX}/{fresh['slug']}").json()
    assert detail["runs"] == []
    assert [(o["title"], o["status"]) for o in detail["outputs"]] == [
        ("Pricing workbook", "pending")
    ]
    assert {m["user_id"]: m["role"] for m in detail["members"]} == {"ada": "lead"}
    assert [p["profile"] for p in detail["profiles"]] == ["default"]
    playbook = client.get(f"{PREFIX}/{fresh['slug']}/playbook").json()["active"]
    assert playbook["rev"] == 1 and playbook["body"] == "Method for 12/02"
    guidance = client.get(f"{PREFIX}/{fresh['slug']}/directives").json()
    assert [d["body"] for d in guidance.get("directives", guidance)] == [
        "Never read the answer sheet"
    ]
    with projects_db.connect_closing() as conn:
        assert projects_db.get_project(conn, fresh["id"]).folders == []

    # The source project is untouched; the template counts its use.
    source = client.get(f"{PREFIX}/{project['slug']}").json()
    assert source["template_id"] is None
    assert [o["title"] for o in source["outputs"]] == ["Pricing workbook"]
    state["actor"] = OWNER
    again = client.get(f"{TPL}/{t['slug']}").json()
    assert again["used_count"] == 1
    assert [p["slug"] for p in again["projects"]] == [fresh["slug"]]


def test_editing_the_method_is_a_new_version(env):
    client, _state = env
    t = _save(client, _project(client))
    started = client.post(f"{TPL}/{t['slug']}/use",
                          json={"values": {"auction date": "12/02"}}).json()
    resp = client.patch(f"{TPL}/{t['slug']}",
                        json={"method": {"guidance": ["Cite every comparable"]},
                              "note": "stricter"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["rev"] == 2 and resp.json()["new_rev"] == 2
    same = client.patch(f"{TPL}/{t['slug']}",
                        json={"method": {"guidance": ["Cite every comparable"]}})
    assert same.json()["new_rev"] is None
    detail = client.get(f"{TPL}/{t['slug']}").json()
    assert [r["rev"] for r in detail["revs"]] == [2, 1]
    assert client.get(f"{PREFIX}/{started['slug']}").json()["template_rev"] == 1
    bad = client.patch(f"{TPL}/{t['slug']}", json={"method": {"outputs": []}})
    assert bad.status_code == 422


def test_sharing_controls_who_can_use_it(env):
    client, state = env
    t = _save(client, _project(client))
    state["actor"] = MEMBER_P
    state["enrolled"] = {"scout"}
    assert client.get(TPL).json()["items"] == []
    assert client.get(f"{TPL}/{t['slug']}").status_code == 404
    assert client.post(f"{TPL}/{t['slug']}/use", json={}).status_code == 404

    state["actor"] = OWNER
    resp = client.put(f"{TPL}/{t['slug']}/profiles", json={"profiles": ["scout"]})
    assert resp.status_code == 200 and resp.json()["shared_with"] == ["scout"]
    assert client.put(f"{TPL}/{t['slug']}/profiles",
                      json={"profiles": ["nobody"]}).status_code == 422

    state["actor"] = MEMBER_P
    assert [i["slug"] for i in client.get(TPL, params={"profile": "scout"}).json()["items"]] == [t["slug"]]
    # Their agent hosts it; the template's own agent is not theirs to use.
    assert client.post(f"{TPL}/{t['slug']}/use",
                       json={"values": {"auction date": "1"}}).status_code == 403
    resp = client.post(f"{TPL}/{t['slug']}/use",
                       json={"host_profile": "scout", "values": {"auction date": "1"}})
    assert resp.status_code == 200, resp.text
    assert resp.json()["host_profile"] == "scout"


def test_archive_hides_it_and_keeps_started_projects(env):
    client, _state = env
    t = _save(client, _project(client))
    started = client.post(f"{TPL}/{t['slug']}/use",
                          json={"values": {"auction date": "1"}}).json()
    assert client.post(f"{TPL}/{t['slug']}/archive").json()["archived"] is True
    assert client.get(TPL).json()["items"] == []
    assert [i["slug"] for i in client.get(TPL, params={"archived": "true"}).json()["items"]] == [t["slug"]]
    assert client.post(f"{TPL}/{t['slug']}/use",
                       json={"values": {"auction date": "1"}}).status_code == 409
    assert client.get(f"{PREFIX}/{started['slug']}").status_code == 200
    assert client.post(f"{TPL}/{t['slug']}/restore").json()["archived"] is False


def test_blank_template_is_validated(env):
    client, _state = env
    method = {"goal": "Weekly market brief", "description": "Summarise the week",
              "outputs": ["Brief"], "playbook": {"body": "", "steps": STEPS[:1]}}
    resp = client.post(TPL, json={"name": "Market brief", "owner_profile": "scout",
                                  "method": method})
    assert resp.status_code == 200, resp.text
    assert resp.json()["owner_profile"] == "scout"
    assert resp.json()["slug"] == "market-brief"
    again = client.post(TPL, json={"name": "Market brief", "owner_profile": "scout",
                                   "method": method}).json()
    assert again["slug"] == "market-brief-2"
    no_out = {**method, "outputs": []}
    assert client.post(TPL, json={"name": "x", "owner_profile": "scout",
                                  "method": no_out}).status_code == 422
    assert client.post(TPL, json={"name": "x", "owner_profile": "ghost",
                                  "method": method}).status_code == 422


def test_cli_saves_and_uses_a_template(env, capsys, monkeypatch):
    client, _state = env
    project = _project(client)
    api = projects_cli._Api(OWNER)
    try:
        def ns(action, ref="", **kw):
            base = dict(template_action=action, ref=ref, name=None, profile=None,
                        set=[], input=[], with_profile=[], archived=False, json=False)
            base.update(kw)
            return argparse.Namespace(**base)

        assert projects_cli._cmd_template(
            api, ns("save", project["slug"], name="Auction pricing",
                    input=["Raw auction workbook"])) == 0
        assert "Saved" in capsys.readouterr().out
        assert projects_cli._cmd_template(api, ns("list")) == 0
        assert "auction-pricing" in capsys.readouterr().out
        assert projects_cli._cmd_template(
            api, ns("use", "auction-pricing", set=["auction date=12/09"])) == 0
        assert "Created" in capsys.readouterr().out
        assert projects_cli._cmd_template(api, ns("use", "auction-pricing", set=["bad"])) == 2
    finally:
        api.close()
