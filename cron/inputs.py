"""What a scheduled job reads, and when it usually arrives.

A job may declare ``inputs``: absolute glob patterns for the files its script
reads, with ``input_period`` saying which period a run processes (``daily``,
``weekly-<mon..sun>`` or ``monthly``). ``{period}`` (YYYYMMDD of the period's
first day), ``{yyyy}``, ``{mm}`` and ``{dd}`` in a pattern expand from that
period. Append ``+<days>`` (1 to 6, e.g. ``weekly-mon+2``) to ``input_period``
when a period's folder is sometimes dated a day or two after the period start
(for example a Tuesday-dated folder for a Monday-starting week, including across
a month or year boundary): all tokens expand together for each candidate date
from ``start`` through ``start + days``.

A pattern without tokens is treated as a fixed lookup file that does not change
every period: it is reported as present (with its last-modified time) or
missing, and warned only when missing. So is a pattern whose tokens are all
coarser than the period (``{yyyy}`` or ``{yyyy}``/``{mm}`` for a daily or weekly
job, ``{yyyy}`` for a monthly one), e.g. a yearly master file: it is checked
for the current period only, because one file serves every period in its year
and editing it says nothing about when that period's data lands.

Prefix a pattern with ``?`` (``?/data/{period}/reference_*.xlsx``) when the
job runs without it, e.g. an official report a forward estimate is later
checked against: its arrivals are still listed, but it is never warned about.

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

MAX_INPUTS = 20
MAX_GRACE_DAYS = 6
HISTORY = 4
SCAN_TIMEOUT = 20
_TOKENS = ("period", "yyyy", "mm", "dd")
OPTIONAL = "?"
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


def split_optional(pattern: str) -> Tuple[str, bool]:
    """``(path, optional)`` for a declared input."""
    if pattern.startswith(OPTIONAL):
        return pattern[len(OPTIONAL):].strip(), True
    return pattern, False


def per_period(pattern: str, period: str) -> bool:
    """Whether *pattern* names a different file for each period: it has a
    token at least as fine as the period (a month token is per period only
    for a monthly job)."""
    base, _ = parse_period(period)
    fine = {"period", "dd"} | ({"mm"} if base == "monthly" else set())
    return bool(fine & set(_TOKEN_RE.findall(pattern)))


def normalize_inputs(raw: Any) -> Optional[List[str]]:
    """``None`` = leave unchanged; ``[]`` = clear; else validated patterns."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [raw]
    out: List[str] = []
    seen: set = set()
    for item in raw:
        pattern, optional = split_optional(str(item or "").strip())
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
        if pattern not in seen:
            seen.add(pattern)
            out.append(OPTIONAL + pattern if optional else pattern)
    if len(out) > MAX_INPUTS:
        raise ValueError(f"at most {MAX_INPUTS} inputs per job")
    return out


def parse_period(period: str) -> Tuple[str, int]:
    """Split a normalized period string into ``(base_period, grace_days)``."""
    if "+" in period:
        base, raw_grace = period.split("+", 1)
        return base, int(raw_grace)
    return period, 0


def normalize_period(raw: Any) -> Optional[str]:
    """``None`` = leave unchanged; ``""`` = clear; else a PERIODS value with optional ``+1..+6``."""
    if raw is None:
        return None
    value = str(raw).strip().lower()
    if not value:
        return ""
    grace = 0
    if "+" in value:
        base, raw_grace = value.split("+", 1)
        base = base.strip()
        try:
            grace = int(raw_grace.strip())
        except ValueError:
            raise ValueError(
                f"input_period grace in {raw!r} must be an integer 1..{MAX_GRACE_DAYS} "
                "(e.g. weekly-mon+2)"
            ) from None
        if grace < 0 or grace > MAX_GRACE_DAYS:
            raise ValueError(
                f"input_period grace in {raw!r} must be between 1 and {MAX_GRACE_DAYS} days"
            )
    else:
        base = value
    if base == "weekly":
        base = "weekly-mon"
    if base not in PERIODS:
        raise ValueError(
            f"input_period must be one of: {', '.join(PERIODS)} "
            f"(optionally with +1..+{MAX_GRACE_DAYS} grace days)"
        )
    return f"{base}+{grace}" if grace else base


def check(inputs: Optional[List[str]], period: Optional[str]) -> None:
    if inputs and not period:
        raise ValueError(
            "input_period is required with inputs: say which period a run "
            f"processes ({', '.join(PERIODS)})"
        )


