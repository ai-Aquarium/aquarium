"""Tell a job's owner in Needs you when it keeps failing.

A failed run is otherwise only recorded in ``jobs.json`` and the job's output
file, which the agent's restricted terminal user cannot read, so a broken
scheduled script can fail for days unnoticed. The second failure in a row
raises one Needs-you item per streak; a success resets the count.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

FAILURES_BEFORE_ALERT = 2

Notifier = Callable[[str, dict], Awaitable[Any]]


def alert_if_failing(job_id: str) -> bool:
    """Start raising the alert when the job just reached the threshold."""
    try:
        from cron.jobs import get_job

        job = get_job(job_id)
    except Exception:
        return False
    if not job or int(job.get("consecutive_failures") or 0) != FAILURES_BEFORE_ALERT:
        return False
    threading.Thread(
        target=lambda: asyncio.run(raise_alert(job)),
        name=f"cron-failure-alert-{job_id}",
        daemon=True,
    ).start()
    return True


def alert_text(job: dict) -> tuple[str, str]:
    name = job.get("name") or job.get("id")
    count = int(job.get("consecutive_failures") or 0)
    title = f"Scheduled job \u201c{name}\u201d failed {count} times in a row"
    error = str(job.get("last_error") or "no error message").strip()
    if len(error) > 600:
        error = error[:600] + "\u2026"
    lines = [f"Last error: {error}"]
    if job.get("script"):
        lines.append(f"Script: {job['script']}")
    if job.get("next_run_at"):
        lines.append(f"Next run: {job['next_run_at']}")
    lines.append(
        f"Ask the agent to fix the job or pause it (cron job id {job.get('id')})."
    )
    return title, "\n".join(lines)


async def raise_alert(job: dict, notify: Optional[Notifier] = None) -> bool:
    """Create the Needs-you item for the job's owner. Never raises."""
    try:
        user_id = job.get("owner_user_id") or await _install_owner_id()
        result = await (notify or _notify)(user_id, job)
        if getattr(result, "created", False) and getattr(result, "deliver_now", True):
            from hermes_cli import needs_you

            await needs_you.push_new(
                user_id, needs_you.notification_entries([result.notification], user_id)
            )
        return True
    except Exception as exc:  # noqa: BLE001 - an alert must never break the tick
        logger.info("cron job %s failing; no Needs-you alert (%s)", job.get("id"), exc)
        return False


async def notify_owner(job: dict, title: str, body: str, *, dedupe_key: str) -> bool:
    """One Needs-you item for the job's owner (deduplicated by *dedupe_key*).
    Never raises."""
    try:
        from hermes_cli import needs_you
        from hermes_cli.datastore import get_store
        from hermes_cli.human_comms import NotificationStore

        user_id = job.get("owner_user_id") or await _install_owner_id()
        store = NotificationStore(get_store("supabase-app", "prod"))
        await store.initialize()
        result = await store.create(
            kind="proactive_ask",
            target_user_id=user_id,
            title=title,
            body=body,
            reversible=False,
            dedupe_key=dedupe_key,
            context={"cron_job_id": job.get("id")},
        )
        if getattr(result, "created", False) and getattr(result, "deliver_now", True):
            await needs_you.push_new(
                user_id, needs_you.notification_entries([result.notification], user_id)
            )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.info("cron job %s: no Needs-you item (%s)", job.get("id"), exc)
        return False


async def _install_owner_id() -> str:
    from hermes_cli.access import PrincipalStore
    from hermes_cli.datastore import get_store

    owner = await PrincipalStore(get_store("supabase-app", "prod")).get_owner()
    if owner is None:
        raise RuntimeError("no owner is enrolled yet")
    return owner.user_id


async def _notify(user_id: str, job: dict) -> Any:
    from hermes_cli.datastore import get_store
    from hermes_cli.human_comms import NotificationStore

    title, body = alert_text(job)
    store = NotificationStore(get_store("supabase-app", "prod"))
    await store.initialize()
    return await store.create(
        kind="proactive_ask",
        target_user_id=user_id,
        title=title,
        body=body,
        reversible=False,
        dedupe_key=f"cron-failing:{job.get('id')}:{job.get('last_run_at')}",
        context={"cron_job_id": job.get("id")},
    )
