"use client";

import { useEffect, useState } from "react";

import { Maximizable, MaximizeToggle } from "@/components/ui/Maximizable";
import { Pill } from "@/components/ui/Pill";
import type { Tool } from "@/types";

import { appApiPath } from "./toolsModel";

export interface HostingComponentView {
  role: string;
  provider: string;
  resource_ref: string;
  credential_provider?: string | null;
  credential_name?: string | null;
  last_status?: { state?: string; message?: string; revision?: string | null };
  last_polled_at?: string | null;
}

export interface ExternalHostingView {
  tool_id: string;
  tool_name: string;
  hosting_mode: string;
  monthly_spend_cap_usd?: number | null;
  components: HostingComponentView[];
  last_status?: { state?: string; alerts?: string[] };
  last_usage?: {
    monthly_spend_usd?: number | null;
    monthly_spend_cap_usd?: number | null;
    over_cap?: boolean;
  };
  last_polled_at?: string | null;
  mcp_endpoint_ref?: string | null;
}

interface ProviderDeployment {
  component: string;
  provider: string;
  id: string;
  state: string;
  url?: string | null;
  commit_sha?: string | null;
  branch?: string | null;
  created_at?: string | null;
}

function statusTone(state?: string): "success" | "warning" | "danger" | "muted" {
  if (!state) return "muted";
  if (state === "ready" || state === "ok" || state === "healthy" || state === "running") {
    return "success";
  }
  if (state === "auth_required" || state === "building" || state === "degraded") {
    return "warning";
  }
  if (state === "down" || state === "error" || state === "failed") {
    return "danger";
  }
  return "muted";
}

function statusLabel(state?: string): string {
  if (!state) return "Not polled";
  if (state === "auth_required") return "Not available (reconnect)";
  return state;
}

