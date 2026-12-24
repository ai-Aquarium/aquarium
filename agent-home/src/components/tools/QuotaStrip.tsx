"use client";

import { useT } from "@/i18n/client";

/** `quota` on the tools response once 2.2 adds it (app_quota usage vs limits). */
export interface AppQuotaSummary {
  usage?: Partial<Record<"apps_registered" | "apps_running" | "ram_mb" | "disk_mb", number>>;
  limits?: { per_member?: Partial<Record<string, number | null>> };
}

const KEYS = ["apps_registered", "apps_running", "ram_mb", "disk_mb"] as const;

/** "2 of 3 local apps · 1 of 2 running · 412 MB of 1 GB" — hidden when unknown. */
export function QuotaStrip({
  quota,
  previewCount = 0,
}: {
  quota?: AppQuotaSummary | null;
  previewCount?: number;
}) {
  const t = useT("tools");
  const usage = quota?.usage;
  const limits = quota?.limits?.per_member ?? {};
  const parts = usage
    ? KEYS.filter((k) => typeof usage[k] === "number").map((k) => {
        const limit = limits[k];
        return limit === null || limit === undefined
          ? t(`quota.${k}.unlimited`, { used: usage[k] ?? 0 })
          : t(`quota.${k}.of`, { used: usage[k] ?? 0, limit });
      })
    : [];
  if (!parts.length && previewCount <= 0) return null;
  return (
    <div data-component="QuotaStrip" className="flex flex-wrap items-center gap-2 text-xs text-[var(--color-muted)]">
      {parts.length ? <p>{parts.join(" · ")}</p> : null}
      {previewCount > 0 ? (
        <span
          data-testid="previews-waiting-pill"
          className="inline-flex items-center rounded-full border border-[var(--color-accent)]/40 bg-[var(--color-accent)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-accent)]"
        >
          {previewCount === 1
            ? t("appCard.previewsWaitingOne")
            : t("appCard.previewsWaiting", { count: previewCount })}
        </span>
      ) : null}
    </div>
  );
}
