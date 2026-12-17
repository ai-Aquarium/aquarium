"""Declared cron inputs: when each input arrived in recent periods, and a
warning for any scheduled run that fires before an input usually lands."""

import json
import os
import subprocess
from datetime import date, datetime, time, timedelta

import pytest

from cron import inputs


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
    monkeypatch.setattr("cron.script_paths.agent_user", lambda: "")
    return home


def _cron(**kw):
    from tools.cronjob_tools import cronjob

    return json.loads(cronjob(**kw))


def _land(data, start, hours, tz):
    """A weekly folder for the period starting *start*, its file landing
    *hours* after that period's midnight."""
    folder = data / start.strftime("%Y") / start.strftime("%Y-%m") / start.strftime("%Y%m%d")
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "orders.csv"
    f.write_text("x")
    ts = (datetime.combine(start, time.min, tzinfo=tz) + timedelta(hours=hours)).timestamp()
    os.utime(f, (ts, ts))


def _past_mondays(n):
    from hermes_time import now

    current = inputs.period_start(now().date(), "weekly-mon")
    return [current - timedelta(days=7 * i) for i in range(1, n + 1)], now().tzinfo


@pytest.mark.parametrize(
    "day, period, start",
    [
        (date(2027, 1, 3), "weekly-mon", date(2026, 12, 28)),  # Sunday → previous Monday
        (date(2026, 12, 28), "weekly-mon", date(2026, 12, 28)),
        (date(2026, 12, 17), "weekly-sun", date(2026, 12, 13)),
        (date(2027, 1, 15), "monthly", date(2027, 1, 1)),
        (date(2027, 1, 15), "daily", date(2027, 1, 15)),
    ],
)
def test_period_start(day, period, start):
    assert inputs.period_start(day, period) == start


def test_previous_and_next_month_cross_the_year():
    assert inputs.previous_start(date(2027, 1, 1), "monthly") == date(2026, 12, 1)
    assert inputs.next_start(date(2026, 12, 1), "monthly") == date(2027, 1, 1)


def test_tokens_expand_from_the_period_not_the_fire_day():
    pattern = "/data/{yyyy}/{yyyy}-{mm}/{period}/x_{dd}.csv"
    assert inputs.expand(pattern, date(2027, 1, 4)) == "/data/2027/2027-01/20270104/x_04.csv"


@pytest.mark.parametrize(
    "raw, error",
    [
        (["data/*.csv"], "absolute"),
        (["/data/{week}/*.csv"], "unknown token"),
        ([f"/d/{i}" for i in range(inputs.MAX_INPUTS + 1)], "at most"),
    ],
)
def test_bad_inputs_are_rejected(raw, error):
    with pytest.raises(ValueError, match=error):
        inputs.normalize_inputs(raw)


def test_create_requires_a_period_with_inputs(cron_env):
    out = _cron(action="create", schedule="0 12 * * 1", prompt="p", inputs=["/data/*.csv"])
    assert out["success"] is False
    assert "input_period" in out["error"]


def test_run_before_usual_arrival_is_warned(cron_env, tmp_path):
    data = tmp_path / "data"
    mondays, tz = _past_mondays(4)
    for i, monday in enumerate(mondays):
        _land(data, monday, 16 if i == 1 else 11, tz)  # one week landed at 16:00
    pattern = f"{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[pattern], input_period="weekly-mon")

    assert out["success"] is True
    assert out["job"]["inputs"] == [pattern]
    rows = out["inputs_arrival"][pattern]
    assert len(rows) == 5 and rows[-1].endswith("nothing yet") and "(current)" in rows[-1]
    [warning] = out["warnings"]  # one line per input
    assert warning.startswith(f"{pattern} usually lands after these runs fire: ")
    assert warning.count("(later in 1 of 4)") == 3  # every listed Monday 12:00 run
    assert warning.endswith(f"Latest arrival: Mon 16:00 for period {mondays[1]:%Y%m%d}.")


def test_run_after_every_arrival_has_no_warning(cron_env, tmp_path):
    data = tmp_path / "data"
    mondays, tz = _past_mondays(4)
    for monday in mondays:
        _land(data, monday, 11, tz)
    pattern = f"{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[pattern], input_period="weekly-mon")

    assert "warnings" not in out
    assert all("Mon" in r for r in out["inputs_arrival"][pattern][:4])


