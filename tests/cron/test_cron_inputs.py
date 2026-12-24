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


def test_max_inputs_is_20():
    assert inputs.MAX_INPUTS == 20
    twenty = [f"/data/{i}/*.csv" for i in range(20)]
    assert len(inputs.normalize_inputs(twenty)) == 20


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("weekly-mon+1", "weekly-mon+1"),
        ("weekly+2", "weekly-mon+2"),
        ("weekly-mon+0", "weekly-mon"),
        ("monthly+3", "monthly+3"),
    ],
)
def test_normalize_period_with_grace(raw, expected):
    assert inputs.normalize_period(raw) == expected


@pytest.mark.parametrize("raw", ["weekly-mon+7", "weekly-mon+-1", "weekly-mon+abc", "biweekly+1"])
def test_bad_period_grace_rejected(raw):
    with pytest.raises(ValueError):
        inputs.normalize_period(raw)


def test_fixed_lookup_file_without_tokens_reports_present_without_warning(cron_env, tmp_path):
    master = tmp_path / "master"
    master.mkdir()
    lookup = master / "price_list.xlsx"
    lookup.write_text("x")
    # Last modified 90 days ago (well outside the last 4 weekly periods)
    old_ts = (datetime.now() - timedelta(days=90)).timestamp()
    os.utime(lookup, (old_ts, old_ts))

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[str(lookup)], input_period="weekly-mon")

    assert out["success"] is True
    assert out["inputs_arrival"][str(lookup)].startswith("present (last modified ")
    assert "warnings" not in out


def test_fixed_lookup_file_missing_warns(cron_env, tmp_path):
    missing = str(tmp_path / "master" / "price_list.xlsx")
    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[missing], input_period="weekly-mon")

    assert out["success"] is True
    assert out["inputs_arrival"][missing] == "missing"
    assert out["warnings"] == [
        f"{missing}: missing — check the path, and that the job's user can read it."
    ]


def test_tuesday_dated_folder_including_next_month_matches_with_grace(tmp_path):
    from datetime import timezone

    tz = timezone.utc
    data = tmp_path / "data"
    # Current week is Mon 2026-12-07; past 4 Mondays include Mon 2026-11-30
    # whose Tuesday folder is 2026-12-01 (next month!) and Mon 2026-11-23
    # whose Tuesday folder is 2026-11-24.
    now = datetime(2026, 12, 7, 10, 0, tzinfo=tz)
    folder_dates = [
        (date(2026, 11, 9), date(2026, 11, 9), 10),    # Mon folder, Mon 10:00
        (date(2026, 11, 16), date(2026, 11, 16), 10),  # Mon folder, Mon 10:00
        (date(2026, 11, 23), date(2026, 11, 24), 34),  # Tue folder 20261124, Tue 10:00
        (date(2026, 11, 30), date(2026, 12, 1), 34),   # Tue folder 20261201 in next month, Tue 10:00
    ]
    for period_mon, folder_day, hours_after_mon in folder_dates:
        folder = data / folder_day.strftime("%Y") / folder_day.strftime("%Y-%m") / folder_day.strftime("%Y%m%d")
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / "orders.csv"
        f.write_text("x")
        ts = (datetime.combine(period_mon, time.min, tzinfo=tz) + timedelta(hours=hours_after_mon)).timestamp()
        os.utime(f, (ts, ts))

    pattern = f"{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"
    profile = inputs.arrival_profile([pattern], "weekly-mon+2", now)
    past = [r for r in profile[0]["periods"] if not r["current"]]
    assert all(r["arrived"] is not None for r in past)

    # Monday 12:00 run is warned because 2 of 4 periods arrived Tuesday 10:00
    mon_runs = [datetime(2026, 12, 7, 12, 0, tzinfo=tz)]
    warnings = inputs.schedule_warnings(profile, "weekly-mon+2", mon_runs)
    assert len(warnings) == 1
    assert "(later in 2 of 4)" in warnings[0]

    # Tuesday 14:00 run is after every arrival → no warning
    tue_runs = [datetime(2026, 12, 8, 14, 0, tzinfo=tz)]
    assert inputs.schedule_warnings(profile, "weekly-mon+2", tue_runs) == []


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


