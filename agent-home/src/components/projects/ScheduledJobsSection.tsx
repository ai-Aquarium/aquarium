"use client";

import Link from "next/link";
import { Fragment, useEffect, useRef, useState } from "react";

import { CountBadge, scheduledDetails } from "@/components/landing/topbar/ScheduledRow";
import {
  fmtAgo,
  fmtNextRun,
  fmtPausedSince,
  formatHumanSchedule,
  isArchivedProjectPaused,
  isDetachedProjectJob,
  isPausedScheduled,
  SCHEDULED_JOBS_ANCHOR,
  sortPaused,
  sortScheduled,
} from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { ChevronDownIcon, ChevronRightIcon, ChevronUpIcon, ClockIcon, PauseCircleIcon } from "@/components/ui/icons";
import { resetActivityRunningCache, useActivityRunning } from "@/components/ui/useActivityRunning";
import { useT } from "@/i18n";
import { useAction } from "@/lib/use-action";
import type { ScheduledItem } from "@/types";

import { cronJobUrl, JobDetailsPanel } from "./JobDetailsPanel";
import { JobRuns } from "./JobRuns";
import { ScheduleCalendarView } from "./ScheduleCalendarView";
import { newIdempotencyKey, sendProjectAction } from "./useProjectAction";

/** Job · schedule · next run · profile/owner · last run · actions/runs. */
const COLS_ADMIN =
  "sm:grid-cols-[minmax(0,2fr)_minmax(0,1.2fr)_minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.1fr)_13rem]";
const COLS_MEMBER = "sm:grid-cols-[minmax(0,2fr)_minmax(0,1.4fr)_minmax(0,1.3fr)_minmax(0,1.2fr)_minmax(0,1.2fr)]";

type JobFilter = "all" | "active" | "paused";

/**
 * Projects › Scheduled, under the projects: the scheduled jobs no project
 * owns, soonest first, from the same poll as the top bar's Scheduled count.
 * A table on desktop, a list on phones; owners and admins can inspect details
 * and recent runs, pause/resume, run now, edit, or delete jobs.
 */
