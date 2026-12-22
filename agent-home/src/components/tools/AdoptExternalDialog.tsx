"use client";

import { useState } from "react";

export interface AdoptComponentDraft {
  role: string;
  provider: "vercel" | "railway" | "supabase" | "github";
  resource_ref: string;
  credential_provider: string;
  credential_name: string;
}

const DEFAULT_COMPONENT: AdoptComponentDraft = {
  role: "web",
  provider: "vercel",
  resource_ref: "",
  credential_provider: "",
  credential_name: "",
};

const PROVIDERS: Array<{ value: AdoptComponentDraft["provider"]; label: string }> = [
  { value: "vercel", label: "Vercel" },
  { value: "railway", label: "Railway Runner" },
  { value: "supabase", label: "Supabase" },
  { value: "github", label: "Git / GitHub" },
];

export function AdoptExternalDialog({
  onClose,
  onAdopted,
}: {
  onClose: () => void;
  onAdopted?: (slug: string) => void;
}) {
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [publicUrl, setPublicUrl] = useState("");
  const [spendCap, setSpendCap] = useState("");
  const [visibility, setVisibility] = useState<"private" | "shared">("private");
  const [components, setComponents] = useState<AdoptComponentDraft[]>([
    { ...DEFAULT_COMPONENT },
  ]);
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpSecretRef, setMcpSecretRef] = useState("");
  const [approved, setApproved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const updateComponent = (index: number, patch: Partial<AdoptComponentDraft>) => {
    setComponents((prev) =>
      prev.map((row, idx) => (idx === index ? { ...row, ...patch } : row)),
    );
  };

  const addComponent = () => {
    setComponents((prev) => [
      ...prev,
      { role: "worker", provider: "railway", resource_ref: "", credential_provider: "", credential_name: "" },
    ]);
  };

  const removeComponent = (index: number) => {
    setComponents((prev) => prev.filter((_, idx) => idx !== index));
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedSlug = slug.trim().toLowerCase();
    if (!cleanedSlug) {
      setError("Solution slug is required.");
      return;
    }
    if (!approved) {
      setError("Confirm the C6 approval checkbox before adopting.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const normalizedComponents = components
        .filter((c) => c.resource_ref.trim())
        .map((c) => ({
          role: c.role.trim().toLowerCase() || "service",
          provider: c.provider,
          resource_ref: c.resource_ref.trim(),
          ...(c.credential_provider.trim() && c.credential_name.trim()
            ? {
                credential_provider: c.credential_provider.trim(),
                credential_name: c.credential_name.trim(),
              }
            : {}),
        }));
      const res = await fetch("/api/tools/hosting/adopt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: cleanedSlug,
          display_name: displayName.trim() || undefined,
          public_url: publicUrl.trim() || undefined,
          monthly_spend_cap_usd: spendCap.trim() ? Number(spendCap) : undefined,
          visibility: visibility === "shared" ? "shared" : undefined,
          components: normalizedComponents,
          mcp_url: mcpUrl.trim() || undefined,
          mcp_secret_ref: mcpSecretRef.trim() || undefined,
          approved: true,
        }),
      });
      const body = (await res.json().catch(() => ({}))) as { detail?: string; error?: string };
      if (!res.ok) {
        throw new Error(body.detail || body.error || `Adoption failed (${res.status})`);
      }
      onAdopted?.(cleanedSlug);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to adopt external solution.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      data-component="AdoptExternalDialog"
      role="dialog"
      aria-modal="true"
      aria-label="Adopt external solution"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
    >
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">Adopt external solution</h2>
            <p className="mt-0.5 text-xs text-[var(--color-muted)]">
              Register any externally hosted app or worker in read-and-observe mode. Deploys stay git-driven; credentials stay non-materialized.
            </p>
          </div>
          <button
            type="button"
            aria-label="Close adopt external solution dialog"
            data-appmcp-hint="Close adopt external solution dialog"
            onClick={onClose}
            className="min-h-[36px] rounded-lg border border-[var(--color-border)] px-3 text-xs"
          >
            Close
          </button>
        </div>

        <form onSubmit={(e) => void submit(e)} className="mt-4 flex flex-col gap-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs">
              <span>Solution slug *</span>
              <input
                type="text"
                required
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                placeholder="e.g. billing-portal"
                aria-label="Solution slug"
                data-appmcp-hint="Unique lowercase slug for the external solution"
                className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span>Display name</span>
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="e.g. Billing Portal"
                aria-label="Display name"
                data-appmcp-hint="Human-readable label for the external solution"
                className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span>Public URL</span>
              <input
                type="url"
                value={publicUrl}
                onChange={(e) => setPublicUrl(e.target.value)}
                placeholder="https://app.example.com"
                aria-label="Public URL"
                data-appmcp-hint="Public web URL of the external solution"
                className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="flex flex-col gap-1 text-xs">
                <span>Monthly spend cap ($)</span>
                <input
                  type="number"
                  min="0"
                  step="1"
                  value={spendCap}
                  onChange={(e) => setSpendCap(e.target.value)}
                  placeholder="50"
                  aria-label="Monthly spend cap in USD"
                  data-appmcp-hint="Optional monthly spend alert threshold in USD"
                  className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs">
                <span>Visibility</span>
                <select
                  value={visibility}
                  onChange={(e) => setVisibility(e.target.value === "shared" ? "shared" : "private")}
                  aria-label="Visibility"
                  data-appmcp-hint="Choose private or shared visibility"
                  className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                >
                  <option value="private">Private</option>
                  <option value="shared">Shared</option>
                </select>
              </label>
            </div>
          </div>

          <div className="flex flex-col gap-2 rounded-xl border border-[var(--color-border)] p-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                Composable components
              </span>
              <button
                type="button"
                onClick={addComponent}
                aria-label="Add hosting component"
                data-appmcp-hint="Add another provider component to this solution"
                className="rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-xs"
              >
                + Add component
              </button>
            </div>
            {components.map((comp, idx) => (
              <div
                key={idx}
                className="grid grid-cols-1 gap-2 rounded-lg border border-[var(--color-border)]/70 p-2.5 sm:grid-cols-12"
              >
                <input
                  type="text"
                  value={comp.role}
                  onChange={(e) => updateComponent(idx, { role: e.target.value })}
                  placeholder="role (web, worker, db)"
                  aria-label={`Component ${idx + 1} role`}
                  data-appmcp-hint="Component role such as web, worker, database, or source"
                  className="rounded-lg border border-[var(--color-border)] bg-transparent px-2.5 py-1.5 text-xs sm:col-span-3"
                />
                <select
                  value={comp.provider}
                  onChange={(e) =>
                    updateComponent(idx, {
                      provider: e.target.value as AdoptComponentDraft["provider"],
                    })
                  }
                  aria-label={`Component ${idx + 1} provider`}
                  data-appmcp-hint="Hosting provider for this component"
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1.5 text-xs sm:col-span-3"
                >
                  {PROVIDERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
                <input
                  type="text"
                  value={comp.resource_ref}
                  onChange={(e) => updateComponent(idx, { resource_ref: e.target.value })}
                  placeholder="project / service / owner/repo"
                  aria-label={`Component ${idx + 1} resource reference`}
                  data-appmcp-hint="Provider resource identifier such as Vercel project ID or owner/repo"
                  className="rounded-lg border border-[var(--color-border)] bg-transparent px-2.5 py-1.5 text-xs sm:col-span-5"
                />
                <button
                  type="button"
                  onClick={() => removeComponent(idx)}
                  aria-label={`Remove component ${idx + 1}`}
                  data-appmcp-hint="Remove this component row"
                  className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs text-[var(--color-muted)] sm:col-span-1"
                >
                  ×
                </button>
                <input
                  type="text"
                  value={comp.credential_provider}
                  onChange={(e) => updateComponent(idx, { credential_provider: e.target.value })}
                  placeholder="Credential provider (optional, e.g. vercel)"
                  aria-label={`Component ${idx + 1} credential provider`}
                  data-appmcp-hint="Optional stored credential provider name"
                  className="rounded-lg border border-[var(--color-border)] bg-transparent px-2.5 py-1.5 text-xs sm:col-span-6"
                />
                <input
                  type="text"
                  value={comp.credential_name}
                  onChange={(e) => updateComponent(idx, { credential_name: e.target.value })}
                  placeholder="Credential name (optional, e.g. vercel-own)"
                  aria-label={`Component ${idx + 1} credential name`}
                  data-appmcp-hint="Optional stored credential entry name"
                  className="rounded-lg border border-[var(--color-border)] bg-transparent px-2.5 py-1.5 text-xs sm:col-span-6"
                />
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-2 rounded-xl border border-[var(--color-border)] p-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs">
              <span>Optional external MCP URL (https://)</span>
              <input
                type="url"
                value={mcpUrl}
                onChange={(e) => setMcpUrl(e.target.value)}
                placeholder="https://app.example.com/api/ops-mcp"
                aria-label="External MCP URL"
                data-appmcp-hint="Optional HTTPS endpoint for xa-slug MCP registration"
                className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span>Optional MCP bearer ref (xa-&lt;slug&gt;)</span>
              <input
                type="text"
                value={mcpSecretRef}
                onChange={(e) => setMcpSecretRef(e.target.value)}
                placeholder={slug.trim() ? `xa-${slug.trim().toLowerCase()}` : "xa-my-app"}
                aria-label="External MCP bearer secret reference"
                data-appmcp-hint="Bearer secret reference scoped to xa-slug"
                className="rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
              />
            </label>
          </div>

          <label className="flex items-start gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)] p-3 text-xs">
            <input
              type="checkbox"
              checked={approved}
              onChange={(e) => setApproved(e.target.checked)}
              aria-label="Confirm C6 adoption approval"
              data-appmcp-hint="Confirm explicit C6 owner approval to adopt this external solution"
              className="mt-0.5"
            />
            <span>
              <strong>C6 approval:</strong> I confirm registering{" "}
              <code>{slug.trim() || "<slug>"}</code> in read/observe mode (no production mutations or credential materialization).
            </span>
          </label>

          {error ? (
            <p role="alert" className="text-xs text-[var(--color-danger)]">
              {error}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              aria-label="Cancel external adoption"
              data-appmcp-hint="Cancel adopting external solution"
              className="min-h-[40px] rounded-xl border border-[var(--color-border)] px-4 text-sm"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving || !approved}
              aria-label="Confirm and adopt external solution"
              data-appmcp-hint="Submit external solution adoption"
              className="min-h-[40px] rounded-xl bg-[var(--color-accent)] px-4 text-sm text-[var(--color-accent-fg)] disabled:opacity-50"
            >
              {saving ? "Adopting…" : "Adopt solution"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
