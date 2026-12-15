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

/** Whether a scheduled item is currently paused (absent `state` = active). */
export function isPausedScheduled(item: ScheduledItem): boolean {
  return item.state === "paused";
}

/** Whether a cron job originated from a project schedule that is now detached. */
export function isDetachedProjectJob(item: ScheduledItem): boolean {
  return item.kind === "job" && Boolean(item.project_id);
}

/** Whether a paused job was left behind by an archived project. */
export function isArchivedProjectPaused(item: ScheduledItem): boolean {
  return (
    isPausedScheduled(item) &&
    isDetachedProjectJob(item) &&
    /^project\s+archived\b/i.test((item.paused_reason ?? "").trim())
  );
}

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DOW_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/**
 * Turn raw cron expressions and `every Nm` intervals into human-readable
 * labels while keeping already-human strings untouched. Returns `raw` only
 * when it differs from `label` so callers can show it as a tooltip.
 */
export function formatHumanSchedule(schedule: string | null | undefined): {
  label: string;
  raw: string | null;
} {
  const s = (schedule ?? "").trim();
  if (!s) return { label: "—", raw: null };

  // "every 1440m", "every 60m", "every 15m", "every 30s"
  const everyMatch = /^every\s+(\d+)\s*([smhd])$/i.exec(s);
  if (everyMatch) {
    const n = Number(everyMatch[1]);
    const unit = everyMatch[2].toLowerCase();
    let label = s;
    if (unit === "m") {
      if (n === 1440) label = "Daily";
      else if (n > 1440 && n % 1440 === 0) label = `Every ${n / 1440}d`;
      else if (n >= 60 && n % 60 === 0) label = n === 60 ? "Hourly" : `Every ${n / 60}h`;
      else label = `Every ${n} min`;
    } else if (unit === "h") {
      if (n === 24) label = "Daily";
      else if (n === 1) label = "Hourly";
      else label = `Every ${n}h`;
    } else if (unit === "d") {
      label = n === 1 ? "Daily" : `Every ${n}d`;
    } else if (unit === "s") {
      label = `Every ${n}s`;
    }
    return { label, raw: label !== s ? s : null };
  }

  // Standard 5-field cron: "min hour dom month dow"
  const parts = s.split(/\s+/);
  if (parts.length === 5) {
    const [min, hr, dom, mon, dow] = parts;
    if (/^\*\/(\d+)$/.test(min) && hr === "*" && dom === "*" && mon === "*" && dow === "*") {
      const n = Number(min.slice(2));
      return { label: `Every ${n} min`, raw: s };
    }
    if (/^\d+$/.test(min) && /^\*\/(\d+)$/.test(hr) && dom === "*" && mon === "*" && dow === "*") {
      const n = Number(hr.slice(2));
      return { label: n === 1 ? "Hourly" : `Every ${n}h`, raw: s };
    }
    if (/^\d+$/.test(min) && hr === "*" && dom === "*" && mon === "*" && dow === "*") {
      const m = Number(min);
      return { label: m === 0 ? "Hourly" : `Hourly at :${pad2(m)}`, raw: s };
    }
    if (/^\d+$/.test(min) && /^\d+$/.test(hr)) {
      const time = `${pad2(Number(hr))}:${pad2(Number(min))}`;
      if (dom === "*" && mon === "*" && dow === "*") {
        return { label: `Daily · ${time}`, raw: s };
      }
      if (dom === "*" && mon === "*" && /^\d$/.test(dow)) {
        const d = DOW_NAMES[Number(dow) % 7];
        return { label: `Weekly ${d} · ${time}`, raw: s };
      }
      if (dom === "*" && mon === "*" && dow === "1-5") {
        return { label: `Weekdays · ${time}`, raw: s };
      }
      if (/^\d+$/.test(dom) && mon === "*" && dow === "*") {
        return { label: `Monthly day ${dom} · ${time}`, raw: s };
      }
      if (/^\d+$/.test(dom) && /^\d+$/.test(mon) && dow === "*") {
        const mName = MONTH_NAMES[Number(mon) - 1];
        if (mName) return { label: `Yearly ${mName} ${dom} · ${time}`, raw: s };
      }
    }
  }

  return { label: s, raw: null };
}

