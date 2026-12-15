"""A board worker relays its live reasoning on the path the dispatcher uses.

The dispatcher spawns ``hermes chat -q "work kanban task <id>"`` without
``-Q``, so the relay must be attached when the agent is built, not only on
the quiet single-query branch.
"""

from hermes_cli import card_activity

from tests.cli.test_cli_provider_resolution import _import_cli


def _runtime_resolve(**kwargs):
    return {
        "provider": "openrouter",
        "api_mode": "chat_completions",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": "test-key",
        "source": "env/config",
    }


class _DummyAgent:
    def __init__(self, *args, **kwargs):
        self.reasoning_callback = kwargs.get("reasoning_callback")
        self.tool_start_callback = kwargs.get("tool_start_callback")
        self.tool_complete_callback = kwargs.get("tool_complete_callback")


def _shell(monkeypatch):
    cli = _import_cli()
    monkeypatch.setattr("hermes_cli.runtime_provider.resolve_runtime_provider", _runtime_resolve)
    monkeypatch.setattr("hermes_cli.runtime_provider.format_runtime_provider_error", lambda exc: str(exc))
    monkeypatch.setattr(cli, "AIAgent", _DummyAgent)
    return cli.HermesCLI(model="gpt-5", compact=True, max_turns=1)


def test_a_board_worker_agent_publishes_its_reasoning(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_CARD_ACTIVITY_DB", str(tmp_path / "card_activity.db"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_worker")
    shell = _shell(monkeypatch)

    assert shell._init_agent() is True
    shell.agent.reasoning_callback("Fetching the orders.\n")
    shell.agent.tool_start_callback("tc-1", "terminal", {"command": "ls"})
    shell.agent._card_activity_relay.close("Worker finished")

    events, finished, known = card_activity.read("t_worker")
    assert known and finished
    kinds = [(e["kind"], e.get("text") or e.get("name")) for e in events]
    assert ("reasoning", "Fetching the orders.") in kinds
    assert ("tool.start", "terminal") in kinds


def test_an_ordinary_cli_agent_opens_no_stream(tmp_path, monkeypatch):
    store = tmp_path / "card_activity.db"
    monkeypatch.setenv("HERMES_CARD_ACTIVITY_DB", str(store))
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    shell = _shell(monkeypatch)

    assert shell._init_agent() is True
    assert not hasattr(shell.agent, "_card_activity_relay")
    assert not store.exists()