export function ScheduledJobsSection({ canSeeRuns = false }: { canSeeRuns?: boolean }) {
  const t = useT("landing");
  const { scheduled, loaded, stale, now, refresh } = useActivityRunning();
  const [openId, setOpenId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [pausingId, setPausingId] = useState<string | null>(null);
  const [pauseReason, setPauseReason] = useState("");
  const [confirmCleanup, setConfirmCleanup] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [filter, setFilter] = useState<JobFilter>("all");
  const [viewMode, setViewMode] = useState<"list" | "calendar">("list");
  const [feedback, setFeedback] = useState<{ tone: "danger" | "info"; text: string } | null>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const scrolled = useRef(false);

  const items = scheduled?.items;
  const rawJobs = items ? items.filter((i) => i.kind === "job") : null;
  const jobs = rawJobs
    ? [...sortScheduled(rawJobs.filter((i) => !isPausedScheduled(i))), ...sortPaused(rawJobs.filter(isPausedScheduled))]
    : null;
  const pausedJobsCount = jobs ? jobs.filter(isPausedScheduled).length : 0;
  const activeJobsCount = jobs ? jobs.length - pausedJobsCount : 0;
  const archivedPausedJobs = jobs ? jobs.filter(isArchivedProjectPaused) : [];
  const visibleJobs = jobs
    ? jobs.filter((j) => {
        if (filter === "active") return !isPausedScheduled(j);
        if (filter === "paused") return isPausedScheduled(j);
        return true;
      })
    : null;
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

  // Close the row overflow menu on Escape or outside click.
  useEffect(() => {
    if (!menuId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuId(null);
    };
    const onClick = () => setMenuId(null);
    window.addEventListener("keydown", onKey);
    window.addEventListener("click", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("click", onClick);
    };
  }, [menuId]);

  function reloadScheduled() {
    resetActivityRunningCache();
    refresh?.();
  }

  const { run: runAction } = useAction(
    async (job: ScheduledItem, action: "resume" | "trigger" | "delete" | "pause", reason?: string) => {
      setBusyId(job.id);
      setFeedback(null);
      try {
        const res = await sendProjectAction(
          action === "delete" ? cronJobUrl(job) : cronJobUrl(job, action),
          newIdempotencyKey(),
          action === "delete"
            ? { method: "DELETE" }
            : { body: action === "pause" ? (reason?.trim() ? { reason: reason.trim() } : {}) : undefined },
        );
        if (!res.ok) {
          setFeedback({ tone: "danger", text: t("scheduled.jobs.actionFailed", { detail: res.error ?? String(res.status) }) });
          return;
        }
        if (action === "delete") {
          setConfirmDeleteId(null);
          if (openId === job.id) setOpenId(null);
          if (editingId === job.id) setEditingId(null);
        } else if (action === "pause") {
          setPausingId(null);
          setPauseReason("");
        } else if (action === "trigger") {
          setFeedback({ tone: "info", text: t("scheduled.jobs.triggeredNotice", { name: job.name }) });
        }
        reloadScheduled();
      } finally {
        setBusyId(null);
      }
    },
  );

  const { run: cleanupArchivedJobs } = useAction(async () => {
    setBusyId("__cleanup__");
    setFeedback(null);
    try {
      for (const job of archivedPausedJobs) {
        const res = await sendProjectAction(cronJobUrl(job), newIdempotencyKey(), { method: "DELETE" });
        if (!res.ok) {
          setFeedback({ tone: "danger", text: t("scheduled.jobs.actionFailed", { detail: res.error ?? String(res.status) }) });
          return;
        }
      }
      setConfirmCleanup(false);
      reloadScheduled();
    } finally {
      setBusyId(null);
    }
  });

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
  } else if (visibleJobs && visibleJobs.length === 0) {
    body = (
      <p data-state="filter-empty" className="px-4 py-3 text-sm text-[var(--color-muted)]">
        {t("scheduled.jobs.filterEmpty")}
      </p>
    );
  } else if (viewMode === "calendar") {
    body = (
      <div className="p-3">
        <ScheduleCalendarView
          jobs={visibleJobs ?? []}
          now={now}
          onSelectJob={(jobId) => {
            setOpenId(jobId);
            setViewMode("list");
          }}
        />
      </div>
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
          {(visibleJobs ?? []).map((job) => {
            const isOpen = openId === job.id;
            const isEditing = editingId === job.id;
            const isPausing = pausingId === job.id;
            return (
              <Fragment key={job.id}>
                <JobRow
                  job={job}
                  now={now}
                  cols={cols}
                  canSeeRuns={canSeeRuns}
                  open={isOpen}
                  busy={busyId === job.id || busyId === "__cleanup__"}
                  menuOpen={menuId === job.id}
                  confirmingDelete={confirmDeleteId === job.id}
                  onToggle={() => {
                    setOpenId((id) => {
                      const next = id === job.id ? null : job.id;
                      if (next !== job.id && editingId === job.id) setEditingId(null);
                      return next;
                    });
                  }}
                  onToggleMenu={() => setMenuId((id) => (id === job.id ? null : job.id))}
                  onResume={() => void runAction(job, "resume")}
                  onTrigger={() => {
                    setMenuId(null);
                    void runAction(job, "trigger");
                  }}
                  onStartPause={() => {
                    setMenuId(null);
                    setPausingId(job.id);
                    setPauseReason("");
                  }}
                  onStartEdit={() => {
                    setMenuId(null);
                    setOpenId(job.id);
                    setEditingId(job.id);
                  }}
                  onRequestDelete={() => {
                    setMenuId(null);
                    setConfirmDeleteId(job.id);
                  }}
                  onCancelDelete={() => setConfirmDeleteId(null)}
                  onConfirmDelete={() => void runAction(job, "delete")}
                />
                {canSeeRuns && isPausing ? (
                  <div
                    data-component="JobPauseBar"
                    className="flex flex-wrap items-center gap-2 border-b border-[var(--color-border)] bg-[var(--color-attention-bg)]/40 px-4 py-2 text-xs"
                  >
                    <input
                      type="text"
                      value={pauseReason}
                      onChange={(e) => setPauseReason(e.target.value)}
                      placeholder={t("scheduled.jobs.pauseReasonPrompt")}
                      aria-label={t("scheduled.jobs.pauseReasonPrompt")}
                      data-appmcp-hint="Enter an optional reason for pausing this scheduled job"
                      className="min-w-[12rem] flex-1 rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1 text-xs text-[var(--color-fg)]"
                    />
                    <button
                      type="button"
                      disabled={busyId === job.id}
                      data-action="confirm-pause-job"
                      data-appmcp-hint="Confirm pausing this scheduled job"
                      onClick={() => void runAction(job, "pause", pauseReason)}
                      className="rounded-md bg-[var(--color-accent)] px-2.5 py-1 text-xs font-medium text-[var(--color-accent-fg)] disabled:opacity-40"
                    >
                      {t("scheduled.jobs.pauseConfirm")}
                    </button>
                    <button
                      type="button"
                      data-action="cancel-pause-job"
                      data-appmcp-hint="Cancel pausing this scheduled job"
                      onClick={() => {
                        setPausingId(null);
                        setPauseReason("");
                      }}
                      className="rounded-md border border-[var(--color-border)] px-2.5 py-1 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                    >
                      {t("scheduled.jobs.cancel")}
                    </button>
                  </div>
                ) : null}
                {canSeeRuns && isOpen ? (
                  <div className="border-b border-[var(--color-border)] bg-[var(--color-surface-2)]/30 last:border-b-0">
                    <JobDetailsPanel
                      job={job}
                      editing={isEditing}
                      onCancelEdit={() => setEditingId(null)}
                      onSaved={() => {
                        setEditingId(null);
                        reloadScheduled();
                      }}
                    />
                    <JobRuns job={job} id={`job-runs-${job.id}`} />
                  </div>
                ) : null}
              </Fragment>
            );
          })}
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
      className="scroll-mt-20 pb-24"
    >
      <div className="flex flex-wrap items-end justify-between gap-2 pb-2">
        <div>
          <h2 id="scheduled-jobs-title" className="flex flex-wrap items-center gap-2 text-base font-semibold">
            {t("scheduled.jobs.title")}
            {jobs?.length ? <CountBadge>{jobs.length}</CountBadge> : null}
            {pausedJobsCount > 0 ? (
              <button
                type="button"
                data-action="toggle-paused-filter"
                data-appmcp-hint="Filter the scheduled jobs list to paused jobs only"
                aria-pressed={filter === "paused"}
                onClick={() => setFilter((f) => (f === "paused" ? "all" : "paused"))}
                className="cursor-pointer rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"
              >
                <Pill small tone="warning">
                  {t("scheduled.pausedShort", { count: pausedJobsCount })}
                </Pill>
              </button>
            ) : null}
          </h2>
          <p className="hidden text-xs text-[var(--color-muted)] sm:block">
            {canSeeRuns ? t("scheduled.jobs.subtitleAdmin") : t("scheduled.jobs.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {jobs && jobs.length > 0 ? (
            <div
              role="group"
              aria-label="Scheduled jobs view"
              className="inline-flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] p-0.5 text-xs"
            >
              <button
                type="button"
                data-action="scheduled-view-list"
                data-appmcp-hint="Show scheduled jobs as list"
                aria-pressed={viewMode === "list"}
                onClick={() => setViewMode("list")}
                className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                  viewMode === "list"
                    ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                    : "text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                }`}
              >
                List
              </button>
              <button
                type="button"
                data-action="scheduled-view-calendar"
                data-appmcp-hint="Show scheduled jobs as 7-day calendar"
                aria-pressed={viewMode === "calendar"}
                onClick={() => setViewMode("calendar")}
                className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                  viewMode === "calendar"
                    ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                    : "text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                }`}
              >
                Calendar
              </button>
            </div>
          ) : null}

          {jobs && jobs.length > 0 && pausedJobsCount > 0 ? (
            <div
              role="group"
              aria-label="Filter scheduled jobs"
              className="inline-flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] p-0.5 text-xs"
            >
              {(
                [
                  { id: "all", label: `${t("scheduled.jobs.filterAll")} (${jobs.length})` },
                  { id: "active", label: `${t("scheduled.jobs.filterActive")} (${activeJobsCount})` },
                  { id: "paused", label: `${t("scheduled.jobs.filterPaused")} (${pausedJobsCount})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  data-action={`filter-jobs-${tab.id}`}
                  data-appmcp-hint={`Show ${tab.id} scheduled jobs`}
                  aria-pressed={filter === tab.id}
                  onClick={() => setFilter(tab.id)}
                  className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                    filter === tab.id
                      ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                      : "text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          ) : null}

          {canSeeRuns && archivedPausedJobs.length > 0 ? (
            confirmCleanup ? (
              <div className="flex items-center gap-1.5 text-xs">
                <span className="text-[var(--color-muted)]">
                  {t("scheduled.jobs.confirmCleanupArchived", { count: archivedPausedJobs.length })}
                </span>
                <button
                  type="button"
                  disabled={busyId === "__cleanup__"}
                  data-action="confirm-cleanup-archived"
                  data-appmcp-hint="Confirm deleting all paused jobs from archived projects"
                  onClick={() => void cleanupArchivedJobs()}
                  className="rounded-md bg-[var(--color-danger)] px-2 py-1 text-xs font-medium text-white disabled:opacity-40"
                >
                  {t("scheduled.jobs.delete")}
                </button>
                <button
                  type="button"
                  data-action="cancel-cleanup-archived"
                  data-appmcp-hint="Cancel deleting archived-project jobs"
                  onClick={() => setConfirmCleanup(false)}
                  className="rounded-md border border-[var(--color-border)] px-2 py-1 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                >
                  {t("scheduled.jobs.cancel")}
                </button>
              </div>
            ) : (
              <button
                type="button"
                data-action="cleanup-archived-jobs"
                data-appmcp-hint="Remove paused standalone jobs left behind by archived projects"
                onClick={() => setConfirmCleanup(true)}
                className="rounded-md border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-xs font-medium text-[var(--color-muted)] hover:border-[var(--color-danger)] hover:text-[var(--color-danger)]"
              >
                {t("scheduled.jobs.cleanupArchived", { count: archivedPausedJobs.length })}
              </button>
            )
          ) : null}
        </div>
      </div>

      {stale && scheduled ? (
        <div className="pb-2">
          <InlineAlert tone="warn">{t("scheduled.stale")}</InlineAlert>
        </div>
      ) : null}
      {feedback ? (
        <div className="pb-2">
          <InlineAlert tone={feedback.tone}>{feedback.text}</InlineAlert>
        </div>
      ) : null}
      <div className="overflow-visible rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)]">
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
 * (name · next run / details · actions) and as table columns from `sm`.
 */
function JobRow({
  job,
  now,
  cols,
  canSeeRuns,
  open,
  busy,
  menuOpen,
  confirmingDelete,
  onToggle,
  onToggleMenu,
  onResume,
  onTrigger,
  onStartPause,
  onStartEdit,
  onRequestDelete,
  onCancelDelete,
  onConfirmDelete,
}: {
  job: ScheduledItem;
  now: number;
  cols: string;
  canSeeRuns: boolean;
  open: boolean;
  busy: boolean;
  menuOpen: boolean;
  confirmingDelete: boolean;
  onToggle(): void;
  onToggleMenu(): void;
  onResume(): void;
  onTrigger(): void;
  onStartPause(): void;
  onStartEdit(): void;
  onRequestDelete(): void;
  onCancelDelete(): void;
  onConfirmDelete(): void;
}) {
  const t = useT("landing");
  const paused = isPausedScheduled(job);
  const archivedOrphan = isArchivedProjectPaused(job);
  const failed = job.last_status === "error";
  const owner = [job.profile, job.owner_name].filter(Boolean).join(" · ");
  const sched = formatHumanSchedule(job.schedule);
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
          {canSeeRuns ? (
            <button
              type="button"
              data-action="job-name-toggle"
              data-appmcp-hint={`Show or hide details and recent runs for ${job.name}`}
              title={job.name}
              onClick={onToggle}
              className="min-w-0 truncate text-left hover:text-[var(--color-accent)] hover:underline"
            >
              {job.name}
            </button>
          ) : (
            <span className="truncate" title={job.name}>
              {job.name}
            </span>
          )}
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

      <span
        role="cell"
        title={sched.raw ?? undefined}
        className="hidden truncate text-xs text-[var(--color-muted)] sm:block"
      >
        {sched.label}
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
            {archivedOrphan ? (
              <Link
                href="/projects?archived=1"
                data-appmcp-hint="Open the archived projects list to inspect or restore this job's project"
                className="truncate font-normal text-[var(--color-accent)] underline underline-offset-2 hover:opacity-80"
              >
                {t("scheduled.jobs.viewArchivedProjects")}
              </Link>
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
        <span role="cell" className="relative flex items-center justify-end gap-1">
          {confirmingDelete ? (
            <span className="inline-flex items-center gap-1 text-xs">
              <button
                type="button"
                disabled={busy}
                data-action="confirm-delete-job"
                data-appmcp-hint={`Confirm deleting scheduled job ${job.name}`}
                onClick={onConfirmDelete}
                className="rounded-md bg-[var(--color-danger)] px-2 py-1 text-xs font-medium text-white disabled:opacity-40"
              >
                {t("scheduled.jobs.delete")}
              </button>
              <button
                type="button"
                data-action="cancel-delete-job"
                data-appmcp-hint="Cancel deleting this scheduled job"
                onClick={onCancelDelete}
                className="rounded-md border border-[var(--color-border)] px-1.5 py-1 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
              >
                {t("scheduled.jobs.cancel")}
              </button>
            </span>
          ) : (
            <>
              {paused ? (
                <>
                  {!isDetachedProjectJob(job) ? (
                    <button
                      type="button"
                      disabled={busy}
                      data-action="resume-job"
                      data-appmcp-hint={`Resume paused scheduled job ${job.name}`}
                      onClick={onResume}
                      className="rounded-[var(--radius-sm)] border border-[var(--color-border)] px-2 py-1 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] disabled:opacity-40"
                    >
                      {t("scheduled.jobs.resume")}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    disabled={busy}
                    data-action="delete-job"
                    data-appmcp-hint={`Delete paused scheduled job ${job.name}`}
                    onClick={onRequestDelete}
                    className="rounded-[var(--radius-sm)] border border-[var(--color-border)] px-2 py-1 text-xs font-medium text-[var(--color-danger)] hover:bg-[var(--color-surface-2)] disabled:opacity-40"
                  >
                    {t("scheduled.jobs.delete")}
                  </button>
                </>
              ) : (
                <div className="relative" onClick={(e) => e.stopPropagation()}>
                  <button
                    type="button"
                    disabled={busy}
                    data-action="job-actions-menu"
                    data-appmcp-hint={`Open actions menu (Run now, Pause, Edit, Delete) for ${job.name}`}
                    aria-label={t("scheduled.jobs.moreActionsAria", { name: job.name })}
                    aria-haspopup="menu"
                    aria-expanded={menuOpen}
                    onClick={onToggleMenu}
                    className="inline-flex h-7 w-7 items-center justify-center rounded-[var(--radius-sm)] text-sm font-bold text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] disabled:opacity-40"
                  >
                    ⋯
                  </button>
                  {menuOpen ? (
                    <div
                      role="menu"
                      data-component="JobActionsMenu"
                      className="absolute right-0 top-full z-30 mt-1 w-36 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] py-1 text-xs shadow-lg"
                    >
                      <button
                        type="button"
                        role="menuitem"
                        data-action="trigger-job"
                        data-appmcp-hint={`Trigger scheduled job ${job.name} to run immediately`}
                        onClick={onTrigger}
                        className="block w-full px-3 py-1.5 text-left text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
                      >
                        {t("scheduled.jobs.runNow")}
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        data-action="pause-job"
                        data-appmcp-hint={`Pause scheduled job ${job.name}`}
                        onClick={onStartPause}
                        className="block w-full px-3 py-1.5 text-left text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
                      >
                        {t("scheduled.jobs.pause")}
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        data-action="edit-job"
                        data-appmcp-hint={`Edit schedule or prompt for ${job.name}`}
                        onClick={onStartEdit}
                        className="block w-full px-3 py-1.5 text-left text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
                      >
                        {t("scheduled.jobs.edit")}
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        data-action="delete-job"
                        data-appmcp-hint={`Delete scheduled job ${job.name}`}
                        onClick={onRequestDelete}
                        className="block w-full px-3 py-1.5 text-left text-[var(--color-danger)] hover:bg-[var(--color-surface-2)]"
                      >
                        {t("scheduled.jobs.delete")}
                      </button>
                    </div>
                  ) : null}
                </div>
              )}

              <button
                type="button"
                data-action="job-runs"
                data-appmcp-hint={`Toggle details and recent runs for ${job.name}`}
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
            </>
          )}
        </span>
      ) : null}
    </div>
  );
}
