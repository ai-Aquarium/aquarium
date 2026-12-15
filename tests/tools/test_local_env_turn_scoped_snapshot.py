"""The terminal's env snapshot never carries a chat turn's requester ticket.

The snapshot is captured once and sourced before every command; a ticket saved
in it put an earlier turn's (expired) ticket back over the current one, so
`hermes projects` refused a long chat with "no valid requester ticket".
"""

import os

import pytest

from hermes_cli import principal_ticket
from tools.environments.local import LocalEnvironment


@pytest.fixture
def bound_ticket():
    token = principal_ticket._CURRENT.set(("v1.old.1.sig", None))
    try:
        yield
    finally:
        principal_ticket._CURRENT.reset(token)


def _bind(value):
    principal_ticket._CURRENT.set((value, None))


def test_each_command_sees_the_current_turns_ticket(bound_ticket, monkeypatch):
    monkeypatch.setattr(
        principal_ticket, "current",
        lambda: (principal_ticket._CURRENT.get() or ("", None))[0],
    )
    env = LocalEnvironment(cwd="/tmp", timeout=10)
    try:
        with open(env._snapshot_path, encoding="utf-8") as fh:
            assert "HERMES_PRINCIPAL_TICKET" not in fh.read()
        _bind("v1.new.2.sig")
        out = env.execute(
            "echo T=$HERMES_PRINCIPAL_TICKET; export KEEP=1 HERMES_SESSION_MINE=2"
        )["output"]
        assert "T=v1.new.2.sig" in out
        _bind("v1.newer.3.sig")
        out = env.execute(
            "echo T=$HERMES_PRINCIPAL_TICKET K=$KEEP M=$HERMES_SESSION_MINE"
        )["output"]
        # The current ticket wins; the user's own exports still persist.
        assert "T=v1.newer.3.sig K=1 M=2" in out
        with open(env._snapshot_path, encoding="utf-8") as fh:
            assert "HERMES_PRINCIPAL_TICKET" not in fh.read()
    finally:
        env.cleanup()
