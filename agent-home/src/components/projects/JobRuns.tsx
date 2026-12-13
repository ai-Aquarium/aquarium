"use client";

import { useEffect, useState } from "react";

import { CountBadge } from "@/components/landing/topbar/ScheduledRow";
import { fmtRunDay } from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { secondaryButtonClass } from "@/components/ui/Sheet";
import { LoaderIcon } from "@/components/ui/icons";
import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT, type Translator } from "@/i18n";
import type { CronJobRun, ScheduledItem } from "@/types";

export const RUNS_LIMIT = 20;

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

/**
 * ok / error / running, and a note: why it stopped (the end reason when it
 * isn't a clean finish, or "didn't finish"), else the run's title.
 */
export function runResult(
  run: CronJobRun,
  t: Translator,
): { status: "ok" | "error" | "running"; label: string; note: string | null } {
  const title = typeof run.title === "string" && run.title.trim() ? run.title.trim() : null;
  if (run.is_active) return { status: "running", label: t("scheduled.runs.running"), note: title };
  if (run.ended_at == null) {
    return { status: "error", label: t("scheduled.statusError"), note: t("scheduled.runs.unfinished") };
  }
  if (!run.end_reason || run.end_reason === "cron_complete") {
    return { status: "ok", label: t("scheduled.statusOk"), note: title };
  }
  return { status: "error", label: t("scheduled.statusError"), note: run.end_reason };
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

const STATUS_TONE = { ok: "success", error: "danger", running: "accent" } as const;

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

/**
 * A scheduled job's recent runs, opened under its row (owner/admin): when,
 * ok/error, how long, and a note.
 */
export function JobRuns({ job, id }: { job: ScheduledItem; id: string }) {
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

  const retry = () => {
    setState({ status: "loading" });
    setAttempt((n) => n + 1);
  };

  let body;
  if (state.status === "loading") {
    body = (
      <p role="status" className="flex items-center gap-2 py-2 text-xs text-[var(--color-muted)]">
        <LoaderIcon size={12} className="animate-spin" />
        {t("scheduled.runs.loading")}
      </p>
    );
  } else if (state.status === "error") {
    body = (
      <div className="flex flex-col items-start gap-2">
        <InlineAlert tone="danger">{t("scheduled.runs.error", { detail: state.detail })}</InlineAlert>
        <button
          type="button"
          data-appmcp-hint="Reads this job's last runs again"
          onClick={retry}
          className={secondaryButtonClass}
        >
          {t("scheduled.retry")}
        </button>
      </div>
    );
  } else if (state.runs.length === 0) {
    body = <p className="py-2 text-xs text-[var(--color-muted)]">{t("scheduled.runs.empty")}</p>;
  } else {
    body = (
      <ul className="flex flex-col gap-1.5">
        {state.runs.map((run) => {
          const result = runResult(run, t);
          const ms = runDurationMs(run, now);
          return (
            <li
              key={run.id}
              data-component="JobRun"
              data-status={result.status}
              className="grid grid-cols-[minmax(0,1fr)_auto_3rem] items-center gap-x-3 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 px-2.5 py-1.5 text-xs sm:grid-cols-[9rem_4rem_3rem_minmax(0,1fr)]"
            >
              <span className="truncate tabular-nums text-[var(--color-fg)]">
                {run.started_at ? fmtRunDay(run.started_at, now, t) : "—"}
              </span>
              <span className="justify-self-end sm:justify-self-start">
                <Pill small tone={STATUS_TONE[result.status]}>
                  {result.label}
                </Pill>
              </span>
              <span className="text-right tabular-nums text-[var(--color-muted)] sm:text-left">
                {ms === null ? "—" : fmtDuration(ms)}
              </span>
              <span
                data-testid="job-run-note"
                className={`hidden truncate sm:block ${result.status === "error" ? "text-[var(--color-danger)]" : "text-[var(--color-muted)]"}`}
              >
                {result.note ?? ""}
              </span>
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <div id={id} data-component="JobRuns" className="flex flex-col gap-2 px-4 pb-3 pt-1 sm:pl-11">
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-[var(--color-muted)]">
        <span className="font-medium text-[var(--color-fg)]">{t("scheduled.runs.title")}</span>
        <span className="hidden sm:inline">
          <CountBadge>{t("scheduled.runs.lastN", { count: RUNS_LIMIT })}</CountBadge>
        </span>
        {job.profile ? (
          <>
            <span className="hidden sm:inline">· {t("scheduled.runs.meta", { profile: job.profile })}</span>
            <span className="sm:hidden">· {job.profile}</span>
          </>
        ) : null}
      </p>
      {body}
    </div>
  );
}
