"use client";

import { Fragment, useEffect, useRef, useState } from "react";

import { CountBadge, scheduledDetails } from "@/components/landing/topbar/ScheduledRow";
import {
  fmtAgo,
  fmtNextRun,
  fmtPausedSince,
  isPausedScheduled,
  SCHEDULED_JOBS_ANCHOR,
  sortPaused,
  sortScheduled,
} from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { ChevronDownIcon, ChevronRightIcon, ChevronUpIcon, ClockIcon, PauseCircleIcon } from "@/components/ui/icons";
import { useActivityRunning } from "@/components/ui/useActivityRunning";
import { useT } from "@/i18n";
import type { ScheduledItem } from "@/types";

import { JobRuns } from "./JobRuns";

/** Job · schedule · next run · profile/owner · last run · runs. */
const COLS_ADMIN =
  "sm:grid-cols-[minmax(0,2fr)_minmax(0,1.4fr)_minmax(0,1.3fr)_minmax(0,1.2fr)_minmax(0,1.2fr)_6rem]";
const COLS_MEMBER = "sm:grid-cols-[minmax(0,2fr)_minmax(0,1.4fr)_minmax(0,1.3fr)_minmax(0,1.2fr)_minmax(0,1.2fr)]";

/**
 * Projects › Scheduled, under the projects: the scheduled jobs no project
 * owns, soonest first, from the same poll as the top bar's Scheduled count.
 * A table on desktop, a list on phones; owners and admins can open a job's
 * recent runs under its row.
 */
export function ScheduledJobsSection({ canSeeRuns = false }: { canSeeRuns?: boolean }) {
  const t = useT("landing");
  const { scheduled, loaded, stale, now } = useActivityRunning();
  const [openId, setOpenId] = useState<string | null>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const scrolled = useRef(false);
  const items = scheduled?.items;
  const rawJobs = items ? items.filter((i) => i.kind === "job") : null;
  const jobs = rawJobs
    ? [...sortScheduled(rawJobs.filter((i) => !isPausedScheduled(i))), ...sortPaused(rawJobs.filter(isPausedScheduled))]
    : null;
  const pausedJobsCount = jobs ? jobs.filter(isPausedScheduled).length : 0;
  const ready = jobs !== null;
  const cols = canSeeRuns ? COLS_ADMIN : COLS_MEMBER;

  // "All jobs →" deep-links here; the list renders after the first read, so
  // the browser's own jump to the hash has nothing to land on yet.
  useEffect(() => {
    if (scrolled.current || !loaded) return;
    if (window.location.hash !== `#${SCHEDULED_JOBS_ANCHOR}`) return;
    scrolled.current = true;
    sectionRef.current?.scrollIntoView?.({ block: "start" });
  }, [loaded, ready]);

  let body;
  if (!loaded && !scheduled) {
    body = (
      <p role="status" data-state="loading" className="px-4 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.loading")}
      </p>
    );
  } else if (!scheduled) {
    body = (
      <div data-state="error" className="p-3">
        <InlineAlert tone="danger">{t("scheduled.jobs.error")}</InlineAlert>
      </div>
    );
  } else if (jobs === null) {
    body = (
      <p data-state="counts" className="px-4 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.countsOnly", { count: scheduled.cron_jobs })}
      </p>
    );
  } else if (jobs.length === 0) {
    body = (
      <p data-state="empty" className="px-4 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.empty")}
      </p>
    );
  } else {
    body = (
      <div role="table" aria-labelledby="scheduled-jobs-title" data-state="list">
        <div
          role="row"
          className={`hidden gap-x-3 border-b border-[var(--color-border)] px-4 py-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--color-muted)] sm:grid ${cols}`}
        >
          <span role="columnheader">{t("scheduled.jobs.colJob")}</span>
          <span role="columnheader">{t("scheduled.jobs.colSchedule")}</span>
          <span role="columnheader">{t("scheduled.jobs.colNext")}</span>
          <span role="columnheader">{t("scheduled.jobs.colOwner")}</span>
          <span role="columnheader">{t("scheduled.jobs.colLast")}</span>
          {canSeeRuns ? (
            <span role="columnheader" className="sr-only">
              {t("scheduled.runs.title")}
            </span>
          ) : null}
        </div>
        <div role="rowgroup">
          {jobs.map((job) => (
            <Fragment key={job.id}>
              <JobRow
                job={job}
                now={now}
                cols={cols}
                canSeeRuns={canSeeRuns}
                open={openId === job.id}
                onToggle={() => setOpenId((id) => (id === job.id ? null : job.id))}
              />
              {canSeeRuns && openId === job.id ? (
                <div className="border-b border-[var(--color-border)] bg-[var(--color-surface-2)]/30 last:border-b-0">
                  <JobRuns job={job} id={`job-runs-${job.id}`} />
                </div>
              ) : null}
            </Fragment>
          ))}
        </div>
      </div>
    );
  }

  return (
    <section
      ref={sectionRef}
      id={SCHEDULED_JOBS_ANCHOR}
      data-component="ScheduledJobsSection"
      aria-labelledby="scheduled-jobs-title"
      className="scroll-mt-20"
    >
      <div className="pb-2">
        <h2 id="scheduled-jobs-title" className="flex items-center gap-2 text-base font-semibold">
          {t("scheduled.jobs.title")}
          {jobs?.length ? <CountBadge>{jobs.length}</CountBadge> : null}
          {pausedJobsCount > 0 ? (
            <Pill small tone="warning">
              {t("scheduled.pausedShort", { count: pausedJobsCount })}
            </Pill>
          ) : null}
        </h2>
        <p className="hidden text-xs text-[var(--color-muted)] sm:block">
          {canSeeRuns ? t("scheduled.jobs.subtitleAdmin") : t("scheduled.jobs.subtitle")}
        </p>
      </div>
      {stale && scheduled ? (
        <div className="pb-2">
          <InlineAlert tone="warn">{t("scheduled.stale")}</InlineAlert>
        </div>
      ) : null}
      <div className="overflow-hidden rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)]">
        {body}
      </div>
      {scheduled?.items_truncated ? (
        <p className="pt-2 text-xs text-[var(--color-muted)]">{t("scheduled.jobs.truncated")}</p>
      ) : null}
    </section>
  );
}

