"""Independent review of recurring script jobs: who gets reviewed, what
reopens a review, how findings reach the owner, and the Unreviewed mark."""

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cron import review

PASS = '```json\n{"summary": "ok", "steps": [{"step": "1", "result": "pass", "evidence": "ls"}], "findings": []}\n```'
FAIL = ('Checked.\n```json\n{"summary": "runs too early", "steps": [{"step": "2", "result": "fail", '
        '"evidence": "cost file lands Mon 12:23"}], "findings": ["Monday 12:00 runs before the cost file lands."]}\n```')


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
    monkeypatch.setattr(review, "settings", lambda: {})
    monkeypatch.delenv(review.UNREVIEWED_ENV, raising=False)
    (home / "scripts" / "report.sh").write_text("echo report\n")
    return home


def _create(**kw):
    from tools.cronjob_tools import cronjob

    args = {"action": "create", "schedule": "0 12 * * 1", "script": "report.sh", "no_agent": True}
    args.update(kw)
    return json.loads(cronjob(**args))


def _job(job_id):
    from cron.jobs import get_job

    return get_job(job_id)


def _no_threads(monkeypatch):
    started = []
    monkeypatch.setattr(review.threading, "Thread", lambda target, args, **kw: MagicMock(
        start=lambda: started.append(args[0]["id"])))
    return started


def test_only_recurring_script_jobs_are_reviewed(cron_env):
    assert review.reviewable(_job(_create()["job_id"]))
    assert not review.reviewable(_job(_create(script=None, no_agent=None, prompt="p")["job_id"]))
    assert not review.reviewable(_job(_create(schedule="2099-01-01T09:00:00")["job_id"]))


def test_new_job_is_pending_and_marked_unreviewed(cron_env):
    out = _create()
    assert out["job"]["review"]["state"] == "pending"
    assert "marked Unreviewed" in out["job"]["review"]["note"]
    assert review.script_env(_job(out["job_id"])) == {review.UNREVIEWED_ENV: "unreviewed"}


def test_tick_opens_one_review_at_a_time(cron_env, monkeypatch):
    a, b = _create()["job_id"], _create(name="b")["job_id"]
    started = _no_threads(monkeypatch)

    assert review.tick() in (a, b)
    assert review.tick() is None  # one is already running in this process
    assert len(started) == 1
    assert {_job(a)["review"]["state"], _job(b)["review"]["state"]} == {"pending"}
    review._active = None


def test_pass_clears_the_mark(cron_env):
    job_id = _create()["job_id"]
    result = review.review(_job(job_id), run=lambda prompt: (PASS, "model-b"))
    job = _job(job_id)
    assert result["state"] == job["review"]["state"] == "passed"
    assert job["review"]["model"] == "model-b"
    assert not review.unreviewed(job) and review.script_env(job) == {}


def test_findings_go_to_the_owner_once_per_version(cron_env, monkeypatch):
    calls = []

    async def fake_notify(job, title, body, *, dedupe_key):
        calls.append((title, body, dedupe_key))
        return True

    monkeypatch.setattr("cron.failure_alerts.notify_owner", fake_notify)
    job_id = _create(name="BM weekly")["job_id"]
    review.review(_job(job_id), run=lambda prompt: (FAIL, "model-b"))
    review.review(_job(job_id), run=lambda prompt: (FAIL, "model-b"))

    assert _job(job_id)["review"]["state"] == "findings"
    assert review.unreviewed(_job(job_id))
    (t1, body, k1), (_, _, k2) = calls
    assert t1 == "Review found 1 problem in scheduled job \u201cBM weekly\u201d"
    assert "Monday 12:00 runs before the cost file lands." in body
    assert k1 == k2  # same version of the job → the Needs-you item is deduplicated


def test_editing_the_script_or_schedule_reopens_review(cron_env, monkeypatch):
    from tools.cronjob_tools import cronjob

    _no_threads(monkeypatch)
    job_id = _create()["job_id"]
    review.tick()
    review._active = None
    review.review(_job(job_id), run=lambda prompt: (PASS, "m"))
    review.tick()
    assert _job(job_id)["review"]["state"] == "passed"

    (cron_env / "scripts" / "report.sh").write_text("echo changed\n")
    review.tick()
    assert _job(job_id)["review"]["state"] in ("pending", "running")
    review._active = None

    review.review(_job(job_id), run=lambda prompt: (PASS, "m"))
    cronjob(action="update", job_id=job_id, schedule="0 15 * * 1")
    review.tick()
    assert _job(job_id)["review"]["state"] in ("pending", "running")
    review._active = None