export function ExternalHostingPanel({ tool }: { tool: Tool }) {
  const [hosting, setHosting] = useState<ExternalHostingView | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [deployments, setDeployments] = useState<ProviderDeployment[] | null>(null);
  const [depErrors, setDepErrors] = useState<Array<{ component: string; message: string }>>([]);
  const [depLoading, setDepLoading] = useState(false);
  const [logComponent, setLogComponent] = useState<string>("");
  const [logLines, setLogLines] = useState<string[] | null>(null);
  const [logError, setLogError] = useState<string | null>(null);
  const [logLoading, setLogLoading] = useState(false);

  useEffect(() => {
    let active = true;
    void fetch(`${appApiPath(tool, "/hosting")}?mode=${tool.mode}`, { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : { hosting: null }))
      .then((body: { hosting?: ExternalHostingView | null }) => {
        if (!active) return;
        const rec = body.hosting ?? null;
        setHosting(rec);
        if (rec?.components?.length) {
          setLogComponent(rec.components[0].role);
        }
        setLoaded(true);
      })
      .catch(() => {
        if (active) setLoaded(true);
      });
    return () => {
      active = false;
    };
  }, [tool]);

  if (!loaded || !hosting) return null;

  const spend = hosting.last_usage?.monthly_spend_usd ?? null;
  const cap = hosting.monthly_spend_cap_usd ?? hosting.last_usage?.monthly_spend_cap_usd ?? null;
  const overCap = Boolean(hosting.last_usage?.over_cap);
  const overallState = hosting.last_status?.state;

  const loadDeployments = async () => {
    setDepLoading(true);
    setDepErrors([]);
    try {
      const res = await fetch(
        `${appApiPath(tool, "/hosting/deployments")}?mode=${tool.mode}&limit=10`,
        { cache: "no-store" },
      );
      const body = (await res.json().catch(() => ({}))) as {
        deployments?: ProviderDeployment[];
        errors?: Array<{ component: string; message: string }>;
      };
      setDeployments(body.deployments ?? []);
      setDepErrors(body.errors ?? []);
    } finally {
      setDepLoading(false);
    }
  };

  const loadLogs = async () => {
    setLogLoading(true);
    setLogError(null);
    try {
      const qs = new URLSearchParams({ mode: tool.mode, limit: "200" });
      if (logComponent) qs.set("component", logComponent);
      const res = await fetch(`${appApiPath(tool, "/hosting/logs")}?${qs.toString()}`, {
        cache: "no-store",
      });
      const body = (await res.json().catch(() => ({}))) as {
        lines?: string[];
        detail?: string;
      };
      if (!res.ok) throw new Error(body.detail || `Log fetch failed (${res.status})`);
      setLogLines(body.lines ?? []);
    } catch (err) {
      setLogError(err instanceof Error ? err.message : "Failed to load redacted logs.");
    } finally {
      setLogLoading(false);
    }
  };

  const card =
    "rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-5";
  const heading =
    "mb-2 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]";

  return (
    <div data-component="ExternalHostingPanel" className="flex flex-col gap-5">
      <section className={card}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className={heading}>External Hosting Components</h3>
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone="muted">
              {hosting.hosting_mode === "adopt" ? "Adopt-only (read & observe)" : hosting.hosting_mode}
            </Pill>
            {overallState ? (
              <Pill tone={statusTone(overallState)}>{statusLabel(overallState)}</Pill>
            ) : null}
          </div>
        </div>

        {overallState === "auth_required" ? (
          <p
            role="alert"
            className="mt-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-xs text-[var(--color-danger)]"
          >
            One or more provider credentials need reconnection in Settings → In&amp;Out → Hosting.
          </p>
        ) : null}

        {spend !== null || cap !== null ? (
          <div className="mt-3 flex flex-wrap items-center gap-3 text-xs text-[var(--color-muted)]">
            <span>
              Monthly spend:{" "}
              <strong className={overCap ? "text-[var(--color-danger)]" : "text-[var(--color-fg)]"}>
                {spend !== null ? `$${spend.toFixed(2)}` : "—"}
              </strong>
              {cap !== null ? ` / $${cap.toFixed(2)} cap` : ""}
            </span>
            {overCap ? <Pill tone="danger">Over spend cap</Pill> : null}
          </div>
        ) : null}

        {hosting.components.length ? (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--color-border)] text-[var(--color-muted)]">
                  <th className="py-2 pr-3 font-medium">Role</th>
                  <th className="py-2 pr-3 font-medium">Provider</th>
                  <th className="py-2 pr-3 font-medium">Resource</th>
                  <th className="py-2 pr-3 font-medium">Credential</th>
                  <th className="py-2 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {hosting.components.map((comp) => (
                  <tr
                    key={`${comp.role}:${comp.provider}:${comp.resource_ref}`}
                    className="border-b border-[var(--color-border)]/60 last:border-b-0"
                  >
                    <td className="py-2 pr-3 font-medium">{comp.role}</td>
                    <td className="py-2 pr-3 capitalize">{comp.provider}</td>
                    <td className="py-2 pr-3 font-mono">{comp.resource_ref}</td>
                    <td className="py-2 pr-3 text-[var(--color-muted)]">
                      {comp.credential_provider && comp.credential_name
                        ? `${comp.credential_provider}/${comp.credential_name}`
                        : "—"}
                    </td>
                    <td className="py-2">
                      <Pill tone={statusTone(comp.last_status?.state)}>
                        {statusLabel(comp.last_status?.state)}
                      </Pill>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-2 text-xs text-[var(--color-muted)]">No provider components attached.</p>
        )}
      </section>

      <section className={card}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className={heading}>Live Provider Deployments</h3>
          <button
            type="button"
            disabled={depLoading}
            aria-label="Refresh external deployments"
            data-appmcp-hint="Fetch latest deployments from attached external providers"
            onClick={() => void loadDeployments()}
            className="min-h-[36px] rounded-xl border border-[var(--color-border)] px-3 text-xs"
          >
            {depLoading ? "Loading…" : deployments ? "Refresh deployments" : "Load deployments"}
          </button>
        </div>
        {depErrors.map((err, idx) => (
          <p key={idx} role="alert" className="mt-2 text-xs text-[var(--color-danger)]">
            {err.component}: {err.message}
          </p>
        ))}
        {deployments ? (
          deployments.length ? (
            <ul className="mt-3 flex flex-col gap-2 text-xs">
              {deployments.map((d) => (
                <li
                  key={`${d.component}:${d.id}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--color-border)]/70 px-3 py-2"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{d.component}</span>
                    <span className="capitalize text-[var(--color-muted)]">{d.provider}</span>
                    {d.commit_sha ? <code className="font-mono">{d.commit_sha.slice(0, 8)}</code> : null}
                    {d.branch ? <span className="text-[var(--color-muted)]">({d.branch})</span> : null}
                  </div>
                  <Pill tone={statusTone(d.state)}>{d.state}</Pill>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-xs text-[var(--color-muted)]">No recent deployments returned.</p>
          )
        ) : null}
      </section>

      {hosting.components.length ? (
        <section className={card}>
          <h3 className={heading}>Redacted Component Logs</h3>
          <Maximizable
            component="ExternalHostingLogs"
            title="Redacted Component Logs"
            className="flex flex-col gap-2"
          >
            {({ maximized }) => (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={logComponent}
                    onChange={(e) => setLogComponent(e.target.value)}
                    aria-label="Select component for logs"
                    data-appmcp-hint="Choose which external component's redacted logs to load"
                    className="min-h-[40px] rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-xs"
                  >
                    {hosting.components.map((c) => (
                      <option key={`${c.role}:${c.provider}`} value={c.role}>
                        {c.role} ({c.provider})
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={logLoading}
                    aria-label="Load redacted component logs"
                    data-appmcp-hint="Fetch bounded secret-redacted logs for the selected component"
                    onClick={() => void loadLogs()}
                    className="min-h-[40px] rounded-xl border border-[var(--color-border)] px-4 text-xs"
                  >
                    {logLoading ? "Loading…" : logLines ? "Reload logs" : "Load redacted logs"}
                  </button>
                  {logLines ? (
                    <>
                      <span className="flex-1" />
                      <MaximizeToggle />
                    </>
                  ) : null}
                </div>
                {logError ? (
                  <p role="alert" className="text-xs text-[var(--color-danger)]">
                    {logError}
                  </p>
                ) : null}
                {logLines ? (
                  <pre
                    tabIndex={maximized ? 0 : undefined}
                    className={`${maximized ? "min-h-0 flex-1" : "max-h-72"} overflow-auto rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)] p-3 font-mono text-xs text-[var(--color-fg)] [overflow-wrap:anywhere] whitespace-pre-wrap`}
                  >
                    {logLines.join("\n") || "No log lines returned."}
                  </pre>
                ) : null}
              </>
            )}
          </Maximizable>
        </section>
      ) : null}
    </div>
  );
}
