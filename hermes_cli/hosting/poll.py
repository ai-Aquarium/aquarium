"""Default-off background poller for adopted external solutions (P8-3 PR 3/4).

Runs as a oneshot pass (``python -m hermes_cli.hosting.poll``) invoked by
``deploy/aquarium-hosting-poll.timer``.

No-regression contract (R2):
- Calls ``registry.list_external_hosting()`` first.
- When no external solutions are adopted (or ``tool_hosting`` does not exist
  yet), exits immediately with zero network or provider API calls.
- Credentials are read from ``CredentialStore`` in-process and never logged,
  materialized to disk, or stored in ``last_status_json`` / ``last_usage_json``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from hermes_cli.hosting import get_provider
from hermes_cli.hosting.base import (
    ProviderAuthError,
    ProviderError,
    ProviderNotBuilt,
)
from hermes_cli.hosting.registry import (
    HOSTING_COMPONENTS_TABLE,
    HOSTING_TABLE,
    ExternalHostingRecord,
    HostingComponentSpec,
)

if TYPE_CHECKING:
    from hermes_cli.tools_registry import ToolRegistry

logger = logging.getLogger(__name__)


@dataclass
class ComponentPollResult:
    role: str
    provider: str
    resource_ref: str
    state: str
    message: str = ""
    url: Optional[str] = None
    revision: Optional[str] = None
    monthly_spend_usd: Optional[float] = None

    def to_status_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "message": self.message,
            "url": self.url,
            "revision": self.revision,
        }


@dataclass
class SolutionPollResult:
    tool_id: str
    tool_name: str
    state: str
    monthly_spend_usd: Optional[float]
    monthly_spend_cap_usd: Optional[float]
    over_cap: bool
    alerts: List[str] = field(default_factory=list)
    components: List[ComponentPollResult] = field(default_factory=list)


@dataclass
class PollSummary:
    polled: int = 0
    results: List[SolutionPollResult] = field(default_factory=list)


async def load_component_credentials(
    comp: HostingComponentSpec,
    *,
    principal: Optional[Any] = None,
    cred_loader: Optional[Callable[[str, str], Any]] = None,
) -> Dict[str, Any]:
    """Load non-materialized provider credentials for *comp* under C2 visibility."""
    if not comp.credential_provider or not comp.credential_name:
        return {}
    if cred_loader is not None:
        raw = cred_loader(comp.credential_provider, comp.credential_name)
        if asyncio.iscoroutine(raw):
            raw = await raw
        return dict(raw or {})
    if principal is None:
        return {}
    try:
        from hermes_cli.credential_store import default_credential_store

        store = default_credential_store()
        cred = await store.get(principal, comp.credential_provider, comp.credential_name)
        return dict(cred.payload) if cred is not None else {}
    except Exception as exc:  # noqa: BLE001 - best-effort credential lookup
        logger.debug(
            "Credential lookup failed for %s/%s: %s",
            comp.credential_provider,
            comp.credential_name,
            exc,
        )
        return {}


def _aggregate_state(states: List[str]) -> str:
    if not states:
        return "unknown"
    if any(s == "auth_required" for s in states):
        return "auth_required"
    if any(s in ("down", "error", "failed") for s in states):
        return "down"
    if any(s in ("building", "degraded") for s in states):
        return "degraded"
    if all(s in ("ready", "ok", "healthy", "running") for s in states):
        return "ready"
    return "unknown"


async def poll_component(
    comp: HostingComponentSpec,
    *,
    principal: Optional[Any] = None,
    cred_loader: Optional[Callable[[str, str], Any]] = None,
) -> ComponentPollResult:
    """Poll one component's read-only status and usage via its provider adapter."""
    creds = await load_component_credentials(
        comp, principal=principal, cred_loader=cred_loader
    )
    try:
        adapter = get_provider(comp.provider, creds)
    except (KeyError, ValueError, ProviderNotBuilt) as exc:
        return ComponentPollResult(
            role=comp.role,
            provider=comp.provider,
            resource_ref=comp.resource_ref,
            state="error",
            message=str(exc),
        )

    try:
        st = await adapter.status(comp.resource_ref, config=comp.config)
    except ProviderAuthError:
        return ComponentPollResult(
            role=comp.role,
            provider=comp.provider,
            resource_ref=comp.resource_ref,
            state="auth_required",
            message="Provider credential expired or unauthorized — reconnect in Settings.",
        )
    except (ProviderError, ProviderNotBuilt) as exc:
        return ComponentPollResult(
            role=comp.role,
            provider=comp.provider,
            resource_ref=comp.resource_ref,
            state="error",
            message=str(exc),
        )

    spend: Optional[float] = None
    try:
        usage = await adapter.usage(comp.resource_ref, config=comp.config)
        spend = usage.spend_usd
    except (ProviderAuthError, ProviderError, ProviderNotBuilt):
        spend = None

    return ComponentPollResult(
        role=comp.role,
        provider=comp.provider,
        resource_ref=comp.resource_ref,
        state=st.state,
        message=st.detail or "",
        url=st.url,
        revision=st.revision,
        monthly_spend_usd=spend,
    )