def test_editing_a_script_the_job_runs_reopens_review(cron_env, monkeypatch):
    _no_threads(monkeypatch)
    scripts = cron_env / "scripts"
    (scripts / "report.sh").write_text('cd "$(dirname "$0")"\npython3 gp.py --x\n')
    (scripts / "gp.py").write_text("import os\nimport tail_lib\n")
    (scripts / "tail_lib.py").write_text("RATE = 1\n")
    (scripts / "unrelated.py").write_text("x = 1\n")
    job_id = _create()["job_id"]
    assert [p.name for p in review.helper_files(_job(job_id))] == ["gp.py", "tail_lib.py"]
    review.tick()
    review._active = None
    review.review(_job(job_id), run=lambda prompt: (PASS, "m"))

    (scripts / "unrelated.py").write_text("x = 2\n")
    review.tick()
    assert _job(job_id)["review"]["state"] == "passed"

    (scripts / "tail_lib.py").write_text("RATE = 2\n")
    review.tick()
    assert _job(job_id)["review"]["state"] in ("pending", "running")
    review._active = None
    assert "## Files the script runs" in review.build_prompt(_job(job_id))


def test_helper_scan_stays_in_the_script_folder(cron_env, tmp_path):
    (tmp_path / "outside.py").write_text("x = 1\n")
    (cron_env / "scripts" / "report.sh").write_text(f"python3 ../../outside.py {tmp_path}/outside.py\n")
    assert review.helper_files(_job(_create()["job_id"])) == []
    assert "## Files the script runs" not in review.build_prompt(_job(_create(name="b")["job_id"]))


def test_reviewer_errors_retry_then_stop(cron_env):
    job_id = _create()["job_id"]

    def broken(prompt):
        raise RuntimeError("provider down")

    states = [review.review(_job(job_id), run=broken)["state"] for _ in range(review.MAX_ATTEMPTS)]
    assert states == ["pending"] * (review.MAX_ATTEMPTS - 1) + ["error"]
    assert "provider down" in _job(job_id)["review"]["error"]


def test_reviewer_refuses_when_the_owner_is_gone(cron_env, monkeypatch):
    monkeypatch.setattr("cron.scheduler.resolve_run_principal",
                        lambda owner: (None, "owner u-x is not an active person"))
    job_id = _create()["job_id"]
    assert review.review(_job(job_id))["error"] == "owner u-x is not an active person"


def test_failed_step_without_findings_still_counts():
    verdict = review.parse_verdict(
        '```json\n{"steps": [{"step": "3", "result": "fail", "evidence": "hard-coded 2026"}], "findings": []}\n```'
    )
    assert verdict["findings"] == ["Step 3: hard-coded 2026"]
    with pytest.raises(ValueError):
        review.parse_verdict("looks fine to me")


def test_prompt_carries_the_checklist_preview_and_job(cron_env):
    job = _job(_create(inputs=["/data/{period}/*.csv"], input_period="weekly-mon")["job_id"])
    prompt = review.build_prompt(job)
    assert "scheduling-recurring-jobs" in prompt
    assert '"next_runs"' in prompt and '"inputs_arrival"' in prompt
    assert '"script": "report.sh"' in prompt
    assert "its author's claims are not evidence" in prompt


def test_prompt_lists_other_jobs_running_the_same_script(cron_env):
    job = _job(_create(name="weekly-mon")["job_id"])
    _create(name="weekly-tue", schedule="0 10,14 * * 2")
    _create(name="other", script="env.sh")
    prompt = review.build_prompt(job)
    assert "## Other jobs that run the same script" in prompt
    assert '"name": "weekly-tue"' in prompt and '"name": "other"' not in prompt
    assert "## Other jobs" not in review.build_prompt(_job(_create(name="solo", script="solo.sh")["job_id"]))


def test_disabled_review_drops_the_mark(cron_env, monkeypatch):
    monkeypatch.setattr(review, "settings", lambda: {"enabled": False})
    out = _create()
    assert "review" not in out["job"]
    assert review.tick() is None
    assert not review.unreviewed(_job(out["job_id"]))


def test_reviewer_is_read_only_and_separate(cron_env, monkeypatch):
    seen = {}

    class FakeAgent:
        def __init__(self, **kw):
            seen["kw"] = kw

        def run_conversation(self, user_message):
            from hermes_cli import plugins

            seen["whitelist"] = set(plugins._thread_tool_whitelist.allowed)
            seen["persist"] = self._persist_disabled
            return {"final_response": PASS}

        def close(self):
            pass

    monkeypatch.setattr("run_agent.AIAgent", FakeAgent)
    monkeypatch.setattr(review, "_runtime", lambda: ({"provider": "p"}, "model-b"))
    monkeypatch.setattr("cron.scheduler.resolve_run_principal",
                        lambda owner: (MagicMock(user_id=owner, role="owner"), None))
    final, model = review._run_reviewer("prompt", {"owner_user_id": "u-leo"})

    from hermes_cli import plugins

    assert (final, model) == (PASS, "model-b")
    assert seen["whitelist"] == {"read_file", "search_files"}
    assert seen["kw"]["enabled_toolsets"] == ["file"] and seen["kw"]["skip_memory"]
    assert seen["persist"] is True  # never written into anyone's chat history
    assert seen["kw"]["internal_user_id"] == "u-leo"  # sees what the job's runs see
    assert plugins._thread_tool_whitelist.allowed is None


