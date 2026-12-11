"""Each person's chat works in its own folder (real local shell)."""

from __future__ import annotations

import contextvars
import json
from pathlib import Path

import pytest

import tools.file_tools as file_tools
import tools.terminal_tool as terminal_tool
from tools.access_policy import acting_as, chat_folder
from tools.environments.local import LocalEnvironment


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes_home = tmp_path / "home"
    (hermes_home / "workspaces").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    return hermes_home


@pytest.fixture
def shell(home, monkeypatch):
    configured = str(home / "workspaces")
    env = LocalEnvironment(cwd=configured, timeout=30)
    monkeypatch.setattr(terminal_tool, "_active_environments", {"default": env})
    monkeypatch.setattr(terminal_tool, "_last_activity", {})
    monkeypatch.setattr(terminal_tool, "_task_env_overrides", {})
    monkeypatch.setattr(terminal_tool, "_chat_cwds", {})
    monkeypatch.setattr(terminal_tool, "_start_cleanup_thread", lambda: None)
    monkeypatch.setattr(terminal_tool, "_get_env_config", lambda: {
        "env_type": "local", "cwd": configured, "timeout": 30, "lifetime_seconds": 3600,
    })
    monkeypatch.setattr(terminal_tool, "_check_all_guards", lambda *a, **k: {"approved": True})
    yield env
    env.cleanup()


def run(command, chat, user="leo", **kw):
    with acting_as(user, "owner", session_key=chat):
        out = json.loads(terminal_tool.terminal_tool(command=command, task_id=chat, **kw))
    assert out["exit_code"] == 0, out
    return out["output"].strip()


def test_folder_is_per_person_and_chat(home):
    with acting_as("leo", "owner"):
        a = chat_folder("chat-a")
        assert a == (home / "workspaces" / "leo" / "chats" / "chat-a").resolve()
        assert chat_folder("chat-a") == a
        assert chat_folder("chat-b") != a
        evil = chat_folder("../../etc")
        assert evil.parent == a.parent
    with acting_as("mia", "owner"):
        assert chat_folder("chat-a").parent.parent.name == "mia"
    assert chat_folder("chat-a") is None


