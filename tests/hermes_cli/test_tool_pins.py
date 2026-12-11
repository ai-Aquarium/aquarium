"""Tests for per-user tool pins (``user_prefs`` + ``/api/me/tool-pins``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hermes_cli import tools_api, user_prefs


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    import hermes_constants

    monkeypatch.setattr(hermes_constants, "get_default_hermes_root", lambda: tmp_path)
    return tmp_path


def test_user_prefs_tool_pins_dedup_order_and_cap(isolated_root):
    assert user_prefs.get_tool_pins("leo") == []

    saved = user_prefs.set_tool_pins("leo", ["t2", "t1", "t2", "  t3  ", ""])
    assert saved == ["t2", "t1", "t3"]
    assert user_prefs.get_tool_pins("leo") == ["t2", "t1", "t3"]
    assert user_prefs.get_tool_pins("ada") == []

    # Capped at 50, preserving order.
    many = [f"tool-{i}" for i in range(70)]
    capped = user_prefs.set_tool_pins("leo", many)
    assert len(capped) == user_prefs.MAX_TOOL_PINS == 50
    assert capped[0] == "tool-0" and capped[-1] == "tool-49"


def test_tool_pins_routes_filter_external_and_unreadable(isolated_root, monkeypatch):
    from starlette.testclient import TestClient
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    state = {
        "actor": SimpleNamespace(user_id="leo", role="member", is_owner=False),
        "tools": [
            SimpleNamespace(id="app-local-1", kind="in_house", hosting="local"),
            SimpleNamespace(id="app-local-2", kind="in_house", hosting="local"),
            SimpleNamespace(id="app-helper", kind="in_house", hosting=None),
            SimpleNamespace(id="app-ext-kind", kind="external", hosting="external"),
            SimpleNamespace(id="app-ext-host", kind="in_house", hosting="external"),
        ],
    }

    async def _principal(request):
        return state["actor"]

    async def _visible(viewer):
        return {
            str(t.id)
            for t in state["tools"]
            if t.kind != "external" and t.hosting != "external"
        }

    monkeypatch.setattr(tools_api, "_principal", _principal)
    monkeypatch.setattr(tools_api, "_visible_internal_tool_ids", _visible)

    client = TestClient(app)
    client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN

    # Unauthenticated fails closed.
    assert TestClient(app).get("/api/me/tool-pins").status_code == 401
    assert TestClient(app).put("/api/me/tool-pins", json={"pins": []}).status_code == 401

    # Invalid body -> 400.
    assert client.put("/api/me/tool-pins", json={"pins": "not-a-list"}).status_code == 400
    assert client.put("/api/me/tool-pins", json={"pins": [123]}).status_code == 400

    # PUT strips external apps, unknown/unreadable ids, and duplicates while keeping order.
    res = client.put(
        "/api/me/tool-pins",
        json={
            "pins": [
                "app-local-2",
                "app-ext-kind",
                "app-ext-host",
                "secret-other-user-app",
                "app-local-1",
                "app-local-2",
                "app-helper",
            ]
        },
    )
    assert res.status_code == 200
    assert res.json() == {"pins": ["app-local-2", "app-local-1", "app-helper"]}

    # GET returns saved visible pins in order.
    assert client.get("/api/me/tool-pins").json() == {
        "pins": ["app-local-2", "app-local-1", "app-helper"]
    }

    # On read, pins that disappeared or became invisible are silently dropped.
    state["tools"] = [SimpleNamespace(id="app-local-1", kind="in_house", hosting="local")]
    assert client.get("/api/me/tool-pins").json() == {"pins": ["app-local-1"]}

    # Isolated per user.
    state["actor"] = SimpleNamespace(user_id="ada", role="member", is_owner=False)
    assert client.get("/api/me/tool-pins").json() == {"pins": []}
