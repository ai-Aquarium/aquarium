"""What a scheduled job reads, and when it usually arrives.

A job may declare ``inputs``: absolute glob patterns for the files its script
reads, with ``input_period`` saying which period a run processes (``daily``,
``weekly-<mon..sun>`` or ``monthly``). ``{period}`` (YYYYMMDD of the period's
first day), ``{yyyy}``, ``{mm}`` and ``{dd}`` in a pattern expand from that
period. A pattern without tokens is grouped by file time instead.

The ``cronjob`` reply then shows when each input arrived in recent periods and
warns when a scheduled run fires before an input usually lands — the check a
schedule picked from today's (already complete) data never makes.

Files are listed as the user the job's script runs as (``terminal.run_as`` on
boxes that set it), so the reply never reveals a file the agent could not
list itself.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_INPUTS = 10
HISTORY = 4
SCAN_TIMEOUT = 20
_TOKENS = ("period", "yyyy", "mm", "dd")
_TOKEN_RE = re.compile(r"\{([^{}]*)\}")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PERIODS = ("daily", "monthly") + tuple(f"weekly-{d}" for d in _WEEKDAYS)

# Newest-first file times per pattern. Runs as its own process so it can run
# as the job's user; capped so a broad pattern cannot stall the reply.
_SCAN_SRC = (
    "import glob,json,os,sys\n"
    "out={}\n"
    "for p in json.loads(sys.argv[1]):\n"
    "    ts=[]\n"
    "    for f in glob.iglob(p, recursive=True):\n"
    "        try:\n"
    "            ts.append(os.stat(f).st_mtime)\n"
    "        except OSError:\n"
    "            pass\n"
    "        if len(ts)>=5000:\n"
    "            break\n"
    "    out[p]=sorted(ts, reverse=True)[:2000]\n"
    "print(json.dumps(out))\n"
)
_SCAN_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}


def has_tokens(pattern: str) -> bool:
    return bool(_TOKEN_RE.search(pattern))


def normalize_inputs(raw: Any) -> Optional[List[str]]:
    """``None`` = leave unchanged; ``[]`` = clear; else validated patterns."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [raw]
    out: List[str] = []
    for item in raw:
        pattern = str(item or "").strip()
        if not pattern:
            continue
        if not pattern.startswith("/"):
            raise ValueError(f"input {pattern!r} must be an absolute path or glob")
        unknown = sorted(set(_TOKEN_RE.findall(pattern)) - set(_TOKENS))
        if unknown:
            raise ValueError(
                f"input {pattern!r} uses unknown token(s) "
                f"{', '.join('{' + t + '}' for t in unknown)}; "
                "use {period}, {yyyy}, {mm} or {dd}"
            )
        if pattern not in out:
            out.append(pattern)
    if len(out) > MAX_INPUTS:
        raise ValueError(f"at most {MAX_INPUTS} inputs per job")
    return out


def normalize_period(raw: Any) -> Optional[str]:
    """``None`` = leave unchanged; ``""`` = clear; else a value of PERIODS."""
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if not value:
        return ""
    if value == "weekly":
        value = "weekly-mon"
    if value not in PERIODS:
        raise ValueError(f"input_period must be one of: {', '.join(PERIODS)}")
    return value


def check(inputs: Optional[List[str]], period: Optional[str]) -> None:
    if inputs and not period:
        raise ValueError(
            "input_period is required with inputs: say which period a run "
            f"processes ({', '.join(PERIODS)})"
        )


def period_start(day: date, period: str) -> date:
    if period == "daily":
        return day
    if period == "monthly":
        return day.replace(day=1)
    target = _WEEKDAYS.index(period.split("-", 1)[1])
    return day - timedelta(days=(day.weekday() - target) % 7)


def previous_start(start: date, period: str) -> date:
    if period == "daily":
        return start - timedelta(days=1)
    if period == "monthly":
        return (start - timedelta(days=1)).replace(day=1)
    return start - timedelta(days=7)


def next_start(start: date, period: str) -> date:
    if period == "daily":
        return start + timedelta(days=1)
    if period == "monthly":
        return (start + timedelta(days=32)).replace(day=1)
    return start + timedelta(days=7)


def expand(pattern: str, start: date) -> str:
    values = {
        "period": start.strftime("%Y%m%d"),
        "yyyy": start.strftime("%Y"),
        "mm": start.strftime("%m"),
        "dd": start.strftime("%d"),
    }
    return _TOKEN_RE.sub(lambda m: values[m.group(1)], pattern)


def _at_midnight(day: date, tz: Optional[tzinfo]) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz)