def period_start(day: date, period: str) -> date:
    base, _ = parse_period(period)
    if base == "daily":
        return day
    if base == "monthly":
        return day.replace(day=1)
    target = _WEEKDAYS.index(base.split("-", 1)[1])
    return day - timedelta(days=(day.weekday() - target) % 7)


def previous_start(start: date, period: str) -> date:
    base, _ = parse_period(period)
    if base == "daily":
        return start - timedelta(days=1)
    if base == "monthly":
        return (start - timedelta(days=1)).replace(day=1)
    return start - timedelta(days=7)


def next_start(start: date, period: str) -> date:
    base, _ = parse_period(period)
    if base == "daily":
        return start + timedelta(days=1)
    if base == "monthly":
        return (start + timedelta(days=32)).replace(day=1)
    return start + timedelta(days=7)


def candidate_dates(start: date, period: str) -> List[date]:
    """Dates that may name a folder for the period starting on *start*."""
    _, grace = parse_period(period)
    return [start + timedelta(days=offset) for offset in range(grace + 1)]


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
    """Per input: for per-period patterns, the newest matching file time in
    each of the last *history* periods and the current one (``None`` = nothing
    matched yet); for fixed files (no tokens, or only tokens coarser than the
    period), whether the current period's file is present and its newest
    modification time. ``optional`` marks a ``?``-prefixed input."""
    tz = now.tzinfo
    starts = [period_start(now.date(), period)]
    for _ in range(history):
        starts.append(previous_start(starts[-1], period))
    starts.reverse()
    current = starts[-1]

    def fixed_paths(pattern: str) -> List[str]:
        return list(dict.fromkeys(expand(pattern, d) for d in candidate_dates(current, period)))

    concrete: List[str] = []
    for declared in inputs:
        pattern, _ = split_optional(declared)
        if per_period(pattern, period):
            expanded = [
                expand(pattern, day)
                for s in starts
                for day in candidate_dates(s, period)
            ]
        else:
            expanded = fixed_paths(pattern)
        for p in expanded:
            if p not in concrete:
                concrete.append(p)
    found = _scan(concrete)

    profile = []
    for declared in inputs:
        pattern, optional = split_optional(declared)
        if not per_period(pattern, period):
            times = [t for p in fixed_paths(pattern) for t in found.get(p, [])]
            modified = datetime.fromtimestamp(max(times), tz) if times else None
            profile.append({
                "input": declared,
                "optional": optional,
                "static": True,
                "present": bool(times),
                "modified": modified,
                "periods": [],
            })
            continue
        rows = []
        for s in starts:
            times = [
                t
                for day in candidate_dates(s, period)
                for t in found.get(expand(pattern, day), [])
            ]
            arrived = datetime.fromtimestamp(max(times), tz) if times else None
            rows.append({"start": s, "arrived": arrived, "current": s == current})
        profile.append({
            "input": declared, "optional": optional, "static": False, "periods": rows,
        })
    return profile


def schedule_warnings(
    profile: List[Dict[str, Any]], period: str, runs: Sequence[datetime],
) -> List[str]:
    """One line per input that some upcoming run fires before: the run fires
    earlier into its period than the input arrived in a recent period (the
    current one counts once it has arrived). Also one line per tokenized input
    that matched nothing in any past period, and one line per missing fixed
    input. Optional inputs are never warned about."""
    warnings: List[str] = []
    for entry in profile:
        if entry.get("optional"):
            continue
        if entry.get("static"):
            if not entry.get("present"):
                warnings.append(
                    f"{entry['input']}: missing — check the path, "
                    "and that the job's user can read it."
                )
            continue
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
    arrival: Dict[str, Any] = {}
    for entry in profile:
        if entry.get("static"):
            if entry.get("present") and entry.get("modified"):
                arrival[entry["input"]] = (
                    f"present (last modified {entry['modified']:%a %Y-%m-%d %H:%M})"
                )
            else:
                arrival[entry["input"]] = "missing"
        else:
            arrival[entry["input"]] = [
                f"{r['start']:%Y%m%d}{' (current)' if r['current'] else ''}: "
                + (
                    f"{r['arrived']:%a %Y-%m-%d %H:%M}" if r["arrived"]
                    else "nothing yet" if r["current"] else "no file"
                )
                for r in entry["periods"]
            ]
    result: Dict[str, Any] = {"inputs_arrival": arrival}
    warnings = schedule_warnings(profile, period, runs)
    if warnings:
        result["warnings"] = warnings
    return result