async def poll_once(
    registry: "ToolRegistry",
    *,
    cred_loader: Optional[Callable[[str, str], Dict[str, Any]]] = None,
    alert_callback: Optional[Callable[[str, str, List[str]], None]] = None,
    connection: Optional[Any] = None,
) -> PollSummary:
    """Run one default-off poll pass across all adopted external solutions."""
    records: List[ExternalHostingRecord] = await registry.list_external_hosting(
        connection=connection
    )
    if not records:
        return PollSummary(polled=0)

    own = connection is None
    conn = connection or await registry._connect()
    summary = PollSummary()
    try:
        for rec in records:
            owner_principal = None
            if cred_loader is None:
                owner_id = await conn.fetchval(
                    "SELECT owner_user_id FROM tools WHERE id = $1", rec.tool_id
                )
                if owner_id:
                    from hermes_cli.access import Principal

                    owner_principal = Principal(
                        user_id=str(owner_id), role="member", display=str(owner_id)
                    )
            comp_results: List[ComponentPollResult] = []
            for comp in rec.components:
                comp_results.append(
                    await poll_component(
                        comp, principal=owner_principal, cred_loader=cred_loader
                    )
                )

            overall_state = _aggregate_state([c.state for c in comp_results])
            spends = [c.monthly_spend_usd for c in comp_results if c.monthly_spend_usd is not None]
            total_spend = round(sum(spends), 2) if spends else None
            over_cap = (
                total_spend is not None
                and rec.monthly_spend_cap_usd is not None
                and total_spend > rec.monthly_spend_cap_usd
            )

            alerts: List[str] = []
            if overall_state == "auth_required":
                alerts.append("auth_required")
            elif overall_state == "down":
                alerts.append("component_down")
            if over_cap:
                alerts.append("spend_cap_exceeded")

            status_payload = {
                "state": overall_state,
                "alerts": alerts,
                "components_total": len(comp_results),
            }
            usage_payload = {
                "monthly_spend_usd": total_spend,
                "monthly_spend_cap_usd": rec.monthly_spend_cap_usd,
                "over_cap": over_cap,
            }

            await conn.execute(
                f"""
                UPDATE {HOSTING_TABLE}
                SET last_status_json = $2::jsonb,
                    last_usage_json = $3::jsonb,
                    last_polled_at = NOW(),
                    updated_at = NOW()
                WHERE tool_id = $1
                """,
                rec.tool_id,
                json.dumps(status_payload, sort_keys=True),
                json.dumps(usage_payload, sort_keys=True),
            )
            for cr in comp_results:
                await conn.execute(
                    f"""
                    UPDATE {HOSTING_COMPONENTS_TABLE}
                    SET last_status_json = $5::jsonb,
                        last_polled_at = NOW(),
                        updated_at = NOW()
                    WHERE tool_id = $1 AND role = $2 AND provider = $3 AND resource_ref = $4
                    """,
                    rec.tool_id,
                    cr.role,
                    cr.provider,
                    cr.resource_ref,
                    json.dumps(cr.to_status_dict(), sort_keys=True),
                )

            if alerts and alert_callback is not None:
                alert_callback(rec.tool_name, overall_state, alerts)

            summary.results.append(
                SolutionPollResult(
                    tool_id=rec.tool_id,
                    tool_name=rec.tool_name,
                    state=overall_state,
                    monthly_spend_usd=total_spend,
                    monthly_spend_cap_usd=rec.monthly_spend_cap_usd,
                    over_cap=over_cap,
                    alerts=alerts,
                    components=comp_results,
                )
            )
        summary.polled = len(summary.results)
        return summary
    finally:
        if own:
            await conn.close()


async def _main() -> None:
    from hermes_cli.datastore import get_store
    from hermes_cli.tools_registry import ToolRegistry

    for mode in ("prod", "dev"):
        try:
            reg = ToolRegistry(get_store("supabase-app", mode))
            res = await poll_once(reg)
            if res.polled:
                logger.info("hosting-poll (%s): polled %d external solution(s)", mode, res.polled)
        except Exception as exc:  # noqa: BLE001 - oneshot resilience
            logger.debug("hosting-poll (%s) skipped: %s", mode, exc)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())