def _scan(patterns: List[str]) -> Dict[str, List[float]]:
    from cron.script_paths import agent_user

    payload = json.dumps(patterns)
    user = agent_user()
    if user:
        from tools import terminal_user

        argv = terminal_user.wrap_command(["python3", "-I", "-c", _SCAN_SRC, payload], user)
    else:
        argv = [sys.executable, "-I", "-c", _SCAN_SRC, payload]
    proc = subprocess.run(
        argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        env=_SCAN_ENV, timeout=SCAN_TIMEOUT, check=False,
    )
    if proc.returncode != 0:
        who = f" as {user}" if user else ""
        raise RuntimeError(f"could not list input files{who}: {proc.stderr.strip()[-200:]}")
    return json.loads(proc.stdout or "{}")


def arrival_profile(
    inputs: Sequence[str], period: str, now: datetime, history: int = HISTORY,
) -> List[Dict[str, Any]]:
    """Per input: the newest matching file time in each of the last *history*
    periods and the current one (``None`` = nothing matched yet)."""
    tz = now.tzinfo
    starts = [period_start(now.date(), period)]
    for _ in range(history):
        starts.append(previous_start(starts[-1], period))
    starts.reverse()
    current = starts[-1]

    concrete: List[str] = []
    for pattern in inputs:
        for p in ([expand(pattern, s) for s in starts] if has_tokens(pattern) else [pattern]):
            if p not in concrete:
                concrete.append(p)
    found = _scan(concrete)

    profile = []
    for pattern in inputs:
        rows = []
        for s in starts:
            if has_tokens(pattern):
                times = found.get(expand(pattern, s), [])
            else:
                lo = _at_midnight(s, tz).timestamp()
                hi = _at_midnight(next_start(s, period), tz).timestamp()
                times = [t for t in found.get(pattern, []) if lo <= t < hi]
            arrived = datetime.fromtimestamp(max(times), tz) if times else None
            rows.append({"start": s, "arrived": arrived, "current": s == current})
        profile.append({"input": pattern, "periods": rows})
    return profile


def schedule_warnings(
    profile: List[Dict[str, Any]], period: str, runs: Sequence[datetime],
) -> List[str]:
    """One line per input that some upcoming run fires before: the run fires
    earlier into its period than the input arrived in a recent period (the
    current one counts once it has arrived). Also one line per input that
    matched nothing in any past period."""
    warnings: List[str] = []
    for entry in profile:
        past = [r for r in entry["periods"] if not r["current"]]
        arrived = [r for r in entry["periods"] if r["arrived"]]
        if not any(r["arrived"] for r in past):
            warnings.append(
                f"{entry['input']}: no file matched in the last {len(past)} "
                "periods — check the pattern, and that the job's user can read it."
            )
            continue
        offsets: List[Tuple[timedelta, Dict[str, Any]]] = [
            (r["arrived"] - _at_midnight(r["start"], r["arrived"].tzinfo), r) for r in arrived
        ]
        _, latest = max(offsets, key=lambda o: o[0])
        early = []
        for run in runs:
            offset = run - _at_midnight(period_start(run.date(), period), run.tzinfo)
            late = sum(1 for o, _ in offsets if o > offset)
            if late:
                early.append(f"{run:%a %Y-%m-%d %H:%M} (later in {late} of {len(arrived)})")
        if early:
            warnings.append(
                f"{entry['input']} usually lands after these runs fire: "
                f"{', '.join(early)}. Latest arrival: {latest['arrived']:%a %H:%M} "
                f"for period {latest['start']:%Y%m%d}."
            )
    return warnings


def preview(job: Dict[str, Any], runs: Sequence[datetime], now: datetime) -> Dict[str, Any]:
    """``inputs_arrival`` and ``warnings`` for the cronjob reply."""
    inputs = job.get("inputs") or []
    period = job.get("input_period") or ""
    if not inputs or not period:
        return {}
    try:
        profile = arrival_profile(inputs, period, now)
    except Exception as exc:  # never fail the create/update over a preview
        return {"inputs_error": str(exc)}
    arrival = {
        entry["input"]: [
            f"{r['start']:%Y%m%d}{' (current)' if r['current'] else ''}: "
            + (
                f"{r['arrived']:%a %Y-%m-%d %H:%M}" if r["arrived"]
                else "nothing yet" if r["current"] else "no file"
            )
            for r in entry["periods"]
        ]
        for entry in profile
    }
    result: Dict[str, Any] = {"inputs_arrival": arrival}
    warnings = schedule_warnings(profile, period, runs)
    if warnings:
        result["warnings"] = warnings
    return result