def test_script_of_an_unreviewed_job_sees_the_mark(cron_env):
    from cron.scheduler import _run_job_script

    (cron_env / "scripts" / "env.sh").write_text('echo "mark=${HERMES_CRON_REVIEW:-none}"\n')
    job = _job(_create(script="env.sh")["job_id"])
    assert _run_job_script("env.sh", job) == (True, "mark=unreviewed")
    review.review(job, run=lambda prompt: (PASS, "m"))
    assert _run_job_script("env.sh", _job(job["id"])) == (True, "mark=none")


def test_project_delivery_note_is_marked(monkeypatch):
    assert review.delivery_note("20261221, forward") == "20261221, forward"
    monkeypatch.setenv(review.UNREVIEWED_ENV, "unreviewed")
    assert review.delivery_note("20261221, forward") == "20261221, forward \u00b7 Unreviewed"
    assert review.delivery_note(None) == "Unreviewed"


def test_cron_delivery_header_is_marked(cron_env):
    from cron.scheduler import _deliver_result
    from gateway.config import Platform

    pconfig = MagicMock(enabled=True)
    mock_cfg = MagicMock(platforms={Platform.TELEGRAM: pconfig})
    job = {**_job(_create(name="BM weekly")["job_id"]),
           "deliver": "origin", "origin": {"platform": "telegram", "chat_id": "1"}}
    with patch("gateway.config.load_gateway_config", return_value=mock_cfg), \
         patch("tools.send_message_tool._send_to_platform",
               new=AsyncMock(return_value={"success": True})) as send:
        _deliver_result(job, "done")
    sent = send.call_args.kwargs.get("content") or send.call_args[0][-1]
    assert "Cronjob Response: BM weekly (Unreviewed)" in sent


def _record_ok_run(job, output="report written\n"):
    path = Path(os.environ["HERMES_HOME"]) / "cron" / "output" / f"{job['id']}.md"
    path.write_text(output)
    review.record_run(job, review.run_started(job), path)


def test_first_successful_run_reopens_the_review_once(cron_env, monkeypatch):
    _no_threads(monkeypatch)
    job_id = _create()["job_id"]
    review.tick()
    review._active = None
    review.review(_job(job_id), run=lambda prompt: (FAIL, "m"))
    assert _job(job_id)["review"]["run_seen"] is False

    review.tick()
    assert _job(job_id)["review"]["state"] == "findings"  # nothing new to judge yet

    _record_ok_run(_job(job_id))
    review.tick()
    assert _job(job_id)["review"]["state"] in ("pending", "running")
    review._active = None

    review.review(_job(job_id), run=lambda prompt: (FAIL, "m"))
    assert _job(job_id)["review"]["run_seen"] is True
    _record_ok_run(_job(job_id))
    review.tick()
    assert _job(job_id)["review"]["state"] == "findings"  # already reviewed with a run


def test_a_run_of_an_edited_version_is_not_proof(cron_env):
    job = _job(_create()["job_id"])
    version = review.run_started(job)
    (cron_env / "scripts" / "report.sh").write_text("echo edited mid-run\n")
    review.record_run(job, version, "")
    assert "last_ok_run" not in _job(job["id"])


def test_prompt_shows_the_run_of_this_version(cron_env):
    job_id = _create()["job_id"]
    assert "no run of this version yet" in review.build_prompt(_job(job_id))

    _record_ok_run(_job(job_id), "waiting for input: 20261221\n")
    prompt = review.build_prompt(_job(job_id))
    assert "latest successful run of this exact version" in prompt
    assert "waiting for input: 20261221" in prompt

    (cron_env / "scripts" / "report.sh").write_text("echo changed\n")
    assert "no run of this version yet" in review.build_prompt(_job(job_id))


def test_scheduled_success_records_the_run(cron_env, monkeypatch):
    import cron.scheduler as sched

    job_id = _create()["job_id"]
    monkeypatch.setattr(sched, "run_job", lambda job: (True, "out", "report done", None))
    monkeypatch.setattr(sched, "_deliver_result", lambda *a, **kw: None)
    assert sched.run_one_job(_job(job_id))
    run = _job(job_id)["last_ok_run"]
    assert run["fingerprint"] == review.fingerprint(_job(job_id))

    monkeypatch.setattr(sched, "run_job", lambda job: (False, "out", "", "exit 1"))
    (cron_env / "scripts" / "report.sh").write_text("exit 1\n")
    assert sched.run_one_job(_job(job_id))
    assert _job(job_id)["last_ok_run"] == run  # a failed run proves nothing
