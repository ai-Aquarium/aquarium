"""Unit tests for optional pause reason on POST /api/cron/jobs/{job_id}/pause."""

import pytest

from hermes_cli import web_server


@pytest.mark.asyncio
async def test_pause_cron_job_forwards_optional_reason(monkeypatch):
    calls = []

    def fake_call(profile, fn_name, job_id, **kwargs):
        calls.append((profile, fn_name, job_id, kwargs))
        return {"id": job_id, "state": "paused", "paused_reason": kwargs.get("reason")}

    monkeypatch.setattr(web_server, "_call_cron_for_profile", fake_call)

    res1 = await web_server.pause_cron_job(
        "job-1",
        profile="default",
        body=web_server.CronJobPauseBody(reason="  maintenance  "),
    )
    assert res1["paused_reason"] == "maintenance"
    assert calls[-1] == ("default", "pause_job", "job-1", {"reason": "maintenance"})

    res2 = await web_server.pause_cron_job("job-2", profile="default", body=None)
    assert res2["paused_reason"] is None
    assert calls[-1] == ("default", "pause_job", "job-2", {"reason": None})


def test_activity_running_exposes_project_id_for_detached_project_jobs(tmp_path):
    import json
    from types import SimpleNamespace

    from hermes_cli import activity_running as act

    cron_dir = tmp_path / "cron"
    cron_dir.mkdir()
    (cron_dir / "jobs.json").write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": "detached-proj-job",
                        "name": "Project: Archived",
                        "state": "paused",
                        "enabled": False,
                        "paused_reason": "project archived",
                        "origin": {"kind": "project", "project_id": "proj-123"},
                    },
                    {
                        "id": "standalone-job",
                        "name": "Standalone",
                        "state": "paused",
                        "enabled": False,
                        "paused_reason": "project archived manually",
                    },
                ]
            }
        )
    )
    principal = SimpleNamespace(
        user_id="admin-1",
        role="admin",
        is_owner=True,
        private_visibility="private:admin-1",
    )
    summary = act.scheduled_summary(
        principal,
        set(),
        job_dirs=[("default", cron_dir)],
    )
    by_id = {item["id"]: item for item in summary["items"]}
    assert by_id["detached-proj-job"]["project_id"] == "proj-123"
    assert by_id["standalone-job"]["project_id"] is None