def test_pattern_without_tokens_groups_files_by_time(cron_env, tmp_path):
    data = tmp_path / "flat"
    data.mkdir()
    mondays, tz = _past_mondays(4)
    for monday in mondays:
        f = data / f"{monday:%Y%m%d}.csv"
        f.write_text("x")
        ts = (datetime.combine(monday, time.min, tzinfo=tz) + timedelta(days=1, hours=9)).timestamp()
        os.utime(f, (ts, ts))

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[f"{data}/*.csv"], input_period="weekly-mon")

    assert all("Tue" in r for r in out["inputs_arrival"][f"{data}/*.csv"][:4])
    assert out["warnings"][0].count("(later in 4 of 4)") == 3  # Monday runs, Tuesday files


def test_current_period_counts_once_it_has_arrived(cron_env, tmp_path):
    from hermes_time import now

    data = tmp_path / "data"
    mondays, tz = _past_mondays(4)
    for monday in mondays:
        _land(data, monday, 11, tz)
    current = inputs.period_start(now().date(), "weekly-mon")
    _land(data, current, 14, tz)
    pattern = f"{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[pattern], input_period="weekly-mon")

    assert out["inputs_arrival"][pattern][-1].startswith(f"{current:%Y%m%d} (current): Mon")
    assert "(later in 1 of 5)" in out["warnings"][0]


def test_past_period_with_no_file_reads_no_file(cron_env, tmp_path):
    data = tmp_path / "data"
    mondays, tz = _past_mondays(4)
    _land(data, mondays[0], 11, tz)
    pattern = f"{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"
    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[pattern], input_period="weekly-mon")
    assert out["inputs_arrival"][pattern][0].endswith(": no file")


def test_pattern_matching_nothing_says_to_check_it(cron_env, tmp_path):
    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[f"{tmp_path}/none/{{period}}/*.csv"], input_period="weekly-mon")
    assert out["warnings"] == [
        f"{tmp_path}/none/{{period}}/*.csv: no file matched in the last 4 periods — "
        "check the pattern, and that the job's user can read it."
    ]


def test_update_sets_and_clears_inputs(cron_env, tmp_path):
    job = _cron(action="create", schedule="0 12 * * 1", prompt="p")
    assert "Declare `inputs`" not in job["check"]  # no script, nothing to declare

    out = _cron(action="update", job_id=job["job_id"], inputs=[f"{tmp_path}/*.csv"])
    assert out["success"] is False and "input_period" in out["error"]

    out = _cron(action="update", job_id=job["job_id"], inputs=[f"{tmp_path}/*.csv"],
                input_period="weekly")
    assert out["job"]["input_period"] == "weekly-mon"

    out = _cron(action="update", job_id=job["job_id"], inputs=[], input_period="")
    assert "inputs" not in out["job"] and "inputs_arrival" not in out


def test_script_job_without_inputs_is_nudged_to_declare_them(cron_env):
    (cron_env / "scripts" / "r.sh").write_text("echo hi\n")
    out = _cron(action="create", schedule="0 12 * * 1", script="r.sh", no_agent=True)
    assert "Declare `inputs` and `input_period`" in out["check"]


def test_files_are_listed_as_the_agent_user(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"], seen["env"] = argv, kw["env"]
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"/d/*.csv": []}), stderr="")

    monkeypatch.setattr("cron.script_paths.agent_user", lambda: "hermes-tools")
    monkeypatch.setattr("tools.terminal_user._check_helper", lambda user: None)
    monkeypatch.setattr(inputs.subprocess, "run", fake_run)

    inputs._scan(["/d/*.csv"])

    assert seen["argv"][:4] == ["sudo", "-n", "-u", "hermes-tools"]
    assert "python3 -I -c" in seen["argv"][-1]
    assert set(seen["env"]) == {"PATH", "LANG"}  # no gateway secrets forwarded


def test_listing_failure_never_fails_the_create(cron_env, monkeypatch):
    def boom(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="sudo: a password is required")

    monkeypatch.setattr(inputs.subprocess, "run", boom)
    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=["/d/*.csv"], input_period="daily")
    assert out["success"] is True
    assert "could not list input files" in out["inputs_error"]
