"""Independent review of recurring script jobs.

The agent that builds a recurring job also tests it, and so grades its own
work. Here a separate agent — the ``cron.review`` model when one is set —
reviews every recurring job that runs a script against the
``scheduling-recurring-jobs`` checklist, and records the result on the job.
Its findings go to the job's owner in Needs you.

Review never stops a job: until it passes, the job's deliveries are marked
"Unreviewed" (the cron delivery header, and the note of any project output the
script delivers). A change to the job's script, schedule or inputs — including
an edit to the script file itself, or to a script it runs from its own
folder — reopens the review. So does the first successful scheduled run of
a version reviewed before it had run: that run, made as the job's user, is
the proof of the runtime step that reading files cannot give.

The reviewer runs in its own conversation with only ``read_file`` and
``search_files``, which run as the agent's terminal user, so it sees what the
job's script sees and cannot change or run anything.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SKILL = "scheduling-recurring-jobs"
REVIEWER_TOOLS = frozenset({"read_file", "search_files"})
MAX_ATTEMPTS = 3
UNREVIEWED_ENV = "HERMES_CRON_REVIEW"
_MATERIAL = ("script", "schedule", "inputs", "input_period", "no_agent", "prompt")
_SCRIPT_BYTES = 2_000_000
_MAX_HELPERS = 20
_RUN_TAIL = 2000
_HELPER_REF = re.compile(r"[\w./-]+\.(?:py|sh|bash|r|R|js|mjs|ts|rb|pl|sql|jq|awk)\b")
_PY_IMPORT = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", re.M)

_lock = threading.Lock()
_active: Optional[str] = None


def settings() -> Dict[str, Any]:
    try:
        from hermes_cli.config import load_config

        section = (load_config() or {}).get("cron", {}).get("review", {})
    except Exception:
        section = {}
    return section if isinstance(section, dict) else {}


def enabled() -> bool:
    return bool(settings().get("enabled", True))


def reviewable(job: Dict[str, Any]) -> bool:
    kind = (job.get("schedule") or {}).get("kind")
    return bool(job.get("script")) and kind in ("cron", "interval")


def unreviewed(job: Dict[str, Any]) -> bool:
    """Whether the job's deliveries carry the "Unreviewed" mark."""
    if not reviewable(job) or not enabled():
        return False
    return (job.get("review") or {}).get("state") != "passed"