/** Soonest first, nothing-scheduled last, then by name (the API's order, re-applied). */
export function sortScheduled(items: readonly ScheduledItem[]): ScheduledItem[] {
  return [...items].sort((a, b) => {
    const an = a.next_run_at ?? Number.POSITIVE_INFINITY;
    const bn = b.next_run_at ?? Number.POSITIVE_INFINITY;
    if (an !== bn) return an < bn ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
}

/** Most recently paused first, unknown pause time last, then by name. */
export function sortPaused(items: readonly ScheduledItem[]): ScheduledItem[] {
  return [...items].sort((a, b) => {
    const ap = a.paused_at ?? Number.NEGATIVE_INFINITY;
    const bp = b.paused_at ?? Number.NEGATIVE_INFINITY;
    if (ap !== bp) return ap > bp ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
}

export type ScheduledGroupKind = ScheduledItem["kind"] | "paused";

/** Active items per group (Projects, Cards, Jobs) soonest first, then Paused newest first; empty groups dropped. */
export function groupScheduled(
  items: readonly ScheduledItem[],
): { kind: ScheduledGroupKind; labelKey: string; items: ScheduledItem[] }[] {
  const active = sortScheduled(items.filter((i) => !isPausedScheduled(i)));
  const paused = sortPaused(items.filter(isPausedScheduled));
  const groups: { kind: ScheduledGroupKind; labelKey: string; items: ScheduledItem[] }[] = SCHEDULED_GROUPS.map(
    (g) => ({ ...g, items: active.filter((i) => i.kind === g.kind) }),
  ).filter((g) => g.items.length > 0);
  if (paused.length > 0) {
    groups.push({ kind: "paused", labelKey: "scheduled.groupPaused", items: paused });
  }
  return groups;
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

const DAY_MS = 86_400_000;

function dayOffset(epochSeconds: number, now: number): number {
  const a = new Date(epochSeconds * 1000);
  const b = new Date(now);
  const da = Date.UTC(a.getFullYear(), a.getMonth(), a.getDate());
  const db = Date.UTC(b.getFullYear(), b.getMonth(), b.getDate());
  return Math.round((da - db) / DAY_MS);
}

/** "13:00" (local, 24h). */
export function fmtTime(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/**
 * "in 4m · 08:52" today, "tomorrow · 09:30", "in 3d · Sun 02:00" later;
 * "due · 13:00" once the time has passed; "no next run" without one.
 * `short` drops the clock: "in 4m", "tomorrow", "in 3d".
 */
export function fmtNextRun(nextRunAt: number | null, now: number, t: Translator, short = false): string {
  if (nextRunAt === null) return t("scheduled.noNextRun");
  const at = fmtTime(nextRunAt);
  const ms = nextRunAt * 1000 - now;
  if (ms <= 0) return t("scheduled.due", { at });
  const days = dayOffset(nextRunAt, now);
  if (days <= 0) return short ? t("scheduled.nextShort", { time: fmtElapsed(ms) }) : t("scheduled.nextRun", { time: fmtElapsed(ms), at });
  if (days === 1) return short ? t("scheduled.tomorrowShort") : t("scheduled.tomorrow", { at });
  const day = new Date(nextRunAt * 1000).toLocaleDateString(undefined, { weekday: "short" });
  return short ? t("scheduled.nextDaysShort", { days }) : t("scheduled.nextDays", { days, day, at });
}

/** "11m ago" today, "yesterday", "4d ago". */
export function fmtAgo(epochSeconds: number, now: number, t: Translator): string {
  const days = -dayOffset(epochSeconds, now);
  if (days <= 0) return t("scheduled.ago", { time: fmtElapsed(now - epochSeconds * 1000) });
  if (days === 1) return t("scheduled.yesterday");
  return t("scheduled.daysAgo", { days });
}

/** "Today · 09:05", "Yesterday · 09:05", "11 Dec · 09:05". */
export function fmtRunDay(epochSeconds: number, now: number, t: Translator): string {
  const at = fmtTime(epochSeconds);
  const days = -dayOffset(epochSeconds, now);
  if (days === 0) return t("scheduled.runs.today", { at });
  if (days === 1) return t("scheduled.runs.yesterday", { at });
  const day = new Date(epochSeconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return t("scheduled.runs.day", { day, at });
}

/** "Paused since 9 Dec", or "Paused" when no pause timestamp is present. */
export function fmtPausedSince(pausedAt: number | null | undefined, t: Translator): string {
  if (pausedAt == null || !Number.isFinite(pausedAt)) return t("scheduled.pausedLabel");
  const date = new Date(pausedAt * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return t("scheduled.pausedSince", { date });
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
