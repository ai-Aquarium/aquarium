"""Per-user project pins (``user_prefs`` + ``/api/registry/project-pins``)."""

from __future__ import annotations

import pytest

from hermes_cli import projects_api, user_prefs

from tests.hermes_cli.test_projects_api import (  # noqa: F401 - fixture
    MEMBER_P,
    OWNER,
    STRANGER,
    _create,
    env,
)


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    import hermes_constants

    monkeypatch.setattr(hermes_constants, "get_default_hermes_root", lambda: tmp_path)
    return tmp_path


def test_project_pins_dedup_order_cap_and_kept_apart_from_tool_pins(isolated_root):
    assert user_prefs.get_project_pins("leo") == []
    user_prefs.set_tool_pins("leo", ["app-1"])

    saved = user_prefs.set_project_pins("leo", ["p2", "p1", "p2", "  p3  ", ""])
    assert saved == ["p2", "p1", "p3"]
    assert user_prefs.get_project_pins("leo") == ["p2", "p1", "p3"]
    assert user_prefs.get_project_pins("ada") == []
    assert user_prefs.get_tool_pins("leo") == ["app-1"]

    capped = user_prefs.set_project_pins("leo", [f"p-{i}" for i in range(70)])
    assert len(capped) == user_prefs.MAX_PROJECT_PINS == 50
    assert capped[0] == "p-0" and capped[-1] == "p-49"

    with pytest.raises(ValueError):
        user_prefs.set_project_pins("leo", "p1")
    with pytest.raises(ValueError):
        user_prefs.set_project_pins("leo", [1])


def test_pins_route_keeps_order_drops_unreadable_and_hides_archived(env, isolated_root):
    client, state = env
    client.app.include_router(projects_api.pins_router)
    first = _create(env, body={"name": "First", "visibility": "private"})
    second = _create(env, body={"name": "Second", "visibility": "private"})
    hidden = _create(env, body={"name": "Hidden", "visibility": "private"}, actor=MEMBER_P)

    assert client.get("/api/registry/project-pins").json() == {"pins": [], "projects": []}
    assert client.put("/api/registry/project-pins", json={"pins": "x"}).status_code == 400
    assert client.put("/api/registry/project-pins", json={"pins": [1]}).status_code == 400

    # Owner reads everything; a stranger's view narrows to what it can read.
    state["actor"] = STRANGER
    res = client.put(
        "/api/registry/project-pins",
        json={"pins": [second["id"], "missing", first["id"], second["id"]]},
    )
    assert res.status_code == 200
    assert res.json() == {"pins": [], "projects": []}

    state["actor"] = MEMBER_P
    res = client.put(
        "/api/registry/project-pins",
        json={"pins": [second["id"], hidden["id"], first["id"], "missing"]},
    ).json()
    assert res["pins"] == [hidden["id"]]

    state["actor"] = OWNER
    res = client.put(
        "/api/registry/project-pins",
        json={"pins": [second["id"], "missing", first["id"], second["id"]]},
    ).json()
    assert res["pins"] == [second["id"], first["id"]]
    tiles = res["projects"]
    assert [t["slug"] for t in tiles] == [second["slug"], first["slug"]]
    assert all(t["ref"] and t["ref"].startswith("P") for t in tiles)
    assert {t["health"] for t in tiles} <= {"ok", "attention", "stalled"}
    assert user_prefs.get_project_pins("leo") == [second["id"], first["id"]]

    # Archived: off the bar, still pinned; back once restored.
    assert client.post(f"/api/registry/projects/{second['slug']}/archive").status_code == 200
    got = client.get("/api/registry/project-pins").json()
    assert got["pins"] == [second["id"], first["id"]]
    assert [t["slug"] for t in got["projects"]] == [first["slug"]]
    assert client.post(f"/api/registry/projects/{second['slug']}/restore").status_code == 200
    got = client.get("/api/registry/project-pins").json()
    assert [t["slug"] for t in got["projects"]] == [second["slug"], first["slug"]]


def test_a_project_slugged_pins_still_opens(env, isolated_root):
    client, _state = env
    client.app.include_router(projects_api.pins_router)
    project = _create(env, body={"name": "Pins"})
    assert project["slug"] == "pins"
    res = client.get("/api/registry/projects/pins")
    assert res.status_code == 200
    assert res.json()["id"] == project["id"]
