"use client";

import { useEffect, useRef, useState } from "react";

import { ScheduledRow } from "@/components/landing/topbar/ScheduledRow";
import { SCHEDULED_JOBS_ANCHOR, sortScheduled } from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { secondaryButtonClass } from "@/components/ui/Sheet";
import { fmtElapsed, useActivityRunning } from "@/components/ui/useActivityRunning";
import { useT } from "@/i18n";
import type { ScheduledItem } from "@/types";

import { JobRunsSheet } from "./JobRunsSheet";

/**
 * Projects › Scheduled, under the projects: the scheduled jobs no project
 * owns, soonest first, from the same poll as the top bar's Scheduled count.
 * Owners and admins can open a job's last runs.
 */
export function ScheduledJobsSection({ canSeeRuns = false }: { canSeeRuns?: boolean }) {
  const t = useT("landing");
  const { scheduled, loaded, stale, now } = useActivityRunning();
  const [runsFor, setRunsFor] = useState<ScheduledItem | null>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const scrolled = useRef(false);
  const items = scheduled?.items;
  const jobs = items ? sortScheduled(items.filter((i) => i.kind === "job")) : null;
  const ready = jobs !== null;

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
      <p role="status" data-state="loading" className="px-2 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.loading")}
      </p>
    );
  } else if (!scheduled) {
    body = (
      <div data-state="error">
        <InlineAlert tone="danger">{t("scheduled.jobs.error")}</InlineAlert>
      </div>
    );
  } else if (jobs === null) {
    body = (
      <p data-state="counts" className="px-2 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.countsOnly", { count: scheduled.cron_jobs })}
      </p>
    );
  } else if (jobs.length === 0) {
    body = (
      <p data-state="empty" className="px-2 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.empty")}
      </p>
    );
  } else {
    body = (
      <ul data-state="list" className="flex flex-col">
        {jobs.map((job) => (
          <ScheduledRow
            key={job.id}
            item={job}
            now={now}
            linked={false}
            meta={<JobLastRun job={job} now={now} />}
            actions={
              canSeeRuns ? (
                <button
                  type="button"
                  data-action="job-runs"
                  aria-label={t("scheduled.runs.openAria", { name: job.name })}
                  title={t("scheduled.runs.openAria", { name: job.name })}
                  onClick={() => setRunsFor(job)}
                  className={secondaryButtonClass}
                >
                  {t("scheduled.runs.open")}
                </button>
              ) : null
            }
          />
        ))}
      </ul>
    );
  }

  return (
    <section
      ref={sectionRef}
      id={SCHEDULED_JOBS_ANCHOR}
      data-component="ScheduledJobsSection"
      aria-labelledby="scheduled-jobs-title"
      className="scroll-mt-20 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
    >
      <div className="px-2 pb-2">
        <h2 id="scheduled-jobs-title" className="text-base font-semibold">
          {t("scheduled.jobs.title")}
          {jobs?.length ? <span className="ml-2 tabular-nums text-[var(--color-muted)]">{jobs.length}</span> : null}
        </h2>
        <p className="text-xs text-[var(--color-muted)]">{t("scheduled.jobs.subtitle")}</p>
      </div>
      {stale && scheduled ? (
        <div className="px-2 pb-2">
          <InlineAlert tone="warn">{t("scheduled.stale")}</InlineAlert>
        </div>
      ) : null}
      {body}
      {scheduled?.items_truncated ? (
        <p className="px-2 pt-2 text-xs text-[var(--color-muted)]">{t("scheduled.jobs.truncated")}</p>
      ) : null}
      {runsFor ? <JobRunsSheet job={runsFor} onClose={() => setRunsFor(null)} /> : null}
    </section>
  );
}

function JobLastRun({ job, now }: { job: ScheduledItem; now: number }) {
  const t = useT("landing");
  if (job.last_run_at === null && job.last_status === null) return null;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      {job.last_run_at !== null ? (
        <span>
          <span aria-hidden="true">· </span>
          {t("scheduled.jobs.lastRun", { time: fmtElapsed(now - job.last_run_at * 1000) })}
        </span>
      ) : null}
      {job.last_status ? (
        <Pill tone={job.last_status === "ok" ? "success" : "danger"}>
          {job.last_status === "ok" ? t("scheduled.jobs.statusOk") : t("scheduled.jobs.statusError")}
        </Pill>
      ) : null}
    </span>
  );
}