def test_each_chat_starts_in_its_folder_and_keeps_its_own_cd(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    b = home / "workspaces" / "leo" / "chats" / "chat-b"
    assert run("pwd", "chat-a") == str(a)
    run("mkdir -p sub && cd sub", "chat-a")
    assert run("pwd", "chat-b") == str(b)
    assert run("pwd", "chat-a") == str(a / "sub")
    assert run("pwd", "chat-b", workdir="/") == "/"
    assert run("pwd", "chat-a") == str(a / "sub")


def test_temp_files_land_in_the_chat_folder(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    assert Path(run("mktemp", "chat-a")).parent == a
    assert run("python3 -c 'import tempfile; print(tempfile.gettempdir())'", "chat-a") == str(a)


def test_background_command_runs_in_the_chat_folder(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    with acting_as("leo", "owner", session_key="chat-a"):
        out = json.loads(terminal_tool.terminal_tool(
            command="pwd > where.txt; echo $TMPDIR >> where.txt", task_id="chat-a", background=True))
    assert out.get("session_id"), out
    from tools.process_registry import process_registry

    process_registry.wait(out["session_id"], timeout=10)
    assert (a / "where.txt").read_text().split() == [str(a), str(a)]


def test_kanban_card_and_cli_keep_their_workspace(home, shell, monkeypatch):
    configured = str(home / "workspaces")
    assert run("pwd", "default") == configured
    with acting_as(None, None, trusted_local=True):
        out = json.loads(terminal_tool.terminal_tool(command="pwd", task_id="cli-chat"))
    assert out["output"].strip() == configured
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_123")
    assert run("pwd", "card-chat") == configured
    assert not (home / "workspaces" / "leo" / "chats" / "card-chat").exists()


def test_file_tools_resolve_relative_paths_in_the_chat_folder(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    with acting_as("leo", "owner", session_key="chat-a"):
        assert file_tools._resolve_path_for_task("photo.jpg", "chat-a") == a / "photo.jpg"
    run("mkdir -p sub && cd sub", "chat-a")
    with acting_as("leo", "owner", session_key="chat-a"):
        assert file_tools._resolve_path_for_task("photo.jpg", "chat-a") == a / "sub" / "photo.jpg"
    with acting_as("leo", "owner", session_key="chat-b"):
        b = home / "workspaces" / "leo" / "chats" / "chat-b"
        assert file_tools._resolve_path_for_task("photo.jpg", "chat-b") == b / "photo.jpg"


def test_vision_reads_a_relative_path_from_the_chat_folder(home, shell):
    from tools.vision_tools import _local_relative

    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    with acting_as("leo", "owner", session_key="chat-a"):
        assert _local_relative("./photo.jpg", "chat-a") == str(a / "photo.jpg")
        assert _local_relative("/abs/photo.jpg", "chat-a") == "/abs/photo.jpg"
        assert _local_relative("https://x.test/p.jpg", "chat-a") == "https://x.test/p.jpg"


def test_a_planted_symlink_is_not_followed(home, tmp_path):
    shared = tmp_path / "skills"
    shared.mkdir(mode=0o755)
    (home / "workspaces" / "leo").symlink_to(shared)
    with acting_as("leo", "owner"):
        assert chat_folder("chat-a") is None
    assert not (shared / "chats").exists()
    assert shared.stat().st_mode & 0o7777 == 0o755


def test_compression_keeps_the_chat_folder(home, shell):
    from hermes_state import SessionDB

    db = SessionDB(db_path=home / "state.db")
    db.create_session("chat-a", source="app")
    db.end_session("chat-a", "compression")
    db.create_session("chat-a-2", source="app", parent_session_id="chat-a")
    db.close()
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    run("mkdir -p sub && cd sub", "chat-a")
    assert run("pwd", "chat-a-2") == str(a / "sub")
    assert not (a.parent / "chat-a-2").exists()


def test_cron_job_keeps_its_workdir(home, shell):
    from gateway.session_context import _VAR_MAP

    def job():
        _VAR_MAP["HERMES_CRON_AUTO_DELIVER_PLATFORM"].set("")
        return run("pwd", "cron_job1_20261211_090000")

    assert contextvars.copy_context().run(job) == str(home / "workspaces")


def test_a_cron_job_after_a_chat_keeps_its_workdir(home, shell):
    from gateway.session_context import _VAR_MAP

    run("mkdir -p sub && cd sub", "chat-a")

    def job():
        _VAR_MAP["HERMES_CRON_AUTO_DELIVER_PLATFORM"].set("")
        return run("pwd", "cron_job1_20261211_090000")

    assert contextvars.copy_context().run(job) == str(home / "workspaces")

def test_a_chat_after_a_cron_job_keeps_its_folder(home, shell, monkeypatch):
    monkeypatch.setenv("HERMES_CRON_SESSION", "1")  # left set by run_job
    assert run("pwd", "chat-a") == str(home / "workspaces" / "leo" / "chats" / "chat-a")


def test_a_deleted_cwd_falls_back_to_the_chat_folder(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    run("mkdir -p sub && cd sub", "chat-a")
    run('rm -rf "$PWD"', "chat-a")
    assert run("pwd", "chat-a") == str(a)


def test_an_early_exit_keeps_the_chats_own_folder(home, shell):
    a = home / "workspaces" / "leo" / "chats" / "chat-a"
    b = home / "workspaces" / "leo" / "chats" / "chat-b"
    run("mkdir -p sub && cd sub", "chat-b")
    with acting_as("leo", "owner", session_key="chat-a"):
        terminal_tool.terminal_tool(command="exit 3", task_id="chat-a")
    assert run("pwd", "chat-a") == str(a)
    assert run("pwd", "chat-b") == str(b / "sub")
