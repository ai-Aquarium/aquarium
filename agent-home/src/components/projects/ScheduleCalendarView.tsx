"use client";

import { useMemo } from "react";

import { formatHumanSchedule, isPausedScheduled, toEpochSeconds } from "@/components/landing/topbar/scheduledItems";
import type { ScheduledItem } from "@/types";

function localDayKey(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function fmtTime(epochSeconds: number | null): string {
  if (epochSeconds === null) return "";
  const d = new Date(epochSeconds * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/**
 * Compact 7-day rolling schedule calendar for upcoming cron runs.
 */
export function ScheduleCalendarView({
  jobs,
  now,
  onSelectJob,
}: {
  jobs: ScheduledItem[];
  now: number;
  onSelectJob?: (jobId: string) => void;
}) {
  const { days, laterOrPaused } = useMemo(() => {
    const start = new Date(now);
    start.setHours(0, 0, 0, 0);
    const buckets: { key: string; label: string; isToday: boolean; items: ScheduledItem[] }[] = [];
    const byKey = new Map<string, ScheduledItem[]>();

    for (let i = 0; i < 7; i += 1) {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      const key = localDayKey(d);
      const label =
        i === 0
          ? "Today"
          : i === 1
            ? "Tomorrow"
            : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
      const items: ScheduledItem[] = [];
      buckets.push({ key, label, isToday: i === 0, items });
      byKey.set(key, items);
    }

    const rest: ScheduledItem[] = [];
    for (const job of jobs) {
      const nextRun = toEpochSeconds(job.next_run_at);
      if (isPausedScheduled(job) || nextRun === null) {
        rest.push(job);
        continue;
      }
      const d = new Date(nextRun * 1000);
      const key = Number.isNaN(d.getTime()) ? "" : localDayKey(d);
      const bucket = byKey.get(key);
      if (bucket) bucket.push(job);
      else rest.push(job);
    }

    return { days: buckets, laterOrPaused: rest };
  }, [jobs, now]);

  return (
    <div data-component="ScheduleCalendarView" className="space-y-3">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-7">
        {days.map((day) => (
          <div
            key={day.key}
            data-calendar-day={day.key}
            className={`flex min-h-[120px] flex-col rounded-xl border p-2 ${
              day.isToday
                ? "border-[var(--color-accent)]/60 bg-[var(--color-accent)]/5"
                : "border-[var(--color-border)] bg-[var(--color-surface)]"
            }`}
          >
            <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold">
              <span className={day.isToday ? "text-[var(--color-accent)]" : "text-[var(--color-fg)]"}>
                {day.label}
              </span>
              <span className="text-[10px] text-[var(--color-muted)]">{day.items.length}</span>
            </div>
            {day.items.length === 0 ? (
              <p className="py-2 text-[11px] text-[var(--color-muted)]/70">No runs</p>
            ) : (
              <ul className="space-y-1">
                {day.items.map((job) => (
                  <li key={job.id}>
                    <button
                      type="button"
                      data-appmcp-hint={`Inspect scheduled job ${job.name}`}
                      onClick={() => onSelectJob?.(job.id)}
                      className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-1 text-left text-[11px] hover:border-[var(--color-accent)]"
                    >
                      <span className="block truncate font-medium text-[var(--color-fg)]">
                        {job.name}
                      </span>
                      <span className="block truncate text-[10px] text-[var(--color-muted)]">
                        {fmtTime(toEpochSeconds(job.next_run_at))} ·{" "}
                        {formatHumanSchedule(job.schedule).label}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>

      {laterOrPaused.length > 0 ? (
        <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-2.5">
          <p className="mb-1.5 text-[11px] font-semibold text-[var(--color-muted)]">
            Later or paused ({laterOrPaused.length})
          </p>
          <div className="flex flex-wrap gap-1.5">
            {laterOrPaused.map((job) => (
              <button
                key={job.id}
                type="button"
                data-appmcp-hint={`Inspect scheduled job ${job.name}`}
                onClick={() => onSelectJob?.(job.id)}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-[11px] text-[var(--color-fg)] hover:border-[var(--color-accent)]"
              >
                {job.name}
                {isPausedScheduled(job) ? " (paused)" : ""}
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
