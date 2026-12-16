"""What a scheduled job tells you before and after it runs.

Create/update list the next three fire times and the exact command each runs
(and as whom), so a schedule can be checked against when its input arrives.
A job that fails twice in a row raises one Needs-you item for its owner.
"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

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


def _cron(**kw):
    from tools.cronjob_tools import cronjob

    return json.loads(cronjob(**kw))


def _weekday_and_time(entry):
    day, iso = entry.split(" ", 1)
    return day, datetime.fromisoformat(iso)


# --- next runs and command preview ------------------------------------------


def test_create_lists_the_next_three_cron_fires_with_weekday(cron_env):
    (cron_env / "scripts" / "report.sh").write_text("echo hi\n")
    out = _cron(action="create", schedule="0 12 * * 1", script="report.sh",
                no_agent=True, deliver="local")
    assert out["success"], out
    runs = [_weekday_and_time(r) for r in out["next_runs"]]
    assert len(runs) == 3
    assert all(day == "Mon" and t.hour == 12 and t.minute == 0 for day, t in runs)
    assert [(b - a).days for (_, a), (_, b) in zip(runs, runs[1:])] == [7, 7]
    assert out["each_run_executes"].startswith("bash ")
    assert str(cron_env / "scripts" / "report.sh") in out["each_run_executes"]
    assert out["check"]


def test_update_shows_the_new_schedule_and_interval_steps(cron_env):
    (cron_env / "scripts" / "tick.py").write_text("print(1)\n")
    job = _cron(action="create", schedule="0 9 * * *", script="tick.py",
                no_agent=True, deliver="local")
    out = _cron(action="update", job_id=job["job_id"], schedule="every 30m")
    runs = [_weekday_and_time(r)[1] for r in out["next_runs"]]
    assert [(b - a).total_seconds() for a, b in zip(runs, runs[1:])] == [1800, 1800]
    assert "tick.py" in out["each_run_executes"]
    assert "bash" not in out["each_run_executes"].split()[0]


def test_workspace_script_preview_names_the_restricted_user(cron_env, monkeypatch):
    from tools import terminal_user

    monkeypatch.setattr(terminal_user, "configured_user", lambda: "agent-user")
    script = cron_env / "workspaces" / "bm" / "run.sh"
    script.parent.mkdir(parents=True)
    script.write_text("echo ok\n")
    out = _cron(action="create", schedule="0 12 * * 1", script=str(script),
                no_agent=True, deliver="local")
    assert out["success"], out
    assert out["each_run_executes"] == f"bash {script.resolve()} (as agent-user)"


def test_agent_job_preview_and_one_shot_has_a_single_run(cron_env):
    out = _cron(action="create", schedule="2099-01-01T09:00:00", prompt="Say hi",
                deliver="local")
    assert out["success"], out
    assert len(out["next_runs"]) == 1
    assert out["each_run_executes"] == "an agent session with the job's prompt"


def test_repeat_limit_caps_the_listed_runs(cron_env):
    out = _cron(action="create", schedule="every 1h", prompt="Say hi",
                deliver="local", repeat=2)
    assert len(out["next_runs"]) == 2


def test_paused_job_has_no_upcoming_runs(cron_env):
    from cron.jobs import upcoming_runs

    job = _cron(action="create", schedule="every 1h", prompt="Say hi", deliver="local")
    _cron(action="pause", job_id=job["job_id"])
    from cron.jobs import get_job

    assert upcoming_runs(get_job(job["job_id"])) == []


# --- consecutive failures -----------------------------------------------------


def test_failure_streak_counts_up_and_resets_on_success(cron_env):
    from cron.jobs import get_job, mark_job_run

    job = _cron(action="create", schedule="every 1h", prompt="Say hi", deliver="local")
    jid = job["job_id"]
    mark_job_run(jid, False, "boom")
    mark_job_run(jid, False, "boom")
    assert get_job(jid)["consecutive_failures"] == 2
    mark_job_run(jid, True, None, status="skipped")
    assert get_job(jid)["consecutive_failures"] == 2
    mark_job_run(jid, True)
    assert get_job(jid)["consecutive_failures"] == 0


def test_alert_starts_only_on_the_second_failure(cron_env, monkeypatch):
    from cron import failure_alerts
    from cron.jobs import mark_job_run

    raised = []

    async def fake_raise(job, notify=None):
        raised.append(job["consecutive_failures"])
        return True

    monkeypatch.setattr(failure_alerts, "raise_alert", fake_raise)
    started = []
    monkeypatch.setattr(
        failure_alerts.threading, "Thread",
        lambda target, **kw: SimpleNamespace(start=lambda: (started.append(1), target())),
    )
    jid = _cron(action="create", schedule="every 1h", prompt="x", deliver="local")["job_id"]
    for _ in range(3):
        mark_job_run(jid, False, "Script not found")
        failure_alerts.alert_if_failing(jid)
    assert raised == [2]
    assert started == [1]


def test_alert_goes_to_the_job_owner_with_the_error(cron_env, monkeypatch):
    from cron import failure_alerts
    from hermes_cli import needs_you

    sent = []
    pushed = []

    async def notify(user_id, job):
        sent.append((user_id, failure_alerts.alert_text(job)))
        return SimpleNamespace(created=True, deliver_now=True, notification=object())

    async def push_new(user_id, items):
        pushed.append(user_id)
        return 1

    monkeypatch.setattr(needs_you, "notification_entries", lambda n, u: [{"id": "x"}])
    monkeypatch.setattr(needs_you, "push_new", push_new)
    job = {"id": "j1", "name": "bm-weekly-report", "owner_user_id": "leo",
           "consecutive_failures": 2, "last_error": "Script not found: /x.sh",
           "script": "/x.sh", "next_run_at": "2026-12-21T12:00:00+08:00",
           "last_run_at": "2026-12-14T12:00:00+08:00"}
    assert asyncio.run(failure_alerts.raise_alert(job, notify=notify)) is True
    (user, (title, body)), = sent
    assert user == "leo"
    assert "bm-weekly-report" in title and "2 times" in title
    assert "Script not found: /x.sh" in body and "j1" in body
    assert pushed == ["leo"]


def test_alert_failure_never_raises(cron_env):
    from cron import failure_alerts

    async def broken(user_id, job):
        raise RuntimeError("no database")

    job = {"id": "j1", "owner_user_id": "leo", "consecutive_failures": 2}
    assert asyncio.run(failure_alerts.raise_alert(job, notify=broken)) is False
