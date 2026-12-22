"use client";

/**
 * Settings → In&Out → Hosting: manages non-materialized provider tokens used
 * by external-solution adapters (Vercel, Railway, Supabase Management, GitHub,
 * and generic External MCP bearer tokens). Tokens are stored via the unified
 * credential store and never returned unredacted or materialized for terminals.
 */
import { useCallback, useEffect, useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { PanelLoading } from "@/components/ui/PanelLoading";
import type { CredentialEntry } from "@/types";

export interface HostingProviderSpec {
  kind: string;
  provider: string;
  title: string;
  extraField?: { key: string; label: string; placeholder: string };
}

export const HOSTING_PROVIDER_SPECS: readonly HostingProviderSpec[] = [
  {
    kind: "vercel-token",
    provider: "vercel",
    title: "Vercel",
    extraField: {
      key: "team_id",
      label: "Team ID (optional)",
      placeholder: "team_...",
    },
  },
  {
    kind: "railway-token",
    provider: "railway",
    title: "Railway",
    extraField: {
      key: "workspace_id",
      label: "Workspace ID (optional)",
      placeholder: "ws_...",
    },
  },
  {
    kind: "supabase-management",
    provider: "supabase",
    title: "Supabase Management",
    extraField: {
      key: "org_slug",
      label: "Organization slug (optional)",
      placeholder: "my-org",
    },
  },
  {
    kind: "github-token",
    provider: "github",
    title: "GitHub",
  },
  {
    kind: "external-mcp-token",
    provider: "external-mcp",
    title: "External MCP Bearer",
    extraField: {
      key: "endpoint_url",
      label: "Endpoint URL (optional)",
      placeholder: "https://app.example.com/api/ops-mcp",
    },
  },
] as const;

const HOSTING_KINDS = new Set(HOSTING_PROVIDER_SPECS.map((s) => s.kind));

export function isHostingCredential(entry: CredentialEntry): boolean {
  return HOSTING_KINDS.has(entry.kind);
}

function specForKind(kind: string): HostingProviderSpec | undefined {
  return HOSTING_PROVIDER_SPECS.find((s) => s.kind === kind);
}

function entrySummary(entry: CredentialEntry): string | null {
  const payload = entry.payload ?? {};
  const parts: string[] = [];
  for (const key of ["label", "team_id", "workspace_id", "org_slug", "endpoint_url"]) {
    const val = payload[key];
    if (typeof val === "string" && val.trim()) {
      parts.push(key === "label" ? val.trim() : `${key}: ${val.trim()}`);
    }
  }
  return parts.length > 0 ? parts.join(" · ") : null;
}

export function HostingConnections({ userId }: { userId?: string } = {}) {
  const [entries, setEntries] = useState<CredentialEntry[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [confirmEntry, setConfirmEntry] = useState<CredentialEntry | null>(null);

  const [kind, setKind] = useState<string>(HOSTING_PROVIDER_SPECS[0].kind);
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [extraVal, setExtraVal] = useState("");
  const [label, setLabel] = useState("");

  const activeSpec = specForKind(kind) ?? HOSTING_PROVIDER_SPECS[0];

  const isOwnEntry = (entry: CredentialEntry): boolean => {
    if (userId) return entry.owner_user_id === userId;
    return entry.visibility !== "shared";
  };

  const reload = useCallback(async () => {
    try {
      const res = await fetch("/api/credentials", { cache: "no-store" });
      if (!res.ok) {
        setError("Could not load hosting credentials.");
      } else {
        const data = (await res.json()) as { credentials?: CredentialEntry[] };
        setEntries((data.credentials ?? []).filter(isHostingCredential));
        setError(null);
      }
    } catch {
      setError("Could not load hosting credentials.");
    }
    setLoaded(true);
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => void reload(), 0);
    return () => clearTimeout(timer);
  }, [reload]);

  const resetForm = () => {
    setName("");
    setToken("");
    setExtraVal("");
    setLabel("");
    setAdding(false);
  };

  const save = async () => {
    const trimmedName = name.trim();
    const trimmedToken = token.trim();
    if (!trimmedName) {
      setError("Enter a connection name.");
      return;
    }
    if (!trimmedToken) {
      setError("Enter the provider token.");
      return;
    }
    if (
      entries.some(
        (e) =>
          isOwnEntry(e) &&
          e.provider === activeSpec.provider &&
          e.name === trimmedName,
      )
    ) {
      setError(
        `A ${activeSpec.title} connection named "${trimmedName}" already exists. Choose a different name or disconnect it first.`,
      );
      return;
    }
    setError(null);
    setStatusMsg(null);
    const payload: Record<string, string> = { token: trimmedToken };
    if (activeSpec.extraField && extraVal.trim()) {
      payload[activeSpec.extraField.key] = extraVal.trim();
    }
    if (activeSpec.kind !== "github-token" && label.trim()) {
      payload.label = label.trim();
    }
    const res = await fetch(
      `/api/credentials/${encodeURIComponent(activeSpec.provider)}/${encodeURIComponent(trimmedName)}`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          kind: activeSpec.kind,
          payload,
          visibility: "private",
        }),
      },
    );
    if (!res.ok) {
      const data = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(data.detail ?? "Could not save hosting credential.");
      return;
    }
    setStatusMsg(`Saved ${activeSpec.title} credential "${trimmedName}".`);
    resetForm();
    await reload();
  };

  const disconnect = async (entry: CredentialEntry) => {
    setError(null);
    setStatusMsg(null);
    const res = await fetch(
      `/api/credentials/${encodeURIComponent(entry.provider)}/${encodeURIComponent(entry.name)}`,
      { method: "DELETE" },
    );
    if (!res.ok) {
      setError(`Could not disconnect ${entry.name}.`);
      return;
    }
    setStatusMsg(`Disconnected ${entry.name}.`);
    await reload();
  };

  return (
    <section id="hosting-accounts" data-component="HostingConnections">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold">Hosting</h2>
        {!adding && (
          <button
            type="button"
            onClick={() => {
              setError(null);
              setStatusMsg(null);
              setAdding(true);
            }}
            className="rounded bg-[var(--color-accent)] px-2 py-1 text-xs font-semibold text-[var(--color-accent-fg)]"
          >
            Connect hosting provider
          </button>
        )}
      </div>
      <p className="mb-3 text-xs text-[var(--color-muted)]">
        Tokens for externally hosted solutions (Vercel, Railway, Supabase, GitHub,
        and external MCP endpoints). Stored server-side only — never materialized
        into agent terminals or prompts.
      </p>

      {error && (
        <p role="alert" className="mb-2 text-xs text-[var(--color-danger)]">
          {error}
        </p>
      )}
      {statusMsg && (
        <p role="status" className="mb-2 text-xs text-[var(--color-success)]">
          {statusMsg}
        </p>
      )}

      {!loaded && <PanelLoading className="mb-3" />}

      {loaded && entries.length === 0 && !adding && (
        <p className="mb-2 text-xs text-[var(--color-muted)]">
          No hosting providers connected yet.
        </p>
      )}

      {entries.length > 0 && (
        <ul className="mb-3 space-y-2">
          {entries.map((entry) => {
            const spec = specForKind(entry.kind);
            const summary = entrySummary(entry);
            const own = isOwnEntry(entry);
            return (
              <li
                key={`${entry.owner_user_id}/${entry.provider}/${entry.name}`}
                data-hosting-kind={entry.kind}
                className="rounded border border-[var(--color-surface-2)] p-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="text-xs font-semibold">
                      {entry.name}{" "}
                      <span className="font-normal text-[var(--color-muted)]">
                        ({spec?.title ?? entry.kind})
                      </span>
                    </span>
                    <span className="ml-2 rounded border border-[var(--color-border)] px-1.5 py-0.5 text-[10px] text-[var(--color-muted)]">
                      Not materialized
                    </span>
                  </div>
                  {own ? (
                    <button
                      type="button"
                      aria-label={`Disconnect ${entry.name}`}
                      className="text-xs text-[var(--color-danger)]"
                      onClick={() => setConfirmEntry(entry)}
                    >
                      Disconnect
                    </button>
                  ) : (
                    <span className="text-xs text-[var(--color-muted)]">
                      Shared
                    </span>
                  )}
                </div>
                {summary && (
                  <p className="mt-1 truncate text-xs text-[var(--color-muted)]">
                    {summary}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {adding && (
        <div className="space-y-2 rounded border border-[var(--color-border)] bg-[var(--color-bg)] p-3 text-xs">
          <label className="block space-y-1">
            <span className="font-medium">Provider</span>
            <select
              aria-label="Hosting provider"
              value={kind}
              onChange={(e) => {
                setKind(e.target.value);
                setExtraVal("");
              }}
              className="w-full rounded border border-[var(--color-surface-2)] bg-transparent px-2 py-1"
            >
              {HOSTING_PROVIDER_SPECS.map((s) => (
                <option key={s.kind} value={s.kind}>
                  {s.title} ({s.kind})
                </option>
              ))}
            </select>
          </label>
          <label className="block space-y-1">
            <span className="font-medium">Connection name</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={`e.g. ${activeSpec.provider}-own`}
              className="w-full rounded border border-[var(--color-surface-2)] bg-transparent px-2 py-1"
            />
          </label>
          <label className="block space-y-1">
            <span className="font-medium">API token</span>
            <input
              type="password"
              autoComplete="new-password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Paste token (stored redacted, never shown again)"
              className="w-full rounded border border-[var(--color-surface-2)] bg-transparent px-2 py-1"
            />
          </label>
          {activeSpec.extraField && (
            <label className="block space-y-1">
              <span className="font-medium">{activeSpec.extraField.label}</span>
              <input
                aria-label={activeSpec.extraField.label}
                data-appmcp-hint="Optional provider scope identifier"
                value={extraVal}
                onChange={(e) => setExtraVal(e.target.value)}
                placeholder={activeSpec.extraField.placeholder}
                className="w-full rounded border border-[var(--color-surface-2)] bg-transparent px-2 py-1"
              />
            </label>
          )}
          {activeSpec.kind !== "github-token" && (
            <label className="block space-y-1">
              <span className="font-medium">Label (optional)</span>
              <input
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="e.g. Production team account"
                className="w-full rounded border border-[var(--color-surface-2)] bg-transparent px-2 py-1"
              />
            </label>
          )}
          <div className="flex gap-2 pt-1">
            <ActionButton
              busyLabel="Saving…"
              onAction={() => save()}
              className="rounded bg-[var(--color-accent)] px-2 py-1 font-semibold text-[var(--color-accent-fg)]"
            >
              Save credential
            </ActionButton>
            <button
              type="button"
              aria-label="Cancel connecting hosting provider"
              onClick={resetForm}
              className="rounded px-2 py-1 text-[var(--color-muted)]"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {confirmEntry && (
        <ConfirmDialog
          title="Disconnect hosting credential?"
          body={`Disconnect ${confirmEntry.name}? Adopted external solutions using it will report "Not available" until reconnected.`}
          confirmLabel="Disconnect"
          onCancel={() => setConfirmEntry(null)}
          onConfirm={() => {
            const target = confirmEntry;
            setConfirmEntry(null);
            return disconnect(target);
          }}
        />
      )}
    </section>
  );
}
