import { fmtElapsed } from "@/components/ui/useActivityRunning";
import type { Translator } from "@/i18n";
import type { ScheduledItem } from "@/types";

/** Projects › Scheduled. */
export const SCHEDULED_HREF = "/projects?schedule=set";
/** Anchor of the "Jobs not in a project" list on Projects › Scheduled. */
export const SCHEDULED_JOBS_ANCHOR = "scheduled-jobs";
export const SCHEDULED_JOBS_HREF = `${SCHEDULED_HREF}#${SCHEDULED_JOBS_ANCHOR}`;

export const SCHEDULED_GROUPS = [
  { kind: "project", labelKey: "scheduled.groupProjects" },
  { kind: "card", labelKey: "scheduled.groupCards" },
  { kind: "job", labelKey: "scheduled.groupJobs" },
] as const satisfies ReadonlyArray<{ kind: ScheduledItem["kind"]; labelKey: string }>;

/** Soonest first, nothing-scheduled last, then by name (the API's order, re-applied). */
export function sortScheduled(items: readonly ScheduledItem[]): ScheduledItem[] {
  return [...items].sort((a, b) => {
    const an = a.next_run_at ?? Number.POSITIVE_INFINITY;
    const bn = b.next_run_at ?? Number.POSITIVE_INFINITY;
    if (an !== bn) return an < bn ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
}

/** Items per group (Projects, Cards, Jobs), each sorted; empty groups dropped. */
export function groupScheduled(
  items: readonly ScheduledItem[],
): { kind: ScheduledItem["kind"]; labelKey: string; items: ScheduledItem[] }[] {
  const sorted = sortScheduled(items);
  return SCHEDULED_GROUPS.map((g) => ({ ...g, items: sorted.filter((i) => i.kind === g.kind) })).filter(
    (g) => g.items.length > 0,
  );
}

/** Where a row leads: the project, the card, or the job's row on Projects › Scheduled. */
export function scheduledHref(item: ScheduledItem): string | null {
  if (item.kind === "project") return `/projects/${encodeURIComponent(item.project_id ?? item.id)}`;
  if (item.kind === "card") {
    return item.project_id
      ? `/projects/${encodeURIComponent(item.project_id)}/cards/${encodeURIComponent(item.id)}`
      : null;
  }
  return SCHEDULED_JOBS_HREF;
}

/** "13:00" today, "14 Dec 13:00" on another day (local time). */
export function fmtClock(epochSeconds: number, now: number): string {
  const when = new Date(epochSeconds * 1000);
  const time = when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  if (when.toDateString() === new Date(now).toDateString()) return time;
  return `${when.toLocaleDateString(undefined, { day: "numeric", month: "short" })} ${time}`;
}

/** "in 1m · 13:00"; "due · 13:00" once the time has passed; "no next run" without one. */
export function fmtNextRun(nextRunAt: number | null, now: number, t: Translator): string {
  if (nextRunAt === null) return t("scheduled.noNextRun");
  const at = fmtClock(nextRunAt, now);
  const ms = nextRunAt * 1000 - now;
  return ms > 0 ? t("scheduled.nextRun", { time: fmtElapsed(ms), at }) : t("scheduled.due", { at });
}

/**
 * A cron job's `next_run_at` as Unix seconds: the jobs API sends an ISO
 * string, older payloads a number (seconds, or milliseconds when that large).
 */
export function toEpochSeconds(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value) && value > 0) {
    return value > 1e12 ? Math.floor(value / 1000) : value;
  }
  if (typeof value === "string" && value.trim()) {
    const ms = Date.parse(value);
    return Number.isNaN(ms) ? null : Math.floor(ms / 1000);
  }
  return null;
}
