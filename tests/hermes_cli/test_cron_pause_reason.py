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
