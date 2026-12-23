"""A kanban card's worker runs for the card's owner, as a chat turn runs for
its person: the dispatcher starts it with a requester ticket for the owner,
and the worker binds the owner as its person. No owner, or an owner who is not
an active person, means no ticket and no person, so person-scoped tools
refuse rather than act as anyone else."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes_cli import principal_ticket as pt

REPO = Path(__file__).resolve().parents[2]


def _load_tools_cli():
    path = REPO / "deploy/hermes-tools-cli"
    loader = importlib.machinery.SourceFileLoader("hermes_tools_cli_card", str(path))
    spec = importlib.util.spec_from_loader("hermes_tools_cli_card", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    (home / "profiles" / "w").mkdir(parents=True)
    (home / "config.yaml").write_text("toolsets:\n  - kanban\n", encoding="utf-8")
    (home / "profiles" / "w" / "config.yaml").write_text("toolsets:\n  - kanban\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv(pt.ENV_VAR, raising=False)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    pt._CURRENT.set(None)
    return home


def _spawn_env(monkeypatch, tmp_path, **task_fields) -> dict:
    from hermes_cli import kanban_db as kb

    monkeypatch.setattr(kb, "_resolve_hermes_argv", lambda: ["hermes"])
    captured: dict = {}

    def fake_popen(cmd, *args, **kwargs):
        captured["env"] = dict(kwargs.get("env") or {})
        return SimpleNamespace(pid=4242)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    task = kb.Task(
        id="t_owner", title="scan", body=None, assignee="w", status="running",
        priority=0, created_by="leo", created_at=1, started_at=None,
        completed_at=None, workspace_kind="dir", workspace_path=None,
        claim_lock="lock", claim_expires=None, tenant=None, current_run_id=1,
        **task_fields,
    )
    kb._default_spawn(task, str(workspace))
    return captured["env"]


def test_a_card_worker_carries_a_ticket_for_the_cards_owner(root, monkeypatch, tmp_path):
    env = _spawn_env(monkeypatch, tmp_path, owner_user_id="leo")
    # The worker runs under its profile's home; the ticket is the root's.
    assert env["HERMES_HOME"] != str(root)
    assert pt.verify(env[pt.ENV_VAR], home=root) == "leo"
    assert pt.worker_requester(env) == "leo"


def test_a_card_without_an_owner_never_inherits_a_ticket(root, monkeypatch, tmp_path):
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("someone-else", ttl_seconds=60))
    env = _spawn_env(monkeypatch, tmp_path, owner_user_id=None)
    assert pt.ENV_VAR not in env


def test_the_ticket_outlasts_the_cards_runtime_cap(root, monkeypatch, tmp_path):
    env = _spawn_env(monkeypatch, tmp_path, owner_user_id="leo", max_runtime_seconds=6 * 3600)
    expires_ms = int(env[pt.ENV_VAR].split(".")[2])
    assert expires_ms > (time.time() + 6 * 3600) * 1000
    assert pt.verify(env[pt.ENV_VAR], home=root, now_ms=(time.time() + 7 * 3600) * 1000) is None


def test_only_a_card_worker_with_a_genuine_ticket_has_a_requester(root):
    ticket = pt.issue("leo", ttl_seconds=60)
    assert pt.worker_requester({pt.ENV_VAR: ticket}) is None
    assert pt.worker_requester({pt.ENV_VAR: ticket, "HERMES_KANBAN_TASK": "t_1"}) == "leo"
    forged = pt.sign("leo", b"x" * 64, int(time.time() * 1000) + 60_000)
    assert pt.worker_requester({pt.ENV_VAR: forged, "HERMES_KANBAN_TASK": "t_1"}) is None
    assert pt.issue(None, ttl_seconds=60) == ""


def _card_person(monkeypatch, resolved):
    from cron import scheduler
    from hermes_cli import cli_agent_setup_mixin as mixin

    seen = []

    def resolve(uid, hermes_home=None):
        seen.append(uid if hermes_home is None else (uid, str(hermes_home)))
        return resolved(hermes_home) if callable(resolved) else resolved

    monkeypatch.setattr(scheduler, "resolve_run_principal", resolve)
    return mixin._kanban_card_person(), seen


def test_the_worker_binds_the_cards_owner_as_its_person(root, monkeypatch):
    leo = SimpleNamespace(user_id="leo", role="owner")
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, seen = _card_person(monkeypatch, (leo, None))
    assert person is leo and seen == ["leo"]
    assert os.environ.get(pt.ENV_VAR)


def test_an_owner_who_is_gone_leaves_the_worker_with_no_person_and_no_ticket(root, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, _ = _card_person(monkeypatch, (None, "the job's owner leo is not an active person here"))
    assert person is None
    assert pt.ENV_VAR not in os.environ


def test_a_forged_ticket_binds_nobody_and_is_dropped(root, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.sign("leo", b"x" * 64, int(time.time() * 1000) + 60_000))
    person, seen = _card_person(monkeypatch, (SimpleNamespace(user_id="leo", role="owner"), None))
    assert person is None and seen == []
    assert pt.ENV_VAR not in os.environ


def test_outside_a_card_no_person_is_bound(root, monkeypatch):
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, seen = _card_person(monkeypatch, (SimpleNamespace(user_id="leo", role="owner"), None))
    assert person is None and seen == []


def test_the_card_terminal_reads_the_inbox_as_the_owner(root):
    cli = _load_tools_cli()
    ticket = pt.issue("leo", ttl_seconds=60)
    key = (root / pt.KEY_RELPATH).read_bytes().strip()
    argv = ["incomings", "list", "--unremembered"]
    out, passed = cli.as_requester(argv, argv, ticket, key, worker=True)
    assert out == ["incomings", "list", "--actor=leo", "--unremembered"]
    assert passed == ticket


def test_a_named_profile_card_terminal_passes_its_ticket_to_person_scoped_commands(root, monkeypatch):
    ticket = pt.issue("leo", ttl_seconds=60)
    monkeypatch.setenv("HERMES_HOME", str(root / "profiles" / "w"))
    assert pt.agent_requester({pt.ENV_VAR: ticket, "HERMES_KANBAN_TASK": "t_1"}) == "leo"
    with pytest.raises(pt.NoTicket):
        pt.agent_requester({pt.ENV_VAR: ticket})


def test_a_profile_without_a_people_store_binds_the_owner_from_the_root(root, monkeypatch):
    leo = SimpleNamespace(user_id="leo", role="owner")
    monkeypatch.setenv("HERMES_HOME", str(root / "profiles" / "w"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, seen = _card_person(monkeypatch, lambda home: (None, None) if home is None else (leo, None))
    assert person is leo
    assert seen == ["leo", ("leo", str(root))]
    assert os.environ.get(pt.ENV_VAR)


def test_a_profile_without_a_people_store_still_refuses_an_owner_gone_from_the_root(root, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(root / "profiles" / "w"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, _ = _card_person(
        monkeypatch,
        lambda home: (None, None) if home is None else (None, "the job's owner leo is not an active person here"),
    )
    assert person is None
    assert pt.ENV_VAR not in os.environ


def test_a_single_user_install_has_no_person_and_looks_nowhere_else(root, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    person, seen = _card_person(monkeypatch, (None, None))
    assert person is None and seen == ["leo"]
    assert pt.ENV_VAR not in os.environ


def test_a_worker_reads_the_roots_people_store_dsn_from_the_roots_env(root, monkeypatch):
    """The worker runs under its profile's home and never loaded the root's
    .env, where the live install keeps ``${DATABASE_URL}``."""
    from hermes_cli import access

    (root / "config.yaml").write_text(
        "toolsets:\n  - kanban\ndatastore:\n  supabase_app:\n    dsn: ${DATABASE_URL}\n",
        encoding="utf-8",
    )
    (root / ".env").write_text("DATABASE_URL=postgresql://u:p@db.example:5432/app\n", encoding="utf-8")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    seen = []

    class People:
        def __init__(self, store):
            self.dsn = store.dsn

        async def get(self, uid):
            seen.append((uid, self.dsn))
            return SimpleNamespace(user_id=uid, role="owner", active=True)

    monkeypatch.setattr(access, "PrincipalStore", People)
    monkeypatch.setenv("HERMES_HOME", str(root / "profiles" / "w"))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv(pt.ENV_VAR, pt.issue("leo", ttl_seconds=60))
    from hermes_cli import cli_agent_setup_mixin as mixin

    person = mixin._kanban_card_person()
    assert getattr(person, "user_id", None) == "leo"
    assert seen == [("leo", "postgresql://u:p@db.example:5432/app")]
    assert os.environ.get(pt.ENV_VAR)
    assert "DATABASE_URL" not in os.environ


def test_a_dsn_this_process_resolves_is_kept_over_the_homes_env(root, monkeypatch):
    from cron import scheduler
    from hermes_cli import access

    (root / "config.yaml").write_text(
        "datastore:\n  supabase_app:\n    dsn: ${DATABASE_URL}\n", encoding="utf-8"
    )
    (root / ".env").write_text("DATABASE_URL=postgresql://u:p@local.example:5432/app\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@managed.example:5432/app")
    seen = []

    class People:
        def __init__(self, store):
            self.dsn = store.dsn

        async def get(self, uid):
            seen.append(self.dsn)
            return SimpleNamespace(user_id=uid, role="owner", active=True)

    monkeypatch.setattr(access, "PrincipalStore", People)
    person, refused = scheduler.resolve_run_principal("leo", hermes_home=root)
    assert person.user_id == "leo" and refused is None
    assert seen == ["postgresql://u:p@managed.example:5432/app"]
