"use client";

import { useEffect, useState } from "react";

import { fmtClock } from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { Sheet, secondaryButtonClass } from "@/components/ui/Sheet";
import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT, type Translator } from "@/i18n";
import type { CronJobRun, ScheduledItem } from "@/types";

const RUNS_LIMIT = 20;

type RunsState =
  | { status: "loading" }
  | { status: "error"; detail: string }
  | { status: "ready"; runs: CronJobRun[] };

/** The BFF path for a job's last runs, read in the job's own profile. */
export function jobRunsUrl(job: Pick<ScheduledItem, "id" | "profile">): string {
  const qs = new URLSearchParams({ limit: String(RUNS_LIMIT) });
  if (job.profile) qs.set("agent", job.profile);
  return `/api/cron/jobs/${encodeURIComponent(job.id)}/runs?${qs.toString()}`;
}

/** Running / finished / stopped (with why) / didn't finish. */
export function runResult(run: CronJobRun, t: Translator): { label: string; tone: "accent" | "success" | "warning" | "danger" } {
  if (run.is_active) return { label: t("scheduled.runs.running"), tone: "accent" };
  if (run.ended_at == null) return { label: t("scheduled.runs.unfinished"), tone: "danger" };
  if (!run.end_reason || run.end_reason === "cron_complete") return { label: t("scheduled.runs.finished"), tone: "success" };
  return { label: t("scheduled.runs.stopped", { reason: run.end_reason }), tone: "warning" };
}

/** Seconds from start to end (or to now while it runs). */
export function runDurationMs(run: CronJobRun, now: number): number | null {
  if (!run.started_at) return null;
  const end = run.ended_at ?? (run.is_active ? now / 1000 : null);
  return end === null ? null : Math.max(0, (end - run.started_at) * 1000);
}

/** "45s", "1m 30s", then the activity format ("2h 05m"). */
export function fmtDuration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 60 || s >= 3600) return fmtElapsed(ms);
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

async function readRuns(url: string, signal: AbortSignal): Promise<RunsState> {
  try {
    const res = await fetch(url, { cache: "no-store", signal });
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { detail?: string } | null;
      return { status: "error", detail: body?.detail || String(res.status) };
    }
    const data = (await res.json()) as { runs?: CronJobRun[] };
    return { status: "ready", runs: Array.isArray(data.runs) ? data.runs : [] };
  } catch (err) {
    return { status: "error", detail: err instanceof Error ? err.message : String(err) };
  }
}

/** A scheduled job's last runs: time, result and duration (owner/admin). */
export function JobRunsSheet({ job, onClose }: { job: ScheduledItem; onClose(): void }) {
  const t = useT("landing");
  const [state, setState] = useState<RunsState>({ status: "loading" });
  const [now, setNow] = useState(() => Date.now());

  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    void readRuns(jobRunsUrl(job), ctrl.signal).then((next) => {
      if (ctrl.signal.aborted) return;
      setNow(Date.now());
      setState(next);
    });
    return () => ctrl.abort();
  }, [job, attempt]);

  return (
    <Sheet title={t("scheduled.runs.title", { name: job.name })} onClose={onClose} component="JobRunsSheet">
      {state.status === "loading" ? (
        <p role="status" data-state="loading" className="py-4 text-sm text-[var(--color-muted)]">
          {t("scheduled.runs.loading")}
        </p>
      ) : state.status === "error" ? (
        <div data-state="error">
          <InlineAlert
            tone="danger"
            action={
              <button
                type="button"
                className={secondaryButtonClass}
                data-appmcp-hint="Reads this job's last runs again"
                onClick={() => {
                  setState({ status: "loading" });
                  setAttempt((n) => n + 1);
                }}
              >
                {t("scheduled.runs.retry")}
              </button>
            }
          >
            {t("scheduled.runs.error", { detail: state.detail })}
          </InlineAlert>
        </div>
      ) : state.runs.length === 0 ? (
        <p data-state="empty" className="py-4 text-sm text-[var(--color-muted)]">
          {t("scheduled.runs.empty")}
        </p>
      ) : (
        <table data-state="list" className="w-full text-left text-sm">
          <thead className="text-xs text-[var(--color-muted)]">
            <tr>
              <th scope="col" className="py-1 pr-2 font-medium">{t("scheduled.runs.time")}</th>
              <th scope="col" className="py-1 pr-2 font-medium">{t("scheduled.runs.result")}</th>
              <th scope="col" className="py-1 text-right font-medium">{t("scheduled.runs.duration")}</th>
            </tr>
          </thead>
          <tbody>
            {state.runs.map((run) => {
              const result = runResult(run, t);
              const ms = runDurationMs(run, now);
              return (
                <tr key={run.id} data-run={run.id} className="border-t border-[var(--color-border)]">
                  <td className="py-2 pr-2 tabular-nums">{fmtClock(run.started_at, now)}</td>
                  <td className="py-2 pr-2">
                    <Pill tone={result.tone}>{result.label}</Pill>
                  </td>
                  <td className="py-2 text-right tabular-nums">{ms === null ? "—" : fmtDuration(ms)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </Sheet>
  );
}
