"""Cron scripts on a box whose agent terminal runs as its own user.

The agent (``terminal.run_as``) cannot write to HERMES_HOME/scripts/, whose
scripts run with the gateway's rights. It may schedule a script it wrote in
HERMES_HOME/workspaces/ by full path instead; that script runs through the
terminal's run-as helper. A missing script is refused when the job is saved.
"""

import json
import os
from pathlib import Path

import pytest


@pytest.fixture
def cron_env(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    for sub in ("cron", "cron/output", "scripts", "workspaces"):
        (home / sub).mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_INTERACTIVE", "1")
    import cron.jobs as jobs_mod
    monkeypatch.setattr(jobs_mod, "HERMES_DIR", home)
    monkeypatch.setattr(jobs_mod, "CRON_DIR", home / "cron")
    monkeypatch.setattr(jobs_mod, "JOBS_FILE", home / "cron" / "jobs.json")
    monkeypatch.setattr(jobs_mod, "OUTPUT_DIR", home / "cron" / "output")
    return home


@pytest.fixture
def run_as(monkeypatch):
    """Pretend terminal.run_as names another user; the helper becomes a plain
    bash that marks its environment so a test can see the script went through it."""
    from tools import terminal_user

    calls = []

    def prefix(user, env=None):
        calls.append(user)
        return ["env", "RAN_AS=" + user, "bash"]

    monkeypatch.setattr(terminal_user, "configured_user", lambda: "agent-user")
    monkeypatch.setattr(terminal_user, "command_prefix", prefix)
    return calls


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _create(script, **kw):
    from tools.cronjob_tools import cronjob

    return json.loads(cronjob(action="create", schedule="every 1h", script=script,
                              no_agent=True, deliver="local", **kw))


# --- the scheduler ---------------------------------------------------------


def test_workspace_shell_script_runs_as_the_agent_user(cron_env, run_as):
    from cron.scheduler import _run_job_script

    script = _write(cron_env / "workspaces" / "bm" / "report.sh", 'echo "as=$RAN_AS"\n')
    ok, out = _run_job_script(str(script))
    assert (ok, out) == (True, "as=agent-user")
    assert run_as == ["agent-user"]


def test_workspace_python_script_runs_as_the_agent_user(cron_env, run_as):
    from cron.scheduler import _run_job_script

    script = _write(cron_env / "workspaces" / "probe.py",
                    "import os\nprint('as=' + os.environ.get('RAN_AS', ''))\n")
    ok, out = _run_job_script(str(script))
    assert (ok, out) == (True, "as=agent-user")


def test_owner_scripts_keep_running_as_the_gateway(cron_env, run_as):
    from cron.scheduler import _run_job_script

    _write(cron_env / "scripts" / "owner.sh", 'echo "as=${RAN_AS:-gateway}"\n')
    ok, out = _run_job_script("owner.sh")
    assert (ok, out) == (True, "as=gateway")
    assert run_as == []


def test_workspace_paths_stay_blocked_without_run_as(cron_env):
    from cron.scheduler import _run_job_script

    script = _write(cron_env / "workspaces" / "report.sh", "echo hi\n")
    ok, out = _run_job_script(str(script))
    assert ok is False and "Blocked" in out


def test_symlink_out_of_the_workspaces_is_blocked(cron_env, run_as, tmp_path):
    from cron.scheduler import _run_job_script

    outside = _write(tmp_path / "outside.sh", "echo escaped\n")
    link = cron_env / "workspaces" / "link.sh"
    os.symlink(outside, link)
    ok, out = _run_job_script(str(link))
    assert ok is False and "Blocked" in out
    assert run_as == []


def test_missing_run_as_helper_fails_the_tick_with_its_reason(cron_env, monkeypatch):
    from tools import terminal_user
    from cron.scheduler import _run_job_script

    monkeypatch.setattr(terminal_user, "configured_user", lambda: "agent-user")

    def unavailable(user, env=None):
        raise terminal_user.RunAsUnavailable("helper missing")

    monkeypatch.setattr(terminal_user, "command_prefix", unavailable)
    script = _write(cron_env / "workspaces" / "report.sh", "echo hi\n")
    assert _run_job_script(str(script)) == (False, "helper missing")


# --- the cronjob tool --------------------------------------------------------


def test_agent_can_schedule_its_workspace_script(cron_env, run_as):
    script = _write(cron_env / "workspaces" / "run_weekly_report.sh", "echo hi\n")
    result = _create(str(script))
    assert result["success"] is True
    assert result["job"]["script"] == str(script)


def test_missing_workspace_script_is_refused_when_saved(cron_env, run_as):
    missing = cron_env / "workspaces" / "later.sh"
    result = _create(str(missing))
    assert result["success"] is False
    assert f"Script not found: {missing}" in result["error"]


def test_missing_owner_script_is_refused_and_names_both_folders(cron_env, run_as):
    result = _create("run_weekly_report.sh")
    assert result["success"] is False
    err = result["error"]
    assert str(cron_env / "scripts" / "run_weekly_report.sh") in err
    assert str(cron_env / "workspaces") in err


def test_absolute_path_error_names_the_real_folder(cron_env):
    result = _create("/home/agent/.hermes/scripts/x.sh")
    assert result["success"] is False
    assert str(cron_env / "scripts") in result["error"]
    assert "~/.hermes" not in result["error"]


def test_workspace_script_that_starts_a_project_run_is_refused(cron_env, run_as):
    script = _write(cron_env / "workspaces" / "go.sh", "hermes projects run bm-daily-report\n")
    result = _create(str(script))
    assert result["success"] is False
    assert "hermes projects schedule" in result["error"]


# --- the script acts for the job's person ------------------------------------


def test_a_script_carries_a_requester_ticket_for_the_runs_person(cron_env, run_as):
    from cron.scheduler import _run_job_script
    from hermes_cli import principal_ticket as pt

    script = _write(cron_env / "workspaces" / "deliver.sh", 'echo "$HERMES_PRINCIPAL_TICKET"\n')
    ok, out = _run_job_script(str(script), person="sam")
    assert ok, out
    # hermes-tools-cli checks it against the installation root's key, and
    # turns `hermes projects outputs deliver` into `--actor=sam`.
    assert pt.verify(out, home=cron_env) == "sam"


def test_a_script_without_a_person_never_inherits_a_ticket(cron_env, run_as, monkeypatch):
    from cron.scheduler import _run_job_script
    from hermes_cli import principal_ticket as pt

    monkeypatch.setenv(pt.ENV_VAR, pt.issue("someone-else", ttl_seconds=60))
    script = _write(cron_env / "workspaces" / "deliver.sh",
                    'echo "ticket=${HERMES_PRINCIPAL_TICKET:-none}"\n')
    assert _run_job_script(str(script), person=None) == (True, "ticket=none")