# --- fixed files with tokens, and optional inputs ----------------------------


def _touch(path, when):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    os.utime(path, (when.timestamp(), when.timestamp()))


@pytest.mark.parametrize(
    "pattern, period, expected",
    [
        ("/d/{yyyy}/master.xlsx", "weekly-mon+1", False),
        ("/d/{yyyy}/{yyyy}-{mm}/rates.csv", "daily", False),
        ("/d/{yyyy}/{yyyy}-{mm}/{period}/orders.csv", "weekly-mon", True),
        ("/d/{yyyy}/{mm}/{dd}.csv", "weekly-sun", True),
        ("/d/{yyyy}/{mm}/report.csv", "monthly", True),
        ("/d/{yyyy}/plan.xlsx", "monthly", False),
        ("/d/fixed.csv", "daily", False),
    ],
)
def test_only_tokens_as_fine_as_the_period_make_an_input_per_period(pattern, period, expected):
    assert inputs.per_period(pattern, period) is expected


def test_a_yearly_master_edited_midweek_is_a_fixed_file_not_a_late_input(cron_env, tmp_path):
    from datetime import timezone

    tz = timezone.utc
    now = datetime(2026, 12, 23, 9, 0, tzinfo=tz)
    master = tmp_path / "data" / "2026" / "Master files" / "SKU - PRIME.xlsx"
    _touch(master, datetime(2026, 12, 22, 15, 19, tzinfo=tz))  # edited Tuesday afternoon
    pattern = f"{tmp_path}/data/{{yyyy}}/Master files/SKU - *.xlsx"

    [entry] = inputs.arrival_profile([pattern], "weekly-mon+1", now)

    assert entry["static"] and entry["present"]
    runs = [datetime(2026, 12, 28, 12, 0, tzinfo=tz)]  # Monday noon, before Tue 15:19
    assert inputs.schedule_warnings([entry], "weekly-mon+1", runs) == []


def test_a_yearly_master_missing_for_the_current_year_is_warned(cron_env, tmp_path):
    from datetime import timezone

    tz = timezone.utc
    _touch(tmp_path / "data" / "2026" / "Period.xlsx", datetime(2026, 12, 1, tzinfo=tz))
    pattern = f"{tmp_path}/data/{{yyyy}}/Period.xlsx"

    # The week of Mon 2027-01-04 needs 2027's file; 2026's does not count.
    profile = inputs.arrival_profile([pattern], "weekly-mon+1", datetime(2027, 1, 5, tzinfo=tz))

    assert profile[0]["present"] is False
    assert inputs.schedule_warnings(profile, "weekly-mon+1", []) == [
        f"{pattern}: missing — check the path, and that the job's user can read it."
    ]


def test_optional_inputs_are_listed_but_never_warned(cron_env, tmp_path):
    data = tmp_path / "data"
    mondays, tz = _past_mondays(4)
    for monday in mondays:
        _land(data, monday, 34, tz)  # lands Tuesday 10:00, after a Monday run
    late = f"?{data}/{{yyyy}}/{{yyyy}}-{{mm}}/{{period}}/*.csv"
    never = f"?{tmp_path}/none/{{period}}/*.xlsx"
    absent = f"?{tmp_path}/refs/absent.csv"

    out = _cron(action="create", schedule="0 12 * * 1", prompt="p",
                inputs=[late, never, absent], input_period="weekly-mon")

    assert out["success"] is True
    assert ": Tue " in out["inputs_arrival"][late][0]
    assert out["inputs_arrival"][absent] == "missing"
    assert "warnings" not in out


def test_optional_marker_is_kept_validated_and_deduplicated():
    assert inputs.normalize_inputs(["? /a/{period}.csv", "/a/{period}.csv", "/b.csv"]) == [
        "?/a/{period}.csv", "/b.csv",
    ]
    with pytest.raises(ValueError, match="absolute"):
        inputs.normalize_inputs(["?a/{period}.csv"])
    with pytest.raises(ValueError, match="unknown token"):
        inputs.normalize_inputs(["?/a/{week}.csv"])