def script_env(job: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Environment for the job's script: tells ``hermes projects outputs
    deliver`` to mark its delivery note."""
    return {UNREVIEWED_ENV: "unreviewed"} if job and unreviewed(job) else {}


def _script_path(job: Dict[str, Any]) -> Path:
    from cron.script_paths import scripts_dir, workspace_script

    raw = job.get("script") or ""
    path = workspace_script(raw)
    if path is None:
        candidate = Path(raw).expanduser()
        path = candidate if candidate.is_absolute() else scripts_dir() / candidate
    return path


def _read(path: Path) -> Optional[bytes]:
    try:
        with open(path, "rb") as fh:
            return fh.read(_SCRIPT_BYTES)
    except OSError:
        return None


def _script_bytes(job: Dict[str, Any]) -> bytes:
    return _read(_script_path(job)) or b""


def helper_files(job: Dict[str, Any]) -> List[Path]:
    """Files in the script's own folder that the script runs or imports,
    followed from file to file: an edit to any of them changes the job."""
    root = _script_path(job)
    try:
        base = root.resolve().parent
    except OSError:
        return []
    seen = {root.resolve()}
    queue, found = [root.resolve()], []
    while queue and len(found) < _MAX_HELPERS:
        data = _read(queue.pop(0))
        if not data:
            continue
        text = data.decode("utf-8", "replace")
        names = _HELPER_REF.findall(text) + [f"{m}.py" for m in _PY_IMPORT.findall(text)]
        for name in names:
            path = (base / name).resolve()
            if path in seen or not path.is_file():
                continue
            try:
                path.relative_to(base)
            except ValueError:
                continue
            seen.add(path)
            found.append(path)
            queue.append(path)
    return found[:_MAX_HELPERS]


def fingerprint(job: Dict[str, Any]) -> str:
    material = {k: job.get(k) for k in _MATERIAL}
    digest = hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode())
    digest.update(_script_bytes(job))
    for path in helper_files(job):
        digest.update(path.name.encode() + b"\0" + (_read(path) or b""))
    return digest.hexdigest()[:16]


def run_started(job: Dict[str, Any]) -> Optional[str]:
    """The version a scheduled run of *job* starts with, for ``record_run``."""
    if not reviewable(job) or not enabled():
        return None
    return fingerprint(job)


def record_run(job: Dict[str, Any], version: Optional[str], output_file: Any) -> None:
    """Remember a successful scheduled run of *version*, unless the job
    changed while it ran."""
    if not version or fingerprint(job) != version:
        return
    from cron.jobs import update_job

    update_job(job["id"], {"last_ok_run": {
        "fingerprint": version, "at": _now(), "output": str(output_file or ""),
    }})


def _proof_run(job: Dict[str, Any], fp: str) -> Optional[Dict[str, Any]]:
    run = job.get("last_ok_run")
    return run if isinstance(run, dict) and run.get("fingerprint") == fp else None


def status(job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What ``cronjob`` shows about the review of *job*."""
    if not reviewable(job) or not enabled():
        return None
    review = dict(job.get("review") or {})
    state = review.get("state") or "pending"
    out: Dict[str, Any] = {"state": state}
    for key in ("reviewed_at", "model", "findings", "summary"):
        if review.get(key):
            out[key] = review[key]
    if state != "passed":
        out["note"] = (
            "An independent reviewer checks this job against the "
            f"{SKILL} skill; until it passes, deliveries are marked Unreviewed."
        )
    return out


def _now() -> str:
    from hermes_time import now

    return now().isoformat(timespec="seconds")


def _save(job_id: str, review: Dict[str, Any]) -> None:
    from cron.jobs import update_job

    update_job(job_id, {"review": review})


def tick() -> Optional[str]:
    """Reopen reviews of changed jobs and start the next pending one.

    Called once per scheduler tick from the long-running gateway ticker.
    Returns the id of the job whose review started, if any."""
    global _active
    if not enabled():
        return None
    from cron.jobs import load_jobs

    pending: List[Dict[str, Any]] = []
    for job in load_jobs():
        if not reviewable(job) or not job.get("enabled", True):
            continue
        review = dict(job.get("review") or {})
        fp = fingerprint(job)
        if review.get("fingerprint") != fp:
            review = {"state": "pending", "fingerprint": fp, "requested_at": _now()}
            _save(job["id"], review)
        elif review.get("state") == "running" and _active != job["id"]:
            review["state"] = "pending"  # the process running it went away
            _save(job["id"], review)
        elif (review.get("state") in ("passed", "findings") and not review.get("run_seen")
              and _proof_run(job, fp)):
            review = {**review, "state": "pending"}  # now it has run: review with that proof
            _save(job["id"], review)
        if review.get("state") == "pending":
            pending.append(job)
    if not pending:
        return None
    with _lock:
        if _active is not None:
            return None
        job = pending[0]
        _active = job["id"]
    threading.Thread(
        target=_review_in_thread, args=(job,), name=f"cron-review-{job['id']}", daemon=True,
    ).start()
    return job["id"]


def _review_in_thread(job: Dict[str, Any]) -> None:
    global _active
    try:
        review(job)
    except Exception as exc:  # noqa: BLE001 - never kill the ticker
        logger.warning("cron review of %s failed: %s", job.get("id"), exc)
    finally:
        with _lock:
            _active = None


def review(job: Dict[str, Any], run=None) -> Dict[str, Any]:
    """Review *job* now and record the result. *run* (tests) replaces the
    reviewer agent: ``run(prompt) -> (final_text, model)``."""
    fp = fingerprint(job)
    previous = dict(job.get("review") or {})
    attempts = int(previous.get("attempts") or 0) + 1
    _save(job["id"], {**previous, "state": "running", "fingerprint": fp, "attempts": attempts})
    try:
        final, model = (run or (lambda prompt: _run_reviewer(prompt, job)))(build_prompt(job))
        verdict = parse_verdict(final)
    except Exception as exc:  # noqa: BLE001
        state = "pending" if attempts < MAX_ATTEMPTS else "error"
        result = {**previous, "state": state, "fingerprint": fp, "attempts": attempts,
                  "error": str(exc)[:300]}
        _save(job["id"], result)
        return result
    findings = verdict["findings"]
    result = {
        "state": "findings" if findings else "passed",
        "fingerprint": fp,
        "requested_at": previous.get("requested_at"),
        "reviewed_at": _now(),
        "model": model,
        "summary": verdict["summary"],
        "steps": verdict["steps"],
        "findings": findings,
        "run_seen": bool(_proof_run(job, fp)),
    }
    _save(job["id"], result)
    if findings:
        _tell_owner(job, result)
    return result


def build_prompt(job: Dict[str, Any]) -> str:
    from tools.cronjob_tools import _run_preview

    try:
        from tools.skills_tool import skill_view

        skill = json.loads(skill_view(SKILL, preprocess=False)).get("content") or ""
    except Exception:
        skill = ""
    from cron.jobs import load_jobs

    siblings = [
        {"name": j.get("name"), "schedule": j.get("schedule_display"), "enabled": j.get("enabled", True)}
        for j in load_jobs()
        if j.get("id") != job.get("id") and j.get("script") and j.get("script") == job.get("script")
    ]
    helpers = [str(p) for p in helper_files(job)]
    proof = _proof_run(job, fingerprint(job))
    if proof:
        tail = (_read(Path(proof["output"])) or b"").decode("utf-8", "replace")[-_RUN_TAIL:] if proof.get("output") else ""
        run_section = (
            "## The latest successful run of this exact version\n"
            f"The scheduler ran this exact version (same script, files it runs, schedule "
            f"and inputs) as the job's user at {proof.get('at')}, and it succeeded. That is "
            "the run the runtime path and identity step asks for: judge that step from it. "
            "Its output ends:\n"
            f"```\n{tail.strip() or '(no output)'}\n```\n\n"
        )
    else:
        run_section = (
            "## Runs of this exact version\nNone has succeeded yet, and you cannot run it. "
            "Mark the runtime path and identity step n/a with the evidence \"no run of this version yet\", "
            "not fail: this review reopens after its first successful scheduled run.\n\n"
        )
    shown = {k: job.get(k) for k in (
        "id", "name", "schedule_display", "script", "no_agent", "inputs",
        "input_period", "deliver", "workdir", "prompt",
    ) if job.get(k) not in (None, "", [])}
    return (
        "You are an independent reviewer of a scheduled job that another agent "
        "built. You did not write it, and its author's claims are not evidence.\n\n"
        "Check the job against every numbered step of the Procedure in the "
        f"`{SKILL}` skill below. Use read_file to read the script and every "
        "script or file it calls, and search_files to list the input folders "
        "and their file times. You cannot run or change anything, so judge "
        "steps about running (reruns, missing input, simulations) from the "
        "code paths that handle them. For each step, decide pass, fail or "
        "n/a, and quote the evidence: script lines with their line numbers, "
        "or folder listings. A step without evidence is a fail. If a file "
        "cannot be read, say so in `summary` and stop: that is a reviewer "
        "problem, not a finding about the job.\n\n"
        f"## The job\n```json\n{json.dumps(shown, indent=1, default=str)}\n```\n\n"
        f"## Scheduler preview\n```json\n{json.dumps(_run_preview(job), indent=1, default=str)}\n```\n\n"
        + (
            "## Other jobs that run the same script\nJudge the schedule, waiting and "
            "failure steps across all of them together.\n"
            f"```json\n{json.dumps(siblings, indent=1, default=str)}\n```\n\n"
            if siblings else ""
        )
        + (
            "## Files the script runs\nRead each of these too.\n"
            f"```json\n{json.dumps(helpers, indent=1)}\n```\n\n"
            if helpers else ""
        )
        + run_section
        + f"## The `{SKILL}` skill\n{skill or '(skill not found: use the steps you know: every input and when it arrives; schedule after the latest input; period boundaries and calendar; runtime path and user; safe reruns; missing input; failures reach a human; honest backtest; next-period simulation)'}\n\n"
        "## Answer\nEnd your answer with one JSON block, and nothing after it:\n"
        "```json\n"
        '{"summary": "<one sentence>", '
        '"steps": [{"step": "<number and name>", "result": "pass|fail|n/a", "evidence": "<quote>"}], '
        '"findings": ["<each problem the owner must fix, one sentence each>"]}\n'
        "```\n"
        "`findings` is empty only when every step passes or is n/a."
    )


_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def parse_verdict(text: str) -> Dict[str, Any]:
    blocks = _JSON_BLOCK.findall(text or "")
    raw = blocks[-1] if blocks else (text or "")[(text or "").rfind("{"):]
    data = json.loads(raw)
    steps = [s for s in data.get("steps") or [] if isinstance(s, dict)]
    findings = [str(f).strip() for f in data.get("findings") or [] if str(f).strip()]
    failed = [s for s in steps if str(s.get("result", "")).lower() == "fail"]
    if failed and not findings:
        findings = [f"Step {s.get('step')}: {s.get('evidence') or 'failed'}" for s in failed]
    if not steps and not findings:
        raise ValueError("the reviewer reported no steps")
    return {"summary": str(data.get("summary") or "").strip(), "steps": steps, "findings": findings}


def _runtime() -> Tuple[Dict[str, Any], str]:
    from hermes_cli.config import load_config
    from hermes_cli.runtime_provider import resolve_runtime_provider

    cfg = load_config() or {}
    main = cfg.get("model", {}) if isinstance(cfg.get("model"), dict) else {}
    own = settings()
    provider = (own.get("provider") or "").strip() or main.get("provider") or "auto"
    model = (own.get("model") or "").strip() or main.get("default") or main.get("model") or ""
    rp = resolve_runtime_provider(requested=provider, target_model=model)
    return rp, model


def _run_reviewer(prompt: str, job: Dict[str, Any]) -> Tuple[str, str]:
    """Run the reviewer as the person the job's own runs act for, so its file
    tools see exactly what a run of the job sees."""
    from cron.scheduler import resolve_run_principal
    from hermes_cli.plugins import clear_thread_tool_whitelist, set_thread_tool_whitelist
    from run_agent import AIAgent

    principal, refused = resolve_run_principal(job.get("owner_user_id"))
    if refused:
        raise RuntimeError(refused)
    rp, model = _runtime()
    agent = AIAgent(
        model=model,
        provider=rp.get("provider"),
        api_key=rp.get("api_key"),
        base_url=rp.get("base_url"),
        api_mode=rp.get("api_mode"),
        max_iterations=int(settings().get("max_turns") or 40),
        quiet_mode=True,
        platform="cron",
        enabled_toolsets=["file"],
        skip_context_files=True,
        skip_memory=True,
        trusted_local=True,
        internal_user_id=principal.user_id if principal else None,
        internal_user_role=principal.role if principal else None,
    )
    agent._persist_disabled = True
    agent._session_db = None
    agent._session_json_enabled = False
    agent.suppress_status_output = True
    agent._memory_nudge_interval = 0
    agent._skill_nudge_interval = 0
    set_thread_tool_whitelist(set(REVIEWER_TOOLS), "Tool '{tool_name}' denied: the reviewer is read-only")
    try:
        result = agent.run_conversation(user_message=prompt)
    finally:
        clear_thread_tool_whitelist()
        try:
            agent.close()
        except Exception:
            pass
    final = str((result or {}).get("final_response") or "") if isinstance(result, dict) else ""
    return final, model


def finding_text(job: Dict[str, Any], result: Dict[str, Any]) -> Tuple[str, str]:
    name = job.get("name") or job.get("id")
    findings = result.get("findings") or []
    title = f"Review found {len(findings)} problem{'s' if len(findings) != 1 else ''} in scheduled job \u201c{name}\u201d"
    lines = [f"- {f}" for f in findings[:12]]
    if result.get("summary"):
        lines.insert(0, result["summary"])
    lines.append(
        f"Reviewed by {result.get('model') or 'the review model'}. Its deliveries stay "
        f"marked Unreviewed. Ask the agent to fix these (cron job id {job.get('id')}); "
        "the change is reviewed again."
    )
    return title, "\n".join(lines)


def _tell_owner(job: Dict[str, Any], result: Dict[str, Any]) -> None:
    from cron.failure_alerts import notify_owner

    title, body = finding_text(job, result)
    asyncio.run(notify_owner(
        job, title, body, dedupe_key=f"cron-review:{job.get('id')}:{result.get('fingerprint')}",
    ))


def delivery_note(note: Optional[str]) -> Optional[str]:
    """The project-output delivery note, marked when run from an unreviewed job."""
    import os

    if os.environ.get(UNREVIEWED_ENV) != "unreviewed":
        return note
    return f"{note} \u00b7 Unreviewed" if note else "Unreviewed"