/**
 * One job. The cells sit in one grid that lays out as two lines on phones
 * (name · next run / details · Runs) and as table columns from `sm`.
 */
function JobRow({
  job,
  now,
  cols,
  canSeeRuns,
  open,
  onToggle,
}: {
  job: ScheduledItem;
  now: number;
  cols: string;
  canSeeRuns: boolean;
  open: boolean;
  onToggle(): void;
}) {
  const t = useT("landing");
  const paused = isPausedScheduled(job);
  const failed = job.last_status === "error";
  const owner = [job.profile, job.owner_name].filter(Boolean).join(" · ");
  const label = open ? t("scheduled.runs.hideAria", { name: job.name }) : t("scheduled.runs.openAria", { name: job.name });
  return (
    <div
      role="row"
      data-component="ScheduledJobRow"
      data-id={job.id}
      data-state={paused ? "paused" : "active"}
      className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5 border-b border-[var(--color-border)] px-4 py-2.5 text-[13px] last:border-b-0 ${cols} ${
        open ? "bg-[var(--color-surface-2)]/50" : paused ? "bg-[var(--color-attention-bg)]/30" : ""
      }`}
    >
      <span role="cell" className="flex min-w-0 flex-col">
        <span className="flex min-w-0 items-center gap-2 font-medium text-[var(--color-fg)]">
          {paused ? (
            <PauseCircleIcon
              size={14}
              className="hidden shrink-0 text-[var(--color-warn-text)] sm:block"
            />
          ) : (
            <ClockIcon
              size={14}
              className={`hidden shrink-0 sm:block ${
                open ? "text-[var(--color-accent)]" : "text-[var(--color-muted)]"
              }`}
            />
          )}
          <span className="truncate">{job.name}</span>
          {paused ? (
            <Pill small tone="warning">
              {t("scheduled.pausedBadge")}
            </Pill>
          ) : null}
          {failed ? (
            <span className="sm:hidden">
              <Pill small tone="danger">
                {t("scheduled.statusError")}
              </Pill>
            </span>
          ) : null}
        </span>
      </span>
      <span role="cell" className="hidden truncate text-xs text-[var(--color-muted)] sm:block">
        {job.schedule ?? "—"}
      </span>
      <span
        role="cell"
        data-testid="scheduled-next"
        className={`flex flex-col text-right text-xs font-medium tabular-nums sm:text-left ${
          paused ? "text-[var(--color-warn-text)]" : ""
        }`}
      >
        {paused ? (
          <>
            <span>{fmtPausedSince(job.paused_at, t)}</span>
            {job.paused_reason ? (
              <span
                data-testid="job-paused-reason"
                title={job.paused_reason}
                className="truncate font-normal text-[var(--color-muted)]"
              >
                {job.paused_reason}
              </span>
            ) : null}
          </>
        ) : (
          <>
            <span className="sm:hidden">{fmtNextRun(job.next_run_at, now, t, true)}</span>
            <span className="hidden sm:inline">{fmtNextRun(job.next_run_at, now, t)}</span>
          </>
        )}
      </span>
      <span className="truncate text-xs text-[var(--color-muted)] sm:hidden">{scheduledDetails(job).join(" · ")}</span>
      <span role="cell" className="hidden truncate text-xs text-[var(--color-muted)] sm:block">
        {owner || "—"}
      </span>
      <span role="cell" data-testid="job-last-run" className="hidden items-center gap-1.5 text-xs text-[var(--color-muted)] sm:flex">
        {job.last_status ? (
          <Pill small tone={failed ? "danger" : "success"}>
            {failed ? t("scheduled.statusError") : t("scheduled.statusOk")}
          </Pill>
        ) : null}
        {job.last_run_at !== null ? <span className="truncate">{fmtAgo(job.last_run_at, now, t)}</span> : null}
        {job.last_run_at === null && !job.last_status ? "—" : null}
      </span>
      {canSeeRuns ? (
        <span role="cell" className="justify-self-end">
          <button
            type="button"
            data-action="job-runs"
            aria-expanded={open}
            aria-controls={open ? `job-runs-${job.id}` : undefined}
            aria-label={label}
            title={label}
            onClick={onToggle}
            className="inline-flex min-h-7 items-center gap-0.5 rounded-[var(--radius-sm)] px-1.5 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)]"
          >
            {open ? t("scheduled.runs.hide") : t("scheduled.runs.open")}
            <span className="sm:hidden">{open ? null : <ChevronRightIcon size={12} />}</span>
            <span className="hidden sm:inline">
              {open ? <ChevronUpIcon size={12} /> : <ChevronDownIcon size={12} />}
            </span>
          </button>
        </span>
      ) : null}
    </div>
  );
}
