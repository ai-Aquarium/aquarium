"""The agent-settings HTTP surface — the iteration budget agent-home edits.

``agent.max_turns`` bounds every session on the box, so the properties that
matter are authority (owner only), validation, and that the value lands in
config.yaml where the next session reads it.
"""

from __future__ import annotations

from typing import Optional

import pytest
import yaml
from fastapi import HTTPException

from hermes_cli import agent_settings_api
from hermes_cli.access import Principal

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]
ADMIN = Principal(user_id="ada", display="Ada", role="admin")  # type: ignore[arg-type]


class _Request:
    def __init__(self, body: Optional[dict] = None) -> None:
        self.query_params: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        self._body = body or {}

    async def json(self) -> dict:
        return self._body


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump({"model": {"default": "keep-me"}, "agent": {"max_turns": 90}})
    )
    return tmp_path


def _bind(monkeypatch: pytest.MonkeyPatch, actor: Principal) -> None:
    async def _resolve(request, *, allow_as: bool = False):
        return actor

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )


def _on_disk(home) -> dict:
    return yaml.safe_load((home / "config.yaml").read_text())


@pytest.mark.asyncio
async def test_reads_the_configured_budget_and_the_default(home, monkeypatch) -> None:
    _bind(monkeypatch, ADMIN)
    payload = await agent_settings_api.get_agent_settings(_Request())
    assert payload["max_turns"] == 90
    from hermes_cli.config import DEFAULT_CONFIG

    assert payload["default_max_turns"] == DEFAULT_CONFIG["agent"]["max_turns"]
    assert payload["effective"] == "next_run"


@pytest.mark.asyncio
async def test_the_owner_sets_max_turns_without_touching_other_keys(
    home, monkeypatch
) -> None:
    _bind(monkeypatch, OWNER)
    payload = await agent_settings_api.update_agent_settings(
        _Request({"max_turns": 500})
    )
    assert payload["max_turns"] == 500
    on_disk = _on_disk(home)
    assert on_disk["agent"]["max_turns"] == 500
    assert on_disk["model"]["default"] == "keep-me"


@pytest.mark.asyncio
async def test_an_admin_cannot_change_the_budget(home, monkeypatch) -> None:
    _bind(monkeypatch, ADMIN)
    with pytest.raises(HTTPException) as excinfo:
        await agent_settings_api.update_agent_settings(_Request({"max_turns": 500}))
    assert excinfo.value.status_code == 403
    assert _on_disk(home)["agent"]["max_turns"] == 90


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [0, -5, agent_settings_api.MAX_TURNS_MAX + 1, "500", 12.5, True, None],
)
async def test_rejects_values_that_are_not_a_whole_number_in_range(
    home, monkeypatch, value
) -> None:
    _bind(monkeypatch, OWNER)
    with pytest.raises(HTTPException) as excinfo:
        await agent_settings_api.update_agent_settings(_Request({"max_turns": value}))
    assert excinfo.value.status_code == 400
    assert _on_disk(home)["agent"]["max_turns"] == 90


@pytest.mark.asyncio
async def test_a_managed_budget_is_refused(home, monkeypatch) -> None:
    _bind(monkeypatch, OWNER)
    monkeypatch.setattr(agent_settings_api, "_is_managed", lambda: True)
    with pytest.raises(HTTPException) as excinfo:
        await agent_settings_api.update_agent_settings(_Request({"max_turns": 500}))
    assert excinfo.value.status_code == 409


@pytest.mark.asyncio
async def test_an_unreadable_config_is_refused_not_overwritten(home, monkeypatch) -> None:
    _bind(monkeypatch, OWNER)
    broken = "model: {default: keep-me\nagent: [\n"
    (home / "config.yaml").write_text(broken)
    with pytest.raises(HTTPException) as exc:
        await agent_settings_api.update_agent_settings(_Request({"max_turns": 500}))
    assert exc.value.status_code == 409
    assert (home / "config.yaml").read_text() == broken


@pytest.mark.asyncio
async def test_other_managed_keys_keep_their_user_values(home, monkeypatch) -> None:
    _bind(monkeypatch, OWNER)
    (home / "config.yaml").write_text(
        yaml.safe_dump({"model": {"default": "keep-me"}, "agent": {"max_turns": 90}})
    )
    from hermes_cli import managed_scope

    monkeypatch.setattr(managed_scope, "managed_config_keys", lambda: {"model.default"})
    monkeypatch.setattr(
        managed_scope, "is_key_managed", lambda key: key == "model.default"
    )
    await agent_settings_api.update_agent_settings(_Request({"max_turns": 500}))
    on_disk = _on_disk(home)
    assert on_disk["agent"]["max_turns"] == 500
    assert on_disk["model"]["default"] == "keep-me"


@pytest.mark.asyncio
async def test_an_aliased_agent_section_only_changes_agent(home, monkeypatch) -> None:
    _bind(monkeypatch, OWNER)
    (home / "config.yaml").write_text(
        "agent: &shared {max_turns: 20}\ngoals: *shared\n"
    )
    await agent_settings_api.update_agent_settings(_Request({"max_turns": 500}))
    on_disk = _on_disk(home)
    assert on_disk["agent"]["max_turns"] == 500
    assert on_disk["goals"]["max_turns"] == 20
